#!/usr/bin/env python3
"""Phase 0 feasibility probe for the NBA live-data CDN endpoints. Read-only and standalone.

Run:  uv run python scripts/verify_nba_live_feeds.py [GAME_ID] [--observe 45] [--interval 15]

What it does: a bounded number of GET requests to three public CDN documents (scoreboard, box score,
play-by-play) through one shared ``httpx.AsyncClient``, then prints a diagnostic report. It never writes a
file, never touches Supabase, never imports project services or config, and never calls an odds or market API.
Standard library plus ``httpx`` only (already a main dependency).

Nothing here is assumed about the payloads: every field path is read from the response that came back, and a
path that is absent is reported as absent. Without a live game (or a ``--game-id``) the box score and play-by-play
sections are skipped rather than filled in.
"""

from __future__ import annotations

import argparse
import asyncio
import platform
import re
import socket
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

BASE = "https://cdn.nba.com/static/json/liveData"
SCOREBOARD_URL = f"{BASE}/scoreboard/todaysScoreboard_00.json"
BOXSCORE_URL = BASE + "/boxscore/boxscore_{gid}.json"
PBP_URL = BASE + "/playbyplay/playbyplay_{gid}.json"

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MIN_INTERVAL_SECONDS = 5.0  # floor on spacing between polls of one game
MAX_OBSERVE_SECONDS = 300.0  # ceiling on the repeat window
FANOUT_CONCURRENCY = 8

# Header set that nba_api's live client documents (nba_api.live.nba.library.http). "Host" and "Connection" are
# left to httpx. Verified in Phase 0: the CDN answers 403 to the httpx default and to a User-Agent alone.
BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "max-age=0",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0",
    "Referer": "https://www.nba.com/",
}
_NO_CACHE_CONTROL = {k: v for k, v in BROWSER_HEADERS.items() if k != "Cache-Control"}

_GAME_ID = re.compile(r"^\d{10}$")
_CLOCK = re.compile(r"^PT(\d+)M([\d.]+)S$")
_MISSING = object()

# actionTypes whose personId is the player who acted (used for the lineup consistency check).
_ACTOR_TYPES = frozenset({"2pt", "3pt", "freethrow", "rebound", "turnover", "steal", "block", "foul"})


# --------------------------------------------------------------------------- fetching


@dataclass
class Fetch:
    """One HTTP result. ``category`` is ok, retryable (network, 429, 5xx) or fatal (4xx, bad body)."""

    url: str
    status: int | None = None
    ms: float | None = None
    headers: dict[str, str] = field(default_factory=dict)
    cookie_names: list[str] = field(default_factory=list)
    wire_bytes: int | None = None
    decoded_bytes: int = 0
    http_version: str | None = None
    data: Any = None
    error: str | None = None
    category: str = "ok"

    def header(self, name: str) -> str | None:
        return self.headers.get(name.lower())

    @property
    def server_now(self) -> datetime | None:
        return _http_date(self.header("date"))

    @property
    def last_modified(self) -> datetime | None:
        return _http_date(self.header("last-modified"))

    @property
    def lm_age_seconds(self) -> float | None:
        now, modified = self.server_now, self.last_modified
        return None if now is None or modified is None else (now - modified).total_seconds()


def _http_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _classify(status: int) -> str:
    if status in (200, 304):
        return "ok"
    return "retryable" if status == 429 or status >= 500 else "fatal"


async def fetch(client: httpx.AsyncClient, url: str, headers: dict[str, str] | None = None) -> Fetch:
    out = Fetch(url=url)
    started = time.perf_counter()
    try:
        response = await client.get(url, headers=headers)
    except httpx.TransportError as exc:  # timeouts, connect and read errors: worth retrying in a real client
        out.error, out.category = type(exc).__name__, "retryable"
        return out
    out.ms = (time.perf_counter() - started) * 1000
    out.status = response.status_code
    out.headers = {k.lower(): v for k, v in response.headers.items() if k.lower() != "set-cookie"}
    out.cookie_names = [c.split("=", 1)[0] for c in response.headers.get_list("set-cookie")]
    out.wire_bytes = response.num_bytes_downloaded
    out.decoded_bytes = len(response.content)
    out.http_version = response.http_version
    out.category = _classify(response.status_code)
    if response.status_code == 200:
        try:
            out.data = response.json()
        except ValueError:
            out.category, out.error = "fatal", "200 response body is not JSON"
    return out


