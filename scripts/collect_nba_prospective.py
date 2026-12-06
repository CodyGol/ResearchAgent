"""Collect one current NBA slate. Does not call the historical odds endpoint."""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import httpx

from config import settings
from services.nba.elo import ELO_VERSION
from services.nba.evaluate import predict_upcoming
from services.nba.games_page import page_props, schedule_document
from services.nba.kalshi_fetch import fetch_kalshi
from services.nba.market_pilot import evaluate_pilot
from services.nba import checkpoints
from services.nba.odds_budget import ASSUMED_CREDITS_PER_REQUEST, allows_request
from services.nba.prospective import (
    CURRENT_CREDITS_PER_REQUEST,
    AppendLog,
    LedgerRun,
    build_observations,
    comparable_rows,
    current_odds_url,
    slate_audit,
    summarize,
)
from services.nba.reliability import (
    LOCK_HELD_ENV,
    PARTIAL_RESPONSE,
    awake_seconds,
    consume_attempt,
    decide_collection,
    exclusive_lock,
    missed_window_records,
    notify_window,
)
from services.nba.results import load_result_file
from services.nba.schedule import parse_nba_schedule
from services.sports.odds_api import NBA_MARKETS, NBA_SPORT_KEY, REGION

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "data" / "nba" / "prospective" / "observations.jsonl"
RUN_PATH = ROOT / "data" / "nba" / "prospective" / "runs.jsonl"
LOCK_PATH = ROOT / "data" / "nba" / "prospective" / "collector.lock"
DOC_PATH = ROOT / "docs" / "NBA_PROSPECTIVE_MARKET_DATA.md"
GAMES_PAGE = "https://www.nba.com/games"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def main() -> None:
    """Collect one slate. Run directly, it takes the collector lock; the tick that starts it already holds it."""

    if "historical" in current_odds_url():
        raise SystemExit("Refusing to call the historical odds endpoint.")
    held = None
    if os.environ.get(LOCK_HELD_ENV) != "1":
        held = exclusive_lock(LOCK_PATH)
        if held is None:
            print("mode duplicate_invocation odds_requests 0")
            return
    try:
        _collect_once()
    finally:
        if held is not None:
            held.close()


def _collect_once() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    observations = AppendLog(LOG_PATH)
    runs = AppendLog(RUN_PATH)
    try:
        events = _official_events()
    except SystemExit as exc:
        run = _run(now, {"requests_made": 0}, "schedule_unavailable")
        runs.append(run)
        _note_coverage([], observations, runs, now, None)
        print("mode", "schedule_unavailable", "odds_requests", 0, "detail", exc)
        raise
    prior = _run_rows(runs)
    remaining = next((run.credits_remaining for run in reversed(prior) if run.credits_remaining is not None), None)
    decision = decide_collection(
        events,
        now,
        observations.observations(),
        prior,
        quota_remaining=remaining,
        credit_floor=settings.odds_credit_floor,
        retry_limit=settings.odds_max_retries,
    )
    selected = [event for event in events if str(event.provider_ids.get("nba")) in set(decision.game_ids)]
    _write_doc(selected, decision.skip_reason or "window", decision.request_odds, observations.observations(), prior, None)
    if not decision.request_odds:
        run = _run(now, {"requests_made": 0}, decision.skip_reason or "skip")
        run.skip_reason = decision.skip_reason
        runs.append(run)
        _write_doc(selected, run.mode, False, observations.observations(), _run_rows(runs), (run, [], 0))
        misses = _note_coverage(events, observations, runs, now, decision.cluster_tip)
        captured = _checkpoints(events, now, observations, runs)
        print(
            "mode",
            run.mode,
            "skip",
            decision.skip_reason,
            "odds_requests",
            0,
            "missed_windows",
            misses,
            "checkpoints",
            captured,
            "next_tip",
            decision.cluster_tip.isoformat() if decision.cluster_tip else "none",
            "window_opens",
            decision.window_opens.isoformat() if decision.window_opens else "none",
        )
        return
    payload, stored, kalshi_requests, run = _collect_with_retries(
        selected,
        now,
        decision.retries_remaining,
        observations,
        runs,
        remaining=remaining,
        floor=settings.odds_credit_floor,
        backoff=settings.odds_retry_backoff_seconds,
    )
    _note_coverage(events, observations, runs, now, decision.cluster_tip)
    _write_doc(selected, "window", True, observations.observations(), _run_rows(runs), (run, stored, kalshi_requests))
    print(
        "mode",
        "window",
        "games",
        len(selected),
        "odds_requests",
        run.requests_made,
        "stored",
        stored.count("persisted"),
        "duplicates",
        stored.count("duplicate"),
        "kalshi_requests",
        kalshi_requests,
    )


