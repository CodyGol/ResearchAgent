"""Season form from ESPN standings and 2026–27 ATS from TeamRankings. httpx only."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any

import httpx

logger = logging.getLogger("radar.team_state")

STANDINGS_URL = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
ATS_TRENDS_URL = "https://www.teamrankings.com/nba/trends/ats_trends/"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FEED_TIMEOUT_SECONDS = 20
PAPER_TIGER = "PAPER_TIGER"
SURGING = "SURGING"
SLUMPING = "SLUMPING"
STEADY = "STEADY"
CAUTION_TAGS = frozenset({PAPER_TIGER, SLUMPING})
_STREAK = re.compile(r"^([WL])(\d+)$", re.IGNORECASE)
_L10 = re.compile(r"^(\d+)-(\d+)$")
_ATS_RECORD = re.compile(r"^(\d+)-(\d+)-(\d+)$")
_MARGIN = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_SELECTED_RANGE = re.compile(r'value="(yearly_\d{4}_\d{4})"[^>]*\bselected\b', re.IGNORECASE)

# ESPN scoreboard abbreviations that differ from the tricodes on the leaderboard.
ESPN_TO_TRICODE = {
    "GS": "GSW",
    "NY": "NYK",
    "NO": "NOP",
    "UTAH": "UTA",
    "WSH": "WAS",
    "SA": "SAS",
    "PHO": "PHX",
    "BRK": "BKN",
    "CHO": "CHA",
    "NOR": "NOP",
}

# Names in the TeamRankings ATS table, not the full club names in the nav.
TEAMRANKINGS_NAMES = {
    "Atlanta": "ATL",
    "Boston": "BOS",
    "Brooklyn": "BKN",
    "Charlotte": "CHA",
    "Chicago": "CHI",
    "Cleveland": "CLE",
    "Dallas": "DAL",
    "Denver": "DEN",
    "Detroit": "DET",
    "Golden State": "GSW",
    "Houston": "HOU",
    "Indiana": "IND",
    "LA Clippers": "LAC",
    "LA Lakers": "LAL",
    "Los Angeles Clippers": "LAC",
    "Los Angeles Lakers": "LAL",
    "Memphis": "MEM",
    "Miami": "MIA",
    "Milwaukee": "MIL",
    "Minnesota": "MIN",
    "New Orleans": "NOP",
    "New York": "NYK",
    "Okla City": "OKC",
    "Oklahoma City": "OKC",
    "Orlando": "ORL",
    "Philadelphia": "PHI",
    "Phoenix": "PHX",
    "Portland": "POR",
    "Sacramento": "SAC",
    "San Antonio": "SAS",
    "Toronto": "TOR",
    "Utah": "UTA",
    "Washington": "WAS",
}


class TeamStateFeedError(Exception):
    """Standings or the ATS table did not answer for this season. The sync can be retried."""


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


def season_range_token(end_year: int) -> str:
    """TeamRankings option value for one season. 2027 -> yearly_2026_2027."""

    return f"yearly_{end_year - 1}_{end_year}"


def selected_ats_range(html: str) -> str | None:
    match = _SELECTED_RANGE.search(html)
    return match.group(1) if match else None


def canonical_tricode(abbr: str) -> str:
    key = abbr.strip().upper()
    return ESPN_TO_TRICODE.get(key, key)


def lookup_state(states: dict[str, dict[str, Any]], tricode: Any) -> dict[str, Any] | None:
    """Find a club row whether the caller has an ESPN abbreviation or the leaderboard tricode."""

    if not tricode:
        return None
    key = str(tricode).strip().upper()
    return states.get(key) or states.get(canonical_tricode(key))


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


def flat_book(wins: int, losses: int) -> dict[str, float | None]:
    """Flat -110 back and fade results. Pushes are not graded."""

    graded = wins + losses
    if graded <= 0:
        return {
            "ats_win_pct": None,
            "ats_roi_pct": None,
            "back_net_units": None,
            "fade_net_units": None,
            "fade_roi_pct": None,
        }
    back_net = (wins * (100.0 / 110.0)) - losses
    fade_net = (losses * (100.0 / 110.0)) - wins
    return {
        "ats_win_pct": round((wins / graded) * 100.0, 1),
        "ats_roi_pct": round((back_net / graded) * 100.0, 1),
        "back_net_units": round(back_net, 2),
        "fade_net_units": round(fade_net, 2),
        "fade_roi_pct": round((fade_net / graded) * 100.0, 1),
    }


def ats_rates(wins: int, losses: int) -> tuple[float | None, float | None]:
    """ATS cover percent and flat -110 back ROI, pushes excluded. Both rounded to 0.1."""

    book = flat_book(wins, losses)
    return book["ats_win_pct"], book["ats_roi_pct"]


def blocks_buy_low(tag: str | None) -> bool:
    """A paper tiger or a slump is not a blind buy-low."""

    return (tag or "").upper() in CAUTION_TAGS


def fetch_team_states(now: datetime | None = None) -> list[dict[str, Any]]:
    """Current-season standings, then one TeamRankings ATS table for the same season."""

    moment = now or datetime.now(timezone.utc)
    try:
        with httpx.Client(timeout=httpx.Timeout(FEED_TIMEOUT_SECONDS), headers={"User-Agent": USER_AGENT}) as client:
            payload = _get_json(client, STANDINGS_URL)
            clubs = _clubs(payload)
            if not clubs:
                raise TeamStateFeedError("standings payload has no teams")
            listed = season_end_year(moment, payload)
            current = season_end_year(moment, None)
            if listed != current:
                raise TeamStateFeedError(f"standings season {listed} is not the current season {current}")
            html = _get_text(client, ATS_TRENDS_URL)
    except TeamStateFeedError:
        raise
    except Exception as exc:
        raise TeamStateFeedError("team state feed failed") from exc
    expected = season_range_token(season_end_year(moment, None))
    chosen = selected_ats_range(html)
    if chosen != expected:
        raise TeamStateFeedError(f"teamrankings ATS table is {chosen or 'unselected'}, expected {expected}")
    records = parse_ats_trends(html)
    if not records:
        raise TeamStateFeedError("teamrankings ATS table was empty")
    rows = []
    for club in clubs:
        abbr = canonical_tricode(str(club["team_abbr"]))
        club = {**club, "team_abbr": abbr}
        ats = records.get(abbr)
        if ats is None:
            logger.warning("team state ATS missing for %s", abbr)
        rows.append(_row(club, ats, moment))
    return rows


def parse_ats_trends(html: str) -> dict[str, dict[str, Any]]:
    """The main ATS table: team name, W-L-P record, and ATS +/-."""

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
                logger.warning("skipped ATS row %s", name)
            continue
        found[tricode] = {
            "ats_wins": int(record.group(1)),
            "ats_losses": int(record.group(2)),
            "ats_pushes": int(record.group(3)),
            "ats_margin": _margin(cells[4]),
        }
    return found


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
        "ats_roi_pct": _num(row.get("ats_roi_pct")),
        "point_diff": _num(row.get("point_diff")),
    }


def leaderboard_row(row: dict[str, Any]) -> dict[str, Any]:
    """One club for GET /nba/team-state. Fade figures are computed from the stored record."""

    wins = _optional_int(row.get("ats_wins"))
    losses = _optional_int(row.get("ats_losses"))
    book = flat_book(wins, losses) if wins is not None and losses is not None else flat_book(0, 0)
    return {
        "team_abbr": canonical_tricode(str(row.get("team_abbr") or "")),
        "team_name": str(row.get("team_name") or ""),
        "wins": _optional_int(row.get("wins")),
        "losses": _optional_int(row.get("losses")),
        "win_pct": _num(row.get("win_pct")),
        "point_diff": _num(row.get("point_diff")),
        "streak": str(row.get("streak") or ""),
        "l10_wins": _optional_int(row.get("l10_wins")),
        "l10_losses": _optional_int(row.get("l10_losses")),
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
    """Cells of the first `tr-table` on the trends page."""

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


def _row(club: dict[str, Any], ats: dict[str, Any] | None, moment: datetime) -> dict[str, Any]:
    ats_wins = ats_losses = ats_pushes = ats_margin = None
    ats_win_pct = ats_roi_pct = None
    if ats is not None:
        ats_wins = int(ats["ats_wins"])
        ats_losses = int(ats["ats_losses"])
        ats_pushes = int(ats["ats_pushes"])
        ats_margin = ats.get("ats_margin")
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
        raise TeamStateFeedError("espn payload was not an object")
    return payload


def _get_text(client: httpx.Client, url: str) -> str:
    response = client.get(url)
    response.raise_for_status()
    return response.text
