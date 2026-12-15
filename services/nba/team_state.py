"""Season form and ATS for the 30 NBA clubs. ESPN via httpx. No nba_api."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import httpx

logger = logging.getLogger("radar.team_state")

STANDINGS_URL = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
ODDS_RECORDS_URL = (
    "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
    "/seasons/{season_year}/types/2/teams/{espn_team_id}/odds-records"
)
FEED_TIMEOUT_SECONDS = 8
ATS_WORKERS = 6
PAPER_TIGER = "PAPER_TIGER"
SURGING = "SURGING"
SLUMPING = "SLUMPING"
STEADY = "STEADY"
CAUTION_TAGS = frozenset({PAPER_TIGER, SLUMPING})
_STREAK = re.compile(r"^([WL])(\d+)$", re.IGNORECASE)
_L10 = re.compile(r"^(\d+)-(\d+)$")


class TeamStateFeedError(Exception):
    """The standings document did not answer. The sync can be retried."""


def season_end_year(moment: datetime, standings: dict[str, Any] | None = None) -> int:
    """NBA season end year. 2026–27 is 2027. The standings document wins when it says."""

    season = (standings or {}).get("season")
    if isinstance(season, dict) and isinstance(season.get("year"), int):
        return int(season["year"])
    if isinstance(season, int):
        return season
    if moment.month >= 10:
        return moment.year + 1
    return moment.year


def state_tag(
    *,
    win_pct: float | None,
    point_diff: float | None,
    ats_roi_pct: float | None,
    l10_wins: int | None,
    streak: str | None,
) -> str:
    """Paper tiger, then surging, then slumping, otherwise steady."""

    flat_or_bad_ats = (point_diff is not None and point_diff <= 1.0) or (
        ats_roi_pct is not None and ats_roi_pct <= -10.0
    )
    if win_pct is not None and win_pct >= 0.58 and flat_or_bad_ats:
        return PAPER_TIGER
    if (l10_wins is not None and l10_wins >= 7) or _streak_at_least(streak, "W", 4):
        return SURGING
    if (l10_wins is not None and l10_wins <= 3) or _streak_at_least(streak, "L", 3):
        return SLUMPING
    return STEADY


def ats_rates(wins: int, losses: int) -> tuple[float | None, float | None]:
    """ATS win percent and flat -110 ROI, pushes excluded. Both rounded to 0.1."""

    graded = wins + losses
    if graded <= 0:
        return None, None
    net_units = (wins * (100.0 / 110.0)) - losses
    roi = round((net_units / graded) * 100.0, 1)
    win_pct = round((wins / graded) * 100.0, 1)
    return win_pct, roi


def blocks_buy_low(tag: str | None) -> bool:
    """A paper tiger or a slump is not a blind buy-low."""

    return (tag or "").upper() in CAUTION_TAGS


def fetch_team_states(now: datetime | None = None) -> list[dict[str, Any]]:
    """Standings for every club, then ATS records. One ATS miss leaves that club's ATS null."""

    moment = now or datetime.now(timezone.utc)
    try:
        with httpx.Client(timeout=httpx.Timeout(FEED_TIMEOUT_SECONDS)) as client:
            payload = _get_json(client, STANDINGS_URL)
            clubs = _clubs(payload)
            if not clubs:
                raise TeamStateFeedError("standings payload has no teams")
            year = season_end_year(moment, payload)
            records = _ats_records(client, year, [club["espn_team_id"] for club in clubs])
    except TeamStateFeedError:
        raise
    except Exception as exc:
        raise TeamStateFeedError("standings request failed") from exc
    rows = []
    for club in clubs:
        rows.append(_row(club, records.get(club["espn_team_id"]), moment))
    return rows