def _official_events():
    response = httpx.get(GAMES_PAGE, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}, timeout=30)
    if response.status_code != 200:
        raise SystemExit(f"NBA games page returned HTTP {response.status_code}. No odds request was sent.")
    parsed = parse_nba_schedule(schedule_document(page_props(response.text)))
    if not parsed.events:
        raise SystemExit("NBA games page produced no official games. No odds request was sent.")
    return parsed.events


def _odds(enabled: bool) -> tuple[list[object] | None, dict[str, object]]:
    if not enabled:
        return None, {"requests_made": 0}
    key = (settings.the_odds_api_key or "").strip()
    if not key:
        return None, {"requests_made": 0, "http_status": None}
    response = httpx.get(
        current_odds_url(),
        params={"apiKey": key, "regions": REGION, "markets": NBA_MARKETS, "oddsFormat": "american"},
        timeout=30,
    )
    audit: dict[str, object] = {
        "requests_made": 1,
        "http_status": response.status_code,
        "credits_remaining": _header_int(response.headers, "x-requests-remaining"),
        "credits_used": _header_int(response.headers, "x-requests-used"),
        "credits_last": _header_int(response.headers, "x-requests-last"),
    }
    if response.status_code != 200:
        return None, audit
    body = response.json()
    if not isinstance(body, list):
        return None, audit
    audit.update(slate_audit(body))
    return body, audit


def _collect_with_retries(
    selected,
    now,
    retries_remaining: int,
    observations: AppendLog,
    runs: AppendLog,
    *,
    remaining: int | None = None,
    floor: int = 0,
    backoff: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
):
    """Send the window request. A retry waits `backoff` seconds and is skipped if it would breach the credit floor."""

    payload: list[object] | None = None
    audit: dict[str, object] = {"requests_made": 0}
    attempt = 0
    run = _run(now, audit, "window", attempt)
    while True:
        attempt += 1
        requested_at = datetime.now(timezone.utc).replace(microsecond=0)
        try:
            payload, audit = _odds(True)
        except httpx.HTTPError:
            payload, audit = None, {"requests_made": 1, "http_status": None}
        audit["requested_at"] = requested_at
        run = _run(now, audit, "window", attempt)
        if audit.get("http_status") == 200 and payload is None:
            run.skip_reason = PARTIAL_RESPONSE
        runs.append(run)
        if audit.get("requests_made") == 0:
            break
        reported = audit.get("credits_remaining")
        if isinstance(reported, int):
            remaining = reported
        elif remaining is not None:
            remaining -= ASSUMED_CREDITS_PER_REQUEST  # headers are missing: assume the request was charged
        action, retries_remaining = consume_attempt(
            audit.get("http_status") if isinstance(audit.get("http_status"), int) or audit.get("http_status") is None else None,
            retries_remaining,
        )
        if action != "retry" or not allows_request(remaining, floor):
            break
        sleep(backoff)
    if not payload:
        return payload, [], 0, run
    predictions = {str(event.provider_ids["nba"]): _elo(event, now) for event in selected}
    contracts, books, trades, kalshi_requests = fetch_kalshi(selected, True)
    rows = build_observations(selected, payload, predictions, contracts, books, trades, now)
    return payload, [observations.append(row) for row in rows], kalshi_requests, run


def _checkpoints(events, now: datetime, observations: AppendLog, runs: AppendLog) -> int:
    """Opt-in research captures before the window. Does nothing, and reads nothing, unless enabled."""

    if not settings.nba_checkpoint_minutes.strip() or settings.nba_checkpoint_credit_cap <= 0:
        return 0
    try:
        minutes = checkpoints.parse_minutes(settings.nba_checkpoint_minutes)
    except checkpoints.CheckpointConfigError as exc:
        print("checkpoints refused:", exc)
        return 0
    prior = _run_rows(runs)
    known = [run.credits_remaining for run in prior if run.credits_remaining is not None]
    due = checkpoints.due_checkpoints(
        events,
        now,
        prior,
        minutes=minutes,
        cap=settings.nba_checkpoint_credit_cap,
        game_ids=checkpoints.parse_game_ids(settings.nba_checkpoint_game_ids),
        remaining=known[-1] if known else None,
        floor=settings.odds_credit_floor,
    )
    for item in due:
        ids = set(item.game_ids)
        selected = [event for event in events if str(event.provider_ids.get("nba")) in ids]
        _capture_checkpoint(item, selected, now, observations, runs)
    return len(due)


