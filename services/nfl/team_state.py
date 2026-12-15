"""2026 NFL form from ESPN standings and ATS from TeamRankings. httpx only."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any

import httpx

from services.nba.team_state import flat_book

logger = logging.getLogger("radar.nfl_team_state")

STANDINGS_URL = "https://site.api.espn.com/apis/v2/sports/football/nfl/standings"
ATS_TRENDS_URL = "https://www.teamrankings.com/nfl/trends/ats_trends/"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FEED_TIMEOUT_SECONDS = 20
PAPER_TIGER = "PAPER_TIGER"
SURGING = "SURGING"
SLUMPING = "SLUMPING"
STEADY = "STEADY"
_STREAK = re.compile(r"^([WL])(\d+)$", re.IGNORECASE)
_ATS_RECORD = re.compile(r"^(\d+)-(\d+)-(\d+)$")
_MARGIN = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_SELECTED_YEAR = re.compile(r'value="yearly_(\d{4})"[^>]*\bselected\b', re.IGNORECASE)

TEAMRANKINGS_NAMES = {
    "Arizona": "ARI",
    "Atlanta": "ATL",
    "Baltimore": "BAL",
    "Buffalo": "BUF",
    "Carolina": "CAR",
    "Chicago": "CHI",
    "Cincinnati": "CIN",
    "Cleveland": "CLE",
    "Dallas": "DAL",
    "Denver": "DEN",
    "Detroit": "DET",
    "Green Bay": "GB",
    "Houston": "HOU",
    "Indianapolis": "IND",
    "Jacksonville": "JAX",
    "Kansas City": "KC",
    "LA Chargers": "LAC",
    "LA Rams": "LAR",
    "Las Vegas": "LV",
    "Miami": "MIA",
    "Minnesota": "MIN",
    "New England": "NE",
    "New Orleans": "NO",
    "NY Giants": "NYG",
    "NY Jets": "NYJ",
    "Philadelphia": "PHI",
    "Pittsburgh": "PIT",
    "San Francisco": "SF",
    "Seattle": "SEA",
    "Tampa Bay": "TB",
    "Tennessee": "TEN",
    "Washington": "WSH",
}


class NflStateFeedError(Exception):
    """Standings or the ATS table did not answer for this season. The sync can be retried."""


def nfl_season_year(moment: datetime, standings: dict[str, Any] | None = None) -> int:
    """NFL season year. 2026 is the season that runs into February 2027."""

    season = (standings or {}).get("season")
    if isinstance(season, dict) and isinstance(season.get("year"), int):
        return int(season["year"])
    if moment.month >= 8:
        return moment.year
    return moment.year - 1


def selected_ats_year(html: str) -> int | None:
    match = _SELECTED_YEAR.search(html)
    return int(match.group(1)) if match else None


def state_tag(
    *,
    win_pct: float | None,
    point_diff: float | None,
    ats_roi_pct: float | None,
    streak: str | None,
) -> str:
    """Paper tiger, then surging, then slumping, otherwise steady."""

    flat_or_bad_ats = (point_diff is not None and point_diff <= 1.0) or (
        ats_roi_pct is not None and ats_roi_pct <= -15.0
    )
    if win_pct is not None and win_pct >= 0.60 and flat_or_bad_ats:
        return PAPER_TIGER
    if _streak_at_least(streak, "W", 3) or (ats_roi_pct is not None and ats_roi_pct >= 20.0):
        return SURGING
    if _streak_at_least(streak, "L", 3) or (ats_roi_pct is not None and ats_roi_pct <= -25.0):
        return SLUMPING
    return STEADY


def fetch_team_states(now: datetime | None = None) -> list[dict[str, Any]]:
    """Current-season standings, then one TeamRankings ATS table for that same year."""

    moment = now or datetime.now(timezone.utc)
    try:
        with httpx.Client(timeout=httpx.Timeout(FEED_TIMEOUT_SECONDS), headers={"User-Agent": USER_AGENT}) as client:
            payload = _get_json(client, STANDINGS_URL)
            clubs = _clubs(payload)
            if len(clubs) != 32:
                raise NflStateFeedError(f"standings listed {len(clubs)} teams")
            listed = nfl_season_year(moment, payload)
            current = nfl_season_year(moment, None)
            if listed != current:
                raise NflStateFeedError(f"standings season {listed} is not the current season {current}")
            html = _get_text(client, ATS_TRENDS_URL)
    except NflStateFeedError:
        raise
    except Exception as exc:
        raise NflStateFeedError("nfl team state feed failed") from exc
    chosen = selected_ats_year(html)
    if chosen != current:
        raise NflStateFeedError(f"teamrankings NFL ATS table is {chosen or 'unselected'}, expected {current}")
    records = parse_ats_trends(html)
    if not records:
        raise NflStateFeedError("teamrankings NFL ATS table was empty")
    rows = []
    for club in clubs:
        ats = records.get(club["team_abbr"])
        if ats is None:
            logger.warning("nfl ATS missing for %s", club["team_abbr"])
        rows.append(_row(club, ats, moment))
    return rows


def parse_ats_trends(html: str) -> dict[str, dict[str, Any]]:
    parser = _AtsTableParser()
    parser.feed(html)
    found: dict[str, dict[str, Any]] = {}
    for cells in parser.rows:
        if len(cells) < 5:
            continue
        name = cells[0].strip()
        tricode = TEAMRANKINGS_NAMES.get(name)
        record = _ATS_RECORD.match(cells[1].replace(" ", ""))
        if tricode is None or record is None:
            if name and name.lower() != "team":
                logger.warning("skipped NFL ATS row %s", name)
            continue
        found[tricode] = {
            "ats_wins": int(record.group(1)),
            "ats_losses": int(record.group(2)),
            "ats_pushes": int(record.group(3)),
            "ats_margin": _margin(cells[4]),
        }
    return found


def leaderboard_row(row: dict[str, Any]) -> dict[str, Any]:
    """One club for GET /nfl/team-state. Fade figures use the same -110 book as the NBA."""

    wins = _optional_int(row.get("ats_wins"))
    losses = _optional_int(row.get("ats_losses"))
    book = flat_book(wins, losses) if wins is not None and losses is not None else flat_book(0, 0)
    return {
        "team_abbr": str(row.get("team_abbr") or "").upper(),
        "team_name": str(row.get("team_name") or ""),
        "wins": _optional_int(row.get("wins")),
        "losses": _optional_int(row.get("losses")),
        "ties": _optional_int(row.get("ties")) or 0,
        "win_pct": _num(row.get("win_pct")),
        "point_diff": _num(row.get("point_diff")),
        "streak": str(row.get("streak") or ""),
        "l10_wins": None,
        "l10_losses": None,
        "ats_wins": wins,
        "ats_losses": losses,
        "ats_pushes": _optional_int(row.get("ats_pushes")),
        "ats_win_pct": book["ats_win_pct"],
        "ats_margin": _num(row.get("ats_margin")),
        "ats_roi_pct": book["ats_roi_pct"],
        "back_net_units": book["back_net_units"],
        "fade_net_units": book["fade_net_units"],
        "fade_roi_pct": book["fade_roi_pct"],
        "state_tag": str(row.get("state_tag") or STEADY),
        "updated_at": None if row.get("updated_at") is None else str(row["updated_at"]),
    }


class _AtsTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._in_table = False
        self._depth = 0
        self._in_row = False
        self._in_cell = False
        self._cell: list[str] = []
        self._row: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "table" and not self._in_table and "tr-table" in (attributes.get("class") or ""):
            self._in_table = True
            self._depth = 1
            return
        if not self._in_table:
            return
        if tag == "table":
            self._depth += 1
        elif tag == "tr":
            self._in_row = True
            self._row = []
        elif tag in {"td", "th"} and self._in_row:
            self._in_cell = True
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_table:
            return
        if tag in {"td", "th"} and self._in_cell:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._in_cell = False
        elif tag == "tr" and self._in_row:
            if self._row:
                self.rows.append(self._row)
            self._in_row = False
        elif tag == "table":
            self._depth -= 1
            if self._depth <= 0:
                self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell.append(data)


def _clubs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    clubs = []
    for entry in _entries(payload):
        club = _club(entry)
        if club is not None:
            clubs.append(club)
    return clubs


def _entries(payload: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        standings = node.get("standings")
        if isinstance(standings, dict):
            for entry in standings.get("entries") or []:
                if isinstance(entry, dict):
                    found.append(entry)
        for child in node.get("children") or []:
            walk(child)

    walk(payload)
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
    wins = _int_stat(stats.get("wins"))
    losses = _int_stat(stats.get("losses"))
    ties = _int_stat(stats.get("ties")) or 0
    played = (wins or 0) + (losses or 0) + ties
    total = _float_stat(stats.get("pointDifferential"))
    if total is None:
        total = _float_stat(stats.get("differential"))
    point_diff = None if total is None or played <= 0 else total / played
    return {
        "team_abbr": abbr,
        "espn_team_id": team_id,
        "team_name": name,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "win_pct": _float_stat(stats.get("winPercent")),
        "point_diff": point_diff,
        "streak": _display(stats.get("streak")),
    }


def _row(club: dict[str, Any], ats: dict[str, Any] | None, moment: datetime) -> dict[str, Any]:
    ats_wins = ats_losses = ats_pushes = ats_margin = None
    ats_win_pct = ats_roi_pct = None
    if ats is not None:
        ats_wins = int(ats["ats_wins"])
        ats_losses = int(ats["ats_losses"])
        ats_pushes = int(ats["ats_pushes"])
        ats_margin = ats.get("ats_margin")
        book = flat_book(ats_wins, ats_losses)
        ats_win_pct = book["ats_win_pct"]
        ats_roi_pct = book["ats_roi_pct"]
    tag = state_tag(
        win_pct=club["win_pct"],
        point_diff=club["point_diff"],
        ats_roi_pct=ats_roi_pct,
        streak=club["streak"],
    )
    return {
        **club,
        "ats_wins": ats_wins,
        "ats_losses": ats_losses,
        "ats_pushes": ats_pushes,
        "ats_win_pct": ats_win_pct,
        "ats_roi_pct": ats_roi_pct,
        "ats_margin": ats_margin,
        "state_tag": tag,
        "updated_at": moment.isoformat(),
    }


def _margin(text: str) -> float | None:
    cleaned = text.replace(",", "").replace("−", "-").strip()
    if not _MARGIN.match(cleaned):
        return None
    return float(cleaned)


def _streak_at_least(streak: str | None, side: str, length: int) -> bool:
    if not streak:
        return False
    match = _STREAK.match(streak.strip())
    return bool(match and match.group(1).upper() == side and int(match.group(2)) >= length)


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


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _get_json(client: httpx.Client, url: str) -> dict[str, Any]:
    response = client.get(url)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise NflStateFeedError("espn payload was not an object")
    return payload


def _get_text(client: httpx.Client, url: str) -> str:
    response = client.get(url)
    response.raise_for_status()
    return response.text