def public_state(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """The slice GET /api/radar attaches to each side. None when the club has no row."""

    if not row:
        return None
    l10 = ""
    if row.get("l10_wins") is not None and row.get("l10_losses") is not None:
        l10 = f"{int(row['l10_wins'])}-{int(row['l10_losses'])}"
    ats_record = ""
    if row.get("ats_wins") is not None and row.get("ats_losses") is not None:
        ats_record = f"{int(row['ats_wins'])}-{int(row['ats_losses'])}"
        pushes = int(row["ats_pushes"]) if row.get("ats_pushes") is not None else 0
        if pushes:
            ats_record = f"{ats_record}-{pushes}"
    return {
        "state_tag": str(row.get("state_tag") or STEADY),
        "streak": str(row.get("streak") or ""),
        "l10": l10,
        "ats_record": ats_record,
        "ats_roi_pct": None if row.get("ats_roi_pct") is None else float(row["ats_roi_pct"]),
        "point_diff": None if row.get("point_diff") is None else float(row["point_diff"]),
    }


def _clubs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    clubs = []
    for entry in _entries(payload):
        club = _club(entry)
        if club is not None:
            clubs.append(club)
    return clubs


def _entries(payload: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    children = payload.get("children") or []
    if isinstance(children, list) and children:
        for child in children:
            if not isinstance(child, dict):
                continue
            standings = child.get("standings") if isinstance(child.get("standings"), dict) else {}
            for entry in standings.get("entries") or []:
                if isinstance(entry, dict):
                    found.append(entry)
        return found
    standings = payload.get("standings") if isinstance(payload.get("standings"), dict) else {}
    for entry in standings.get("entries") or []:
        if isinstance(entry, dict):
            found.append(entry)
    return found


def _club(entry: dict[str, Any]) -> dict[str, Any] | None:
    team = entry.get("team") if isinstance(entry.get("team"), dict) else {}
    abbr = str(team.get("abbreviation") or "").upper()
    team_id = str(team.get("id") or "")
    name = str(team.get("displayName") or team.get("name") or "")
    if not abbr or not team_id or not name:
        return None
    stats = {
        str(stat.get("name")): stat
        for stat in (entry.get("stats") or [])
        if isinstance(stat, dict) and stat.get("name")
    }
    l10 = _split_record(_display(stats.get("Last Ten Games")))
    return {
        "team_abbr": abbr,
        "espn_team_id": team_id,
        "team_name": name,
        "wins": _int_stat(stats.get("wins")),
        "losses": _int_stat(stats.get("losses")),
        "win_pct": _float_stat(stats.get("winPercent")),
        "point_diff": _float_stat(stats.get("differential")),
        "streak": _display(stats.get("streak")),
        "l10_wins": None if l10 is None else l10[0],
        "l10_losses": None if l10 is None else l10[1],
    }


def _ats_records(client: httpx.Client, year: int, team_ids: list[str]) -> dict[str, tuple[int, int, int] | None]:
    def load(team_id: str) -> tuple[str, tuple[int, int, int] | None]:
        url = ODDS_RECORDS_URL.format(season_year=year, espn_team_id=team_id)
        try:
            payload = _get_json(client, url)
        except Exception as exc:
            logger.warning("team state ATS failed espn_team_id=%s: %s", team_id, exc)
            return team_id, None
        return team_id, _spread_overall(payload)

    found: dict[str, tuple[int, int, int] | None] = {}
    with ThreadPoolExecutor(max_workers=ATS_WORKERS) as pool:
        for team_id, record in pool.map(load, team_ids):
            found[team_id] = record
    return found


def _spread_overall(payload: dict[str, Any]) -> tuple[int, int, int] | None:
    items = payload.get("items")
    if not isinstance(items, list):
        return None
    overall = next((item for item in items if isinstance(item, dict) and item.get("type") == "spreadOverall"), None)
    if not isinstance(overall, dict):
        return None
    stats = {
        str(stat.get("type")): stat.get("value")
        for stat in (overall.get("stats") or [])
        if isinstance(stat, dict) and stat.get("type")
    }
    try:
        return int(stats["win"]), int(stats["loss"]), int(stats.get("push") or 0)
    except (KeyError, TypeError, ValueError):
        return None


def _row(club: dict[str, Any], ats: tuple[int, int, int] | None, moment: datetime) -> dict[str, Any]:
    ats_wins = ats_losses = ats_pushes = None
    ats_win_pct = ats_roi_pct = None
    if ats is not None:
        ats_wins, ats_losses, ats_pushes = ats
        ats_win_pct, ats_roi_pct = ats_rates(ats_wins, ats_losses)
    tag = state_tag(
        win_pct=club["win_pct"],
        point_diff=club["point_diff"],
        ats_roi_pct=ats_roi_pct,
        l10_wins=club["l10_wins"],
        streak=club["streak"],
    )
    return {
        **club,
        "ats_wins": ats_wins,
        "ats_losses": ats_losses,
        "ats_pushes": ats_pushes,
        "ats_win_pct": ats_win_pct,
        "ats_roi_pct": ats_roi_pct,
        "state_tag": tag,
        "updated_at": moment.isoformat(),
    }


def _streak_at_least(streak: str | None, side: str, length: int) -> bool:
    if not streak:
        return False
    match = _STREAK.match(streak.strip())
    return bool(match and match.group(1).upper() == side and int(match.group(2)) >= length)


def _split_record(display: str | None) -> tuple[int, int] | None:
    if not display:
        return None
    match = _L10.match(display.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _display(stat: dict[str, Any] | None) -> str | None:
    if not isinstance(stat, dict):
        return None
    value = stat.get("displayValue")
    if value is None or value == "":
        return None
    return str(value)


def _int_stat(stat: dict[str, Any] | None) -> int | None:
    if not isinstance(stat, dict) or stat.get("value") is None:
        return None
    try:
        return int(stat["value"])
    except (TypeError, ValueError):
        return None


def _float_stat(stat: dict[str, Any] | None) -> float | None:
    if not isinstance(stat, dict) or stat.get("value") is None:
        return None
    try:
        return float(stat["value"])
    except (TypeError, ValueError):
        return None


def _get_json(client: httpx.Client, url: str) -> dict[str, Any]:
    response = client.get(url)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise TeamStateFeedError("espn payload was not an object")
    return payload