def _capture_checkpoint(item, selected, now: datetime, observations: AppendLog, runs: AppendLog) -> None:
    """One request, never retried. The run row is written first and keys the checkpoint so it cannot repeat."""

    requested_at = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        payload, audit = _odds(True)
    except httpx.HTTPError:
        payload, audit = None, {"requests_made": 1, "http_status": None}
    audit["requested_at"] = requested_at
    run = _run(now, audit, checkpoints.MODE, 1, key=item.key)
    run.skip_reason = item.key
    runs.append(run)
    if not payload:
        return
    predictions = {str(event.provider_ids["nba"]): _elo(event, now) for event in selected}
    contracts, books, trades, _requests = fetch_kalshi(selected, True)
    tag = f"checkpoint:{item.minutes}"
    for row in build_observations(selected, payload, predictions, contracts, books, trades, now):
        observations.append(row.model_copy(update={"detail": f"{row.detail}; {tag}" if row.detail else tag}))


def _note_coverage(events, observations: AppendLog, runs: AppendLog, now: datetime, tipoff: datetime | None) -> int:
    """Record closed misses. A sleeping Mac is not woken, and missed windows are not priced."""

    recorded = missed_window_records(events, observations.observations(), _run_rows(runs), now)
    for row in recorded:
        observations.append(row)
    stamp = tipoff.isoformat() if tipoff is not None else ""
    sent = any(run.mode == "prewindow_notice" and run.skip_reason == stamp for run in _run_rows(runs))
    if notify_window(now, tipoff, sent):
        text = f"NBA collection window opens soon for tip {stamp}"
        subprocess.run(
            ["osascript", "-e", f'display notification "{text}" with title "NBA collection"'],
            check=False,
        )
        notice = _run(now, {"requests_made": 0}, "prewindow_notice")
        notice.skip_reason = stamp
        runs.append(notice)
    seconds = awake_seconds(now, tipoff)
    if seconds is not None:
        _hold_awake(seconds)
    return len(recorded)