# --------------------------------------------------------------------------- small helpers


def section(title: str) -> None:
    print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")


def fmt_ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0f}ms"


def fmt_age(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}s"


def clock_seconds(text: object) -> float | None:
    match = _CLOCK.match(text) if isinstance(text, str) else None
    return None if match is None else int(match.group(1)) * 60 + float(match.group(2))


def iso(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def to_int(value: object) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def path_values(obj: Any, path: str) -> list[Any]:
    """Values at a dotted path. ``name[]`` fans out over a list. Absent keys yield ``_MISSING``."""

    nodes: list[Any] = [obj]
    for part in path.split("."):
        many = part.endswith("[]")
        key = part[:-2] if many else part
        following: list[Any] = []
        for node in nodes:
            value = node.get(key, _MISSING) if isinstance(node, dict) else _MISSING
            if many:
                following.extend(value if isinstance(value, list) else [_MISSING])
            else:
                following.append(value)
        nodes = following
    return nodes


def report_paths(obj: Any, paths: list[str]) -> None:
    for path in paths:
        values = path_values(obj, path)
        if not values:
            print(f"    {path:48s} (list is empty)")
            continue
        present = sum(v is not _MISSING and v is not None for v in values)
        absent = sum(v is _MISSING for v in values)
        sample = next((v for v in values if v is not _MISSING and v is not None), None)
        shown = repr(sample)[:34]
        note = f"  ABSENT x{absent}" if absent else ""
        print(f"    {path:48s} {present:>4}/{len(values):<4} e.g. {shown}{note}")


def describe(label: str, f: Fetch) -> None:
    print(f"  {label}: status={f.status} time={fmt_ms(f.ms)} category={f.category}" + (f" error={f.error}" if f.error else ""))
    if f.status is None:
        return
    print(
        f"    content-type={f.header('content-type')} wire={f.wire_bytes}B decoded={f.decoded_bytes}B "
        f"encoding={f.header('content-encoding')} http={f.http_version}"
    )
    print(
        f"    cache-control={f.header('cache-control') or '(absent)'} expires={f.header('expires') or '(absent)'} "
        f"age={f.header('age') or '(absent)'}"
    )
    print(
        f"    etag={f.header('etag') or '(absent)'} last-modified={f.header('last-modified') or '(absent)'} "
        f"server-date={f.header('date')} last-modified-age={fmt_age(f.lm_age_seconds)}"
    )


async def conditional_tests(client: httpx.AsyncClient, url: str, first: Fetch) -> None:
    """A plain repeat, then If-None-Match and If-Modified-Since built from the first response."""

    print("  conditional behaviour (requests sent immediately after the first):")
    attempts: list[tuple[str, dict[str, str] | None]] = [("plain repeat GET", None)]
    if first.header("etag"):
        attempts.append(("If-None-Match", {"If-None-Match": first.header("etag") or ""}))
    if first.header("last-modified"):
        attempts.append(("If-Modified-Since", {"If-Modified-Since": first.header("last-modified") or ""}))
    for name, extra in attempts:
        got = await fetch(client, url, extra)
        same = got.header("etag") == first.header("etag") and got.header("etag") is not None
        print(
            f"    {name:18s} -> status={got.status} bytes={got.decoded_bytes} time={fmt_ms(got.ms)} "
            f"etag_same_as_first={same} last-modified-age={fmt_age(got.lm_age_seconds)}"
        )


# --------------------------------------------------------------------------- 1. access and environment


def print_environment() -> None:
    section("0. Run environment (local; nothing here proves Cloud Run behaviour)")
    print(f"  utc now      : {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    print(f"  python/httpx : {platform.python_version()} / {httpx.__version__} on {platform.platform()}")
    try:
        name, aliases, addresses = socket.gethostbyname_ex("cdn.nba.com")
        print(f"  DNS cdn.nba.com: canonical={name} aliases={aliases} addresses={addresses}")
    except OSError as exc:
        print(f"  DNS cdn.nba.com: lookup failed ({type(exc).__name__})")


async def access_matrix() -> None:
    section("1. Endpoint accessibility: which request headers does the CDN accept? (scoreboard only)")
    variants: list[tuple[str, dict[str, str]]] = [
        ("httpx default headers", {}),
        ("User-Agent only (browser UA)", {"User-Agent": BROWSER_HEADERS["User-Agent"]}),
        ("Referer only", {"Referer": BROWSER_HEADERS["Referer"]}),
        ("full browser set minus Cache-Control", _NO_CACHE_CONTROL),
        ("full browser set (nba_api style)", BROWSER_HEADERS),
    ]
    for name, headers in variants:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers) as client:
            got = await fetch(client, SCOREBOARD_URL)
        print(
            f"  {name:40s} status={got.status} {fmt_ms(got.ms):>6} type={got.header('content-type')} "
            f"bytes={got.decoded_bytes} lm-age={fmt_age(got.lm_age_seconds)} cookies={got.cookie_names}"
        )
        await asyncio.sleep(1.0)


# --------------------------------------------------------------------------- 2. scoreboard


SCOREBOARD_PATHS = [
    "meta.time",
    "scoreboard.gameDate",
    "scoreboard.games[].gameId",
    "scoreboard.games[].gameStatus",
    "scoreboard.games[].gameStatusText",
    "scoreboard.games[].period",
    "scoreboard.games[].gameClock",
    "scoreboard.games[].gameTimeUTC",
    "scoreboard.games[].homeTeam.teamId",
    "scoreboard.games[].homeTeam.teamTricode",
    "scoreboard.games[].homeTeam.score",
    "scoreboard.games[].homeTeam.inBonus",
    "scoreboard.games[].homeTeam.timeoutsRemaining",
    "scoreboard.games[].awayTeam.teamId",
    "scoreboard.games[].awayTeam.teamTricode",
    "scoreboard.games[].awayTeam.score",
]


async def probe_scoreboard(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    section("2. Scoreboard")
    first = await fetch(client, SCOREBOARD_URL)
    describe("GET", first)
    if first.status != 200 or not isinstance(first.data, dict):
        print("  scoreboard is not usable from this client; nothing further can be tested.")
        return []
    print(f"  meta={first.data.get('meta')}  (raw meta.time is printed as returned; its timezone is not stated)")
    print("  field paths (present/total):")
    report_paths(first.data, SCOREBOARD_PATHS)
    games = path_values(first.data, "scoreboard.games")[0]
    games = games if isinstance(games, list) else []
    print(f"  games listed: {len(games)}  status counts (1=scheduled, 2=live, 3=final): "
          f"{dict(Counter(g.get('gameStatus') for g in games))}")
    for g in games:
        home, away = g.get("homeTeam", {}), g.get("awayTeam", {})
        print(
            f"    {g.get('gameId')} status={g.get('gameStatus')} {away.get('teamTricode')} {away.get('score')} @ "
            f"{home.get('teamTricode')} {home.get('score')} period={g.get('period')} clock={g.get('gameClock')!r} "
            f"text={str(g.get('gameStatusText')).strip()!r}"
        )
    await conditional_tests(client, SCOREBOARD_URL, first)
    return games


# --------------------------------------------------------------------------- 3. box score


BOX_PATHS = [
    "meta.time",
    "game.gameId",
    "game.gameStatus",
    "game.gameStatusText",
    "game.period",
    "game.gameClock",
    "game.homeTeam.teamId",
    "game.homeTeam.score",
    "game.homeTeam.statistics.foulsPersonal",
    "game.homeTeam.statistics.foulsTeam",
    "game.homeTeam.players[].personId",
    "game.homeTeam.players[].status",
    "game.homeTeam.players[].starter",
    "game.homeTeam.players[].oncourt",
    "game.homeTeam.players[].played",
    "game.homeTeam.players[].order",
    "game.homeTeam.players[].statistics.points",
    "game.homeTeam.players[].statistics.foulsPersonal",
    "game.homeTeam.players[].statistics.minutes",
    "game.awayTeam.teamId",
    "game.awayTeam.score",
    "game.awayTeam.players[].personId",
    "game.awayTeam.players[].oncourt",
    "game.awayTeam.players[].statistics.foulsPersonal",
]


@dataclass
class BoxView:
    home_id: int | None
    away_id: int | None
    score: dict[int, int | None]
    oncourt: dict[int, set[int]]
    starters: dict[int, set[int]]
    roster: dict[int, dict[int, str]]
    fouls: dict[int, int]
    period: Any
    clock: Any


def analyze_box(game: dict[str, Any]) -> BoxView:
    print("  per-team reconciliation inside the box score itself:")
    view = BoxView(None, None, {}, {}, {}, {}, {}, game.get("period"), game.get("gameClock"))
    for side in ("homeTeam", "awayTeam"):
        team = game.get(side) or {}
        tid = to_int(team.get("teamId"))
        players = team.get("players") or []
        if tid is None:
            print(f"    {side}: teamId missing")
            continue
        if side == "homeTeam":
            view.home_id = tid
        else:
            view.away_id = tid
        view.score[tid] = to_int(team.get("score"))
        view.oncourt[tid] = {p["personId"] for p in players if str(p.get("oncourt")) == "1"}
        view.starters[tid] = {p["personId"] for p in players if str(p.get("starter")) == "1"}
        view.roster[tid] = {p["personId"]: p.get("name", "?") for p in players}
        for p in players:
            view.fouls[p["personId"]] = to_int((p.get("statistics") or {}).get("foulsPersonal")) or 0
        stats = [p.get("statistics") or {} for p in players]
        points = sum(to_int(s.get("points")) or 0 for s in stats)
        player_fouls = sum(to_int(s.get("foulsPersonal")) or 0 for s in stats)
        team_fouls = to_int((team.get("statistics") or {}).get("foulsPersonal"))
        statuses = Counter((p.get("status"), str(p.get("played")), str(p.get("oncourt"))) for p in players)
        trouble = [f"{p.get('nameI')}({p['statistics'].get('foulsPersonal')})" for p in players
                   if (to_int((p.get("statistics") or {}).get("foulsPersonal")) or 0) >= 4]
        print(
            f"    {team.get('teamTricode')}: score={team.get('score')} sum(player points)={points} "
            f"| team PF={team_fouls} sum(player PF)={player_fouls} "
            f"| on court={len(view.oncourt[tid])} starters={len(view.starters[tid])} players={len(players)}"
        )
        print(f"      (status, played, oncourt) counts: {dict(statuses)}  PF>=4: {trouble or 'none'}")
        normal = set(next((p for p in players if p.get("status") == "ACTIVE"), {}))
        extras = {k: p[k] for p in players if p.get("status") != "ACTIVE" for k in set(p) - normal}
        inactive = next((p for p in players if p.get("status") != "ACTIVE"), None)
        if inactive is not None:
            shown = {k: v for k, v in inactive.items() if k != "statistics"}
            print(f"      non-ACTIVE player example: {shown}  extra keys vs ACTIVE: {sorted(extras) or 'none'}")
    return view


# --------------------------------------------------------------------------- 4. play-by-play


PBP_PATHS = [
    "game.gameId",
    "game.actions[].actionNumber",
    "game.actions[].orderNumber",
    "game.actions[].period",
    "game.actions[].clock",
    "game.actions[].timeActual",
    "game.actions[].edited",
    "game.actions[].actionType",
    "game.actions[].subType",
    "game.actions[].personId",
    "game.actions[].teamId",
    "game.actions[].scoreHome",
    "game.actions[].scoreAway",
    "game.actions[].description",
    "game.actions[].shotResult",
    "game.actions[].foulPersonalTotal",
]


def _inversions(actions: list[dict[str, Any]], key: str) -> int | None:
    values = [a.get(key) for a in actions]
    if any(v is None for v in values):
        return None
    return sum(1 for left, right in zip(values, values[1:]) if right < left)


def _scores(actions: list[dict[str, Any]], key: str, home_id: int | None, away_id: int | None) -> dict[str, Any]:
    """Latest running score by one ordering, and points re-derived from made shots (independent of the feed's score)."""

    ordered = sorted(actions, key=lambda a: (a.get(key) is None, a.get(key)))
    scored = [a for a in ordered if to_int(a.get("scoreHome")) is not None and to_int(a.get("scoreAway")) is not None]
    latest = (to_int(scored[-1]["scoreHome"]), to_int(scored[-1]["scoreAway"])) if scored else (None, None)
    drops = sum(
        1
        for left, right in zip(scored, scored[1:])
        if to_int(right["scoreHome"]) < to_int(left["scoreHome"]) or to_int(right["scoreAway"]) < to_int(left["scoreAway"])
    )
    derived = {home_id: 0, away_id: 0}
    for a in actions:
        if a.get("shotResult") != "Made" or a.get("teamId") not in derived:
            continue
        derived[a["teamId"]] += {"2pt": 2, "3pt": 3, "freethrow": 1}.get(a.get("actionType"), 0)
    return {"latest": latest, "decreases": drops, "derived": (derived.get(home_id), derived.get(away_id))}


def _replay(actions: list[dict[str, Any]], key: str, box: BoxView) -> tuple[dict[int, set[int]], int, int]:
    """Replay substitutions from the box-score starters; count actors who were not on court when they acted."""

    court = {tid: set(players) for tid, players in box.starters.items()}
    ordered = sorted(actions, key=lambda a: (a.get(key) is None, a.get(key)))
    checked = violations = 0
    for a in ordered:
        tid, pid, kind = a.get("teamId"), a.get("personId"), a.get("actionType")
        if tid not in court or pid not in box.roster.get(tid, {}):
            continue
        if kind == "substitution":
            (court[tid].discard if a.get("subType") == "out" else court[tid].add)(pid)
        elif kind in _ACTOR_TYPES:
            checked += 1
            violations += pid not in court[tid]
    return court, checked, violations


def analyze_pbp(actions: list[dict[str, Any]], box: BoxView | None) -> None:
    print(f"  actions: {len(actions)}")
    print("  field paths (present/total):")
    report_paths({"game": {"actions": actions}}, [p for p in PBP_PATHS if p != "game.gameId"])
    # Ordering. The list order is the feed's own; each key is tested against it.
    numbers = [a["actionNumber"] for a in actions if "actionNumber" in a]
    order = [a["orderNumber"] for a in actions if "orderNumber" in a]
    gaps = (max(numbers) - min(numbers) + 1 - len(set(numbers))) if numbers else None
    print(
        f"  ordering: list-order inversions actionNumber={_inversions(actions, 'actionNumber')} "
        f"orderNumber={_inversions(actions, 'orderNumber')} timeActual={_inversions(actions, 'timeActual')}; "
        f"duplicate actionNumbers={len(numbers) - len(set(numbers))} duplicate orderNumbers={len(order) - len(set(order))} "
        f"missing actionNumbers in range={gaps}"
    )
    by_action = sorted(actions, key=lambda a: a.get("actionNumber", -1))
    inverted = sum(1 for l, r in zip(by_action, by_action[1:]) if r.get("orderNumber", 0) < l.get("orderNumber", 0))
    print(f"  orderNumber falls between consecutive actionNumbers {inverted} times (0 would mean the two keys agree)")
    # Type matrix: where personId / teamId are legitimately absent.
    kinds = Counter((a.get("actionType"), a.get("subType")) for a in actions)
    print(f"  (actionType, subType) counts: {kinds.most_common(30)}")
    by_type: dict[str, list[dict[str, Any]]] = {}
    for a in actions:
        by_type.setdefault(str(a.get("actionType")), []).append(a)
    print("  per actionType: n, personId filled, teamId filled")
    for kind, rows in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
        pid = sum(r.get("personId") not in (None, 0) for r in rows)
        tid = sum(r.get("teamId") not in (None, 0) for r in rows)
        print(f"    {kind:12s} n={len(rows):>4} personId={pid:>4} teamId={tid:>4}")
    # Edits: how long after the event was the record last touched?
    lags: list[tuple[float, dict[str, Any]]] = []
    for a in actions:
        happened, touched = iso(a.get("timeActual")), iso(a.get("edited"))
        if happened and touched:
            lags.append(((touched - happened).total_seconds(), a))
    if lags:
        values = sorted(v for v, _ in lags)
        p95 = values[min(len(values) - 1, int(0.95 * len(values)))]
        print(
            f"  edited - timeActual (s): n={len(values)} median={statistics.median(values):.1f} p95={p95:.1f} "
            f"max={values[-1]:.1f}; >30s: {sum(v > 30 for v in values)}  >300s: {sum(v > 300 for v in values)}"
        )
        for lag, a in sorted(lags, key=lambda x: -x[0])[:3]:
            print(f"    largest: actionNumber={a.get('actionNumber')} {a.get('actionType')}/{a.get('subType')} "
                  f"+{lag:.0f}s {str(a.get('description'))[:60]!r}")
    if box is None or box.home_id is None:
        return
    # Scoring: feed running score vs points re-derived from made shots vs box score.
    print("  score reconciliation (home, away):")
    box_score = (box.score.get(box.home_id), box.score.get(box.away_id))
    for key in ("actionNumber", "orderNumber"):
        s = _scores(actions, key, box.home_id, box.away_id)
        print(f"    by {key:12s}: latest running score={s['latest']} decreases along order={s['decreases']} "
              f"re-derived from made shots={s['derived']}  box score={box_score}")
    # Fouls: feed running totals vs box score.
    peak: dict[int, int] = {}
    for a in actions:
        if a.get("actionType") == "foul" and a.get("personId") and to_int(a.get("foulPersonalTotal")) is not None:
            peak[a["personId"]] = max(peak.get(a["personId"], 0), to_int(a["foulPersonalTotal"]) or 0)
    mismatched = {pid: (peak.get(pid, 0), box.fouls.get(pid)) for pid in set(peak) | {p for p, n in box.fouls.items() if n}
                  if peak.get(pid, 0) != box.fouls.get(pid)}
    print(f"  fouls: players with a foul action={len(peak)}; feed max foulPersonalTotal vs box PF mismatches="
          f"{len(mismatched)} {dict(list(mismatched.items())[:5]) or ''}  (pairs are (feed, box))")
    foul_types = Counter(a.get("subType") for a in actions if a.get("actionType") == "foul")
    print(f"    foul subTypes: {dict(foul_types)}")
    # Lineups: replay substitutions and compare with the box score's on-court flags.
    print("  lineup reconciliation (replay of substitution actions from box-score starters):")
    for key in ("actionNumber", "orderNumber"):
        court, checked, bad = _replay(actions, key, box)
        agree = {tid: court[tid] == box.oncourt.get(tid) for tid in court}
        print(f"    by {key:12s}: final lineups equal box on-court flags={agree}; sizes={ {t: len(c) for t, c in court.items()} }; "
              f"actors not on court when acting={bad}/{checked}")
        for tid, ok in agree.items():
            if not ok:
                names = box.roster.get(tid, {})
                print(f"      team {tid} replay-only={[names.get(i, i) for i in court[tid] - box.oncourt.get(tid, set())]} "
                      f"box-only={[names.get(i, i) for i in box.oncourt.get(tid, set()) - court[tid]]}")


# --------------------------------------------------------------------------- 5. observation of one game


@dataclass
class Poll:
    box: Fetch
    pbp: Fetch
    at: datetime


def _actions(f: Fetch) -> list[dict[str, Any]]:
    if not isinstance(f.data, dict):
        return []
    found = path_values(f.data, "game.actions")[0]
    return found if isinstance(found, list) else []


def _diff(previous: dict[int, dict[str, Any]], current: dict[int, dict[str, Any]], tally: dict[str, Any]) -> None:
    top_action = max(previous, default=-1)
    top_order = max((a.get("orderNumber", -1) for a in previous.values()), default=-1)
    for number, action in current.items():
        if number not in previous:
            late = number < top_action or action.get("orderNumber", top_order + 1) < top_order
            tally["added_late" if late else "added_tail"] += 1
            if late and len(tally["examples"]) < 4:
                tally["examples"].append(f"late insert actionNumber={number} {action.get('actionType')}/{action.get('subType')} "
                                         f"orderNumber={action.get('orderNumber')} (previous max {top_order})")
        elif previous[number] != action:
            fields = sorted(k for k in set(previous[number]) | set(action) if previous[number].get(k) != action.get(k))
            tally["changed"] += 1
            tally["fields"].update(fields)
            if len(tally["examples"]) < 4:
                detail = {k: (previous[number].get(k), action.get(k)) for k in fields if k != "edited"}
                tally["examples"].append(f"changed actionNumber={number} {action.get('actionType')}: {str(detail)[:150]}")
    tally["removed"] += sum(1 for n in previous if n not in current)


async def probe_game(client: httpx.AsyncClient, gid: str, observe: float, interval: float) -> None:
    section(f"3. Box score and play-by-play for game {gid}")
    box_url, pbp_url = BOXSCORE_URL.format(gid=gid), PBP_URL.format(gid=gid)
    polls: list[Poll] = []
    tally: dict[str, Any] = {"added_tail": 0, "added_late": 0, "changed": 0, "removed": 0, "fields": Counter(), "examples": []}
    previous: dict[int, dict[str, Any]] | None = None
    count = 1 + (int(observe // interval) if observe > 0 else 0)
    for i in range(count):
        if i:
            await asyncio.sleep(interval)
        box, pbp = await asyncio.gather(fetch(client, box_url), fetch(client, pbp_url))
        polls.append(Poll(box, pbp, datetime.now(timezone.utc)))
        current = {a["actionNumber"]: a for a in _actions(pbp) if "actionNumber" in a}
        if previous is not None and pbp.status == 200:
            _diff(previous, current, tally)
        if pbp.status == 200:
            previous = current
    first = polls[0]
    print("  --- first response, box score ---")
    describe("GET", first.box)
    print("  --- first response, play-by-play ---")
    describe("GET", first.pbp)
    box_view: BoxView | None = None
    if first.box.status == 200 and isinstance(first.box.data, dict):
        game = first.box.data.get("game") or {}
        print(f"  box meta={first.box.data.get('meta')}")
        print(f"  box state: status={game.get('gameStatus')} text={game.get('gameStatusText')!r} period={game.get('period')} "
              f"clock={game.get('gameClock')!r}")
        if game.get("gameStatus") != 2:
            print(f"  WARNING: this game is not live (gameStatus={game.get('gameStatus')}). Results show structure only.")
        print("  box-score field paths (present/total):")
        report_paths(first.box.data, BOX_PATHS)
        box_view = analyze_box(game)
    if first.pbp.status == 200:
        print("  --- play-by-play analysis (latest poll) ---")
        latest = next((p.pbp for p in reversed(polls) if p.pbp.status == 200), first.pbp)
        analyze_pbp(_actions(latest), box_view)
    print("  --- conditional behaviour (box score) ---")
    await conditional_tests(client, box_url, first.box)
    print("  --- conditional behaviour (play-by-play) ---")
    await conditional_tests(client, pbp_url, first.pbp)
    print(f"\n  --- repeated polling: {len(polls)} polls, {interval:.0f}s apart ---")
    print("  #  box: status ms  wire  last-mod-age  period clock score     | pbp: status ms  wire  last-mod-age actions  newest-event-age")
    for n, poll in enumerate(polls, 1):
        game = (poll.box.data or {}).get("game", {}) if isinstance(poll.box.data, dict) else {}
        score = f"{(game.get('awayTeam') or {}).get('score')}-{(game.get('homeTeam') or {}).get('score')}"
        stamps = [iso(a.get("timeActual")) for a in _actions(poll.pbp)]
        newest = max((s for s in stamps if s), default=None)
        age = None if newest is None or poll.pbp.server_now is None else (poll.pbp.server_now - newest).total_seconds()
        print(f"  {n:<2} {poll.box.status} {fmt_ms(poll.box.ms):>6} {poll.box.wire_bytes!s:>6} {fmt_age(poll.box.lm_age_seconds):>7} "
              f"{game.get('period')!s:>3} {game.get('gameClock')!s:>12} {score:>8} | "
              f"{poll.pbp.status} {fmt_ms(poll.pbp.ms):>6} {poll.pbp.wire_bytes!s:>6} {fmt_age(poll.pbp.lm_age_seconds):>7} "
              f"{len(_actions(poll.pbp)):>5}  {fmt_age(age):>7}")
    etags = [p.pbp.header("etag") for p in polls if p.pbp.status == 200]
    print(f"  play-by-play distinct ETags across polls: {len(set(etags))} of {len(etags)}")
    print(f"  play-by-play changes between polls: added at tail={tally['added_tail']} inserted before existing "
          f"actions={tally['added_late']} edited in place={tally['changed']} removed={tally['removed']}")
    if tally["fields"]:
        print(f"    fields that changed on existing actions: {dict(tally['fields'])}")
    for line in tally["examples"]:
        print(f"    {line}")
    if len(polls) < 2:
        print("    (single poll: no cross-poll comparison was possible)")
    elif not (tally["added_late"] or tally["changed"] or tally["removed"]):
        print("    No retroactive change was observed in this window. That is not evidence that none occurs.")


# --------------------------------------------------------------------------- 6. fan-out across live games


async def fanout(client: httpx.AsyncClient, games: list[dict[str, Any]]) -> None:
    section(f"4. Fan-out: one concurrent round for all {len(games)} live games (box + play-by-play)")
    gate = asyncio.Semaphore(FANOUT_CONCURRENCY)

    async def one(url: str) -> Fetch:
        async with gate:
            return await fetch(client, url)

    started = time.perf_counter()
    results = await asyncio.gather(*[
        asyncio.gather(one(BOXSCORE_URL.format(gid=g["gameId"])), one(PBP_URL.format(gid=g["gameId"]))) for g in games
    ])
    total = (time.perf_counter() - started) * 1000
    for g, (box, pbp) in zip(games, results):
        print(f"  {g['gameId']} box: {box.status} {fmt_ms(box.ms):>6} {box.wire_bytes}B | pbp: {pbp.status} {fmt_ms(pbp.ms):>6} "
              f"{pbp.wire_bytes}B actions={len(_actions(pbp))}")
    ok = sum(f.status == 200 for pair in results for f in pair)
    print(f"  {ok}/{2 * len(games)} requests returned 200; whole round took {total:.0f}ms with concurrency {FANOUT_CONCURRENCY}")


# --------------------------------------------------------------------------- entry point


def pick_live(games: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The live game furthest along (highest period, least clock): the busiest one to observe."""

    live = [g for g in games if g.get("gameStatus") == 2]
    return max(live, key=lambda g: (to_int(g.get("period")) or 0, -(clock_seconds(g.get("gameClock")) or 0)), default=None)


async def run(args: argparse.Namespace) -> int:
    print_environment()
    if not args.skip_access_matrix:
        await access_matrix()
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=BROWSER_HEADERS, limits=httpx.Limits(max_connections=10)) as client:
        games = await probe_scoreboard(client)
        if not games:
            return 2
        live = [g for g in games if g.get("gameStatus") == 2]
        target = args.game_id or (pick_live(games) or {}).get("gameId")
        if target is None:
            section("3. Box score and play-by-play")
            print("  No game is live and no --game-id was given. Box-score and play-by-play validation requires an")
            print("  active game, so those sections were NOT run and nothing is reported for them.")
            return 0
        await probe_game(client, target, args.observe, args.interval)
        if live and not args.skip_fanout:
            await fanout(client, live)
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only NBA live-feed feasibility probe (Phase 0).")
    parser.add_argument("game_id", nargs="?", help="10-digit NBA game id; default is the most advanced live game")
    parser.add_argument("--observe", type=float, default=45.0, help=f"seconds to keep re-polling the game (0 = once, max {MAX_OBSERVE_SECONDS:.0f})")
    parser.add_argument("--interval", type=float, default=15.0, help=f"seconds between polls (min {MIN_INTERVAL_SECONDS:.0f})")
    parser.add_argument("--skip-access-matrix", action="store_true", help="skip the header-variant accessibility test")
    parser.add_argument("--skip-fanout", action="store_true", help="skip the all-live-games concurrent round")
    args = parser.parse_args(argv)
    if args.game_id is not None and _GAME_ID.fullmatch(args.game_id) is None:
        parser.error("game_id must be 10 digits")
    args.interval = max(args.interval, MIN_INTERVAL_SECONDS)
    args.observe = min(max(args.observe, 0.0), MAX_OBSERVE_SECONDS)
    return args


def main() -> int:
    return asyncio.run(run(parse_args(sys.argv[1:])))


if __name__ == "__main__":
    raise SystemExit(main())