def _hold_awake(seconds: int) -> None:
    """Process-scoped idle assertion until the window closes. System sleep settings stay as they are."""

    pid_path = ROOT / "data" / "nba" / "prospective" / "caffeinate.pid"
    if _pid_alive(pid_path):
        return
    process = subprocess.Popen(
        ["caffeinate", "-i", "-t", str(seconds)],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pid_path.write_text(str(process.pid))


def _pid_alive(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        os.kill(int(path.read_text().strip()), 0)
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return True


def _run(now: datetime, audit: dict[str, object], mode: str, attempt: int = 0, key: str = "") -> LedgerRun:
    status = audit.get("http_status")
    suffix = f"|{key}" if key else ""
    requested_at = audit.get("requested_at")
    return LedgerRun(
        run_id=hashlib.sha256(f"{now.isoformat()}|{mode}|{status}|{attempt}{suffix}".encode()).hexdigest()[:32],
        observed_at=now,
        endpoint=current_odds_url(),
        requests_made=int(audit.get("requests_made") or 0),
        http_status=status if isinstance(status, int) else None,
        credits_last=audit.get("credits_last") if isinstance(audit.get("credits_last"), int) else None,
        credits_used=audit.get("credits_used") if isinstance(audit.get("credits_used"), int) else None,
        credits_remaining=audit.get("credits_remaining") if isinstance(audit.get("credits_remaining"), int) else None,
        events_returned=int(audit.get("events_returned") or 0),
        books_seen=list(audit.get("books_seen") or []),
        events_with_both_sides=int(audit.get("events_with_both_sides") or 0),
        events_with_bookmaker_timestamp=int(audit.get("events_with_bookmaker_timestamp") or 0),
        historical_endpoint_called=False,
        mode=mode,
        skip_reason=None if mode == "window" else mode,
        requested_at=requested_at if isinstance(requested_at, datetime) else None,
        attempt=attempt or None,
    )


def _elo(event, now: datetime):
    history = [
        game
        for game in load_result_file(ROOT / "data" / "nba" / "bref_completed_games.json").games
        if game.start_time < event.start_time
    ]
    predictions = predict_upcoming(
        history,
        canonical_game_id=event.canonical_key or f"nba:{event.provider_ids['nba']}",
        home_id=event.home.id,
        away_id=event.away.id,
        league_date=event.game_date,
        start_time=event.start_time,
        predicted_at=now,
    )
    elo = next(item for item in predictions if item.model_version == ELO_VERSION)
    return elo


def _run_rows(log: AppendLog) -> list[LedgerRun]:
    if not log.path.exists():
        return []
    rows: list[LedgerRun] = []
    for line in log.path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(LedgerRun.model_validate_json(line))
    return rows


def _header_int(headers: httpx.Headers, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _write_doc(selected, mode: str, request_odds: bool, observations, runs, outcome) -> None:
    summary = summarize(observations, runs)
    evaluation = evaluate_pilot(comparable_rows(observations, {}))
    lines = [
        "# Prospective NBA market data",
        "",
        "Champion remains `nba-elo-v1`. The locked 2026-27 test is not recomputed. No historical odds request is made, and no paid archive is purchased.",
        "",
        "## Collection strategy",
        "",
        "The current Odds API plan serves `GET /v4/sports/basketball_nba/odds`. The October 2026 NFL dry run showed the cost rule in the response headers: one region times the number of markets. US moneylines are one market, so one request costs 1 credit and returns the whole upcoming slate. Bookmaker `last_update` is present on that payload, and both outcomes are required before a book is kept.",
        "",
        f"Expected cost of a due collection: {CURRENT_CREDITS_PER_REQUEST} credit. Games that share the 15-minute window share that request. A clock with no game in the window makes no request after the first audit slate has been stored.",
        "",
        "The official CDN schedule currently returns HTTP 403. Identity for a collection comes from the NBA.com games page for the selected league date: `gameId`, `teamId`, and `gameTimeUtc`. The existing schedule parser rejects a card that fails those checks. Team names are only used to find the matching moneyline inside a snapshot that was already joined to that official id.",
        "",
        "The observation window is the scheduled tip minus 15 minutes, plus or minus 5 minutes. The Elo probability is generated at the collection time. A bookmaker timestamp after that time, after tipoff, or more than 15 minutes older than the cutoff is stored and marked invalid. It is not a comparison.",
        "",
        "On 2026-12-03 the odds `commence_time` was exactly 10 minutes after NBA.com `gameTimeUtc` for every game on the slate. A moneyline is joined only when both official teams match and exactly one event is inside that 10-minute gap. Two events in the gap are rejected. The NFL two-minute kickoff rule is unchanged.",
        "",
        "Kalshi bids, executable asks, sizes, and the last trade are stored on a separate row. The last trade is not an executable price. No expected value is calculated.",
        "",
        f"This run's mode before the odds call: `{mode}`. Odds request planned: {request_odds}.",
        "",
        "| Official id | League date | Matchup | Tipoff | Window |",
        "| --- | --- | --- | --- | --- |",
    ]
    for event in selected:
        lines.append(
            f"| {event.provider_ids.get('nba')} | {event.game_date.isoformat()} | {event.away.id} at {event.home.id} | {event.start_time.isoformat()} | {mode} |"
        )
    if not selected:
        lines.append("| — | — | — | — | idle |")
    lines.extend(
        [
            "",
            "## Stored observations",
            "",
            f"Games: {summary['games']}. Model rows: {summary['model_rows']}. Sportsbook rows: {summary['sportsbook_rows']}. Kalshi rows: {summary['kalshi_rows']}. Valid matched comparisons: {summary['valid_comparisons']}.",
            f"Odds requests recorded: {summary['requests_made']}. Credits consumed, from `x-requests-last`: {summary['credits_consumed']}. Historical calls: {summary['historical_calls']}.",
            f"Teams: {', '.join(summary['teams']) if summary['teams'] else 'none'}. Months: {', '.join(summary['months']) if summary['months'] else 'none'}. Market types: {', '.join(summary['market_types']) if summary['market_types'] else 'none'}.",
            "",
            "Status counts:",
            "",
        ]
    )
    for status, count in sorted(summary["statuses"].items()):
        lines.append(f"- `{status}`: {count}")
    lines.extend(
        [
            "",
            "The first request used the two-minute commence tolerance, so those three games stayed `odds_unmatched`. The saved response was joined afterward with the 10-minute rule and was not requested again. The priced rows are `outside_window` because this collection ran hours before tip. They are not valid comparisons.",
        ]
    )
    if outcome is not None:
        run, stored, kalshi_requests = outcome
        lines.extend(
            [
                "",
                f"Latest odds HTTP status: {run.http_status}. Events in that response: {run.events_returned}. Events with both moneylines: {run.events_with_both_sides}. Events with a bookmaker timestamp: {run.events_with_bookmaker_timestamp}.",
                f"Books seen: {', '.join(run.books_seen) if run.books_seen else 'none'}. Rows persisted this run: {stored.count('persisted')}. Duplicate rows left untouched: {stored.count('duplicate')}. Kalshi public requests: {kalshi_requests}.",
            ]
        )
    lines.extend(
        [
            "",
            "## Evaluation",
            "",
            f"Completed games joined by official id: 0. Status: `{evaluation.status}`. {evaluation.findings[0] if evaluation.findings else ''}",
            "",
            "When finals exist, Elo, the sportsbook consensus, and a blend are scored on the later slice only. The blend weight is fit on the earlier slice. A lower score is not a profit, and a sample under 8 valid games does not change the champion.",
            "",
            "## Season path",
            "",
            "Run this collector once per tip cluster, inside the 15-minute window. One US moneyline request covers every game in that cluster. Store each response as a new JSONL record. After the game is final, join the result on the official game id and rerun the chronological comparison. Do not poll between clusters, do not call `/historical/`, and do not send orders.",
            "",
        ]
    )
    DOC_PATH.write_text("\n".join(lines))


if __name__ == "__main__":
    main()
