"""2026–27 game-by-game ATS from TeamRankings, with ESPN final scores when the schedule has them."""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from html.parser import HTMLParser
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from services.nba.team_state import TEAMRANKINGS_NAMES, canonical_tricode

logger = logging.getLogger("radar.ats_log")

router = APIRouter(tags=["ats"])

ATS_RESULTS = "https://www.teamrankings.com/nba/team/{slug}/ats-results"
SCHEDULE_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/schedule"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FEED_TIMEOUT_SECONDS = 20
SEASON_OPEN = datetime(2026, 10, 1, tzinfo=timezone.utc)
EASTERN = ZoneInfo("America/New_York")
WIN_UNIT = 100.0 / 110.0
CACHE_SECONDS = 30 * 60
_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}

SLUGS = {
    "ATL": "atlanta-hawks",
    "BOS": "boston-celtics",
    "BKN": "brooklyn-nets",
    "CHA": "charlotte-hornets",
    "CHI": "chicago-bulls",
    "CLE": "cleveland-cavaliers",
    "DAL": "dallas-mavericks",
    "DEN": "denver-nuggets",
    "DET": "detroit-pistons",
    "GSW": "golden-state-warriors",
    "HOU": "houston-rockets",
    "IND": "indiana-pacers",
    "LAC": "los-angeles-clippers",
    "LAL": "los-angeles-lakers",
    "MEM": "memphis-grizzlies",
    "MIA": "miami-heat",
    "MIL": "milwaukee-bucks",
    "MIN": "minnesota-timberwolves",
    "NOP": "new-orleans-pelicans",
    "NYK": "new-york-knicks",
    "OKC": "oklahoma-city-thunder",
    "ORL": "orlando-magic",
    "PHI": "philadelphia-76ers",
    "PHX": "phoenix-suns",
    "POR": "portland-trail-blazers",
    "SAC": "sacramento-kings",
    "SAS": "san-antonio-spurs",
    "TOR": "toronto-raptors",
    "UTA": "utah-jazz",
    "WAS": "washington-wizards",
}


class AtsLogError(Exception):
    """The ATS game log did not answer for this season."""


class GameOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str
    opponent: str
    home: bool | None
    spread: float | None
    team_score: int | None
    opp_score: int | None
    result: str
    ats_margin: float | None
    units: float
    cumulative: float


class NextGameOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opponent: str
    spread: float | None
    kalshi: float | None
    home: bool | None


class SplitOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wins: int
    losses: int
    pushes: int


class HistoryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_abbr: str
    team_name: str
    ats_roi_pct: float | None
    cumulative_units: float | None
    state_tag: str
    next_game: NextGameOut | None
    season_ats: SplitOut
    l10: SplitOut
    home_ats: SplitOut
    away_ats: SplitOut
    fav_ats: SplitOut
    dog_ats: SplitOut
    avg_margin: float | None
    games: list[GameOut]


class ScreenerRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_abbr: str
    team_name: str
    series: list[float]
    ats_wins: int | None
    ats_losses: int | None
    ats_pushes: int | None
    ats_roi_pct: float | None
    l10_wins: int | None
    l10_losses: int | None
    state_tag: str
    tonight_opponent: str | None
    tonight_spread: float | None
    tonight_kalshi: float | None
    tonight_home: bool | None


class ScreenerOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updated_at: str | None
    teams: list[ScreenerRow]


def parse_ats_results(html: str) -> list[dict[str, Any]]:
    """One season of ATS rows, oldest first. Dates before the 2026–27 opener are dropped."""

    parser = _TableParser()
    parser.feed(html)
    games: list[dict[str, Any]] = []
    for cells in parser.rows:
        if len(cells) < 7 or cells[0][1].lower() == "date":
            continue
        played = _played_at(cells[0][0])
        if played is None or played < SEASON_OPEN:
            continue
        opponent = canonical_tricode(TEAMRANKINGS_NAMES.get(cells[2][1], ""))
        spread = _num(cells[4][1])
        margin = _num(cells[6][1])
        if not opponent or spread is None or margin is None:
            continue
        result, units = _grade(margin)
        place = cells[1][1].strip().lower()
        games.append(
            {
                "played_at": played,
                "date": played.astimezone(EASTERN).date().isoformat(),
                "opponent": opponent,
                "home": True if place == "home" else False if place == "away" else None,
                "spread": spread,
                "ats_margin": margin,
                "result": result,
                "units": units,
                "team_score": None,
                "opp_score": None,
            }
        )
    games.sort(key=lambda game: game["played_at"])
    _accumulate(games)
    return games


def attach_scores(games: list[dict[str, Any]], schedule: dict[str, Any], team: str) -> None:
    """Fill final scores from the ESPN schedule. A missing game leaves the score blank."""

    club = canonical_tricode(team)
    finals: list[tuple[datetime, str, int, int]] = []
    for event in schedule.get("events") or []:
        if not isinstance(event, dict):
            continue
        competitions = event.get("competitions") or []
        comp = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
        status = ((comp.get("status") or {}).get("type") or {}).get("completed")
        if status is not True:
            continue
        played = _iso(str(event.get("date") or comp.get("date") or ""))
        ours = opp = ours_score = opp_score = None
        for side in comp.get("competitors") or []:
            if not isinstance(side, dict):
                continue
            abbr = canonical_tricode(((side.get("team") or {}).get("abbreviation")))
            score = _score(side.get("score"))
            if abbr == club:
                ours, ours_score = abbr, score
            else:
                opp, opp_score = abbr, score
        if played is None or not opp or ours_score is None or opp_score is None:
            continue
        finals.append((played, opp, ours_score, opp_score))
    for game in games:
        best: tuple[float, tuple[datetime, str, int, int]] | None = None
        for item in finals:
            if item[1] != game["opponent"]:
                continue
            gap = abs((item[0] - game["played_at"]).total_seconds())
            if gap > 36 * 3600:
                continue
            if best is None or gap < best[0]:
                best = (gap, item)
        if best is not None:
            game["team_score"] = best[1][2]
            game["opp_score"] = best[1][3]


def team_history(abbr: str) -> HistoryOut:
    club = canonical_tricode(abbr)
    if club not in SLUGS:
        raise HTTPException(status_code=404, detail="unknown team")
    state = _state_row(club)
    try:
        games = _games(club, (state or {}).get("espn_team_id"), with_scores=True)
    except AtsLogError as exc:
        logger.warning("ats log failed for %s: %s", club, exc)
        raise HTTPException(status_code=502, detail="ats game log unavailable") from exc
    slate, prices = _tonight()
    return _history(club, state, games, slate.get(club), prices)


def screener() -> ScreenerOut:
    rows = _state_rows()
    slate, prices = _tonight()
    clubs = [canonical_tricode(str(row.get("team_abbr") or "")) for row in rows]
    logs = _logs_for(rows)
    teams: list[ScreenerRow] = []
    for row, club in zip(rows, clubs, strict=True):
        games = logs.get(club) or []
        tonight = slate.get(club)
        price = None
        opponent = spread = home = None
        if tonight is not None:
            opponent = tonight["opponent"]
            spread = tonight["spread"]
            home = tonight["home"]
            price = prices.get((club, opponent))
        teams.append(
            ScreenerRow(
                team_abbr=club,
                team_name=str(row.get("team_name") or club),
                series=[float(game["cumulative"]) for game in games],
                ats_wins=_int(row.get("ats_wins")),
                ats_losses=_int(row.get("ats_losses")),
                ats_pushes=_int(row.get("ats_pushes")),
                ats_roi_pct=_num(row.get("ats_roi_pct")),
                l10_wins=_int(row.get("l10_wins")),
                l10_losses=_int(row.get("l10_losses")),
                state_tag=str(row.get("state_tag") or "STEADY"),
                tonight_opponent=opponent,
                tonight_spread=spread,
                tonight_kalshi=price,
                tonight_home=home,
            )
        )
    stamps = [str(row.get("updated_at")) for row in rows if row.get("updated_at")]
    return ScreenerOut(updated_at=max(stamps) if stamps else None, teams=teams)


@router.get("/nba/screener")
def read_screener() -> ScreenerOut:
    try:
        return screener()
    except _StoreError as exc:
        logger.exception("screener read failed: %s", exc)
        raise HTTPException(status_code=503, detail="team state unavailable") from exc


@router.get("/nba/team/{abbr}/history")
def read_team_history(abbr: str) -> HistoryOut:
    return team_history(abbr)


def _history(
    club: str,
    state: dict[str, Any] | None,
    games: list[dict[str, Any]],
    tonight: dict[str, Any] | None,
    prices: dict[tuple[str, str], float],
) -> HistoryOut:
    graded = [game for game in games if game["result"] != "PUSH"]
    net = sum(game["units"] for game in games)
    roi = None if not graded else round((net / len(graded)) * 100.0, 1)
    margins = [float(game["ats_margin"]) for game in games if game["ats_margin"] is not None]
    stored_roi = _num((state or {}).get("ats_roi_pct"))
    next_game = None
    if tonight is not None:
        next_game = NextGameOut(
            opponent=tonight["opponent"],
            spread=tonight["spread"],
            kalshi=prices.get((club, tonight["opponent"])),
            home=tonight["home"],
        )
    return HistoryOut(
        team_abbr=club,
        team_name=str((state or {}).get("team_name") or club),
        ats_roi_pct=stored_roi if stored_roi is not None else roi,
        cumulative_units=round(net, 2) if games else None,
        state_tag=str((state or {}).get("state_tag") or "STEADY"),
        next_game=next_game,
        season_ats=_split(games),
        l10=_split(games[-10:]),
        home_ats=_split([game for game in games if game["home"] is True]),
        away_ats=_split([game for game in games if game["home"] is False]),
        fav_ats=_split([game for game in games if game["spread"] is not None and game["spread"] < 0]),
        dog_ats=_split([game for game in games if game["spread"] is not None and game["spread"] > 0]),
        avg_margin=None if not margins else round(sum(margins) / len(margins), 1),
        games=[GameOut(**{key: game[key] for key in GameOut.model_fields}) for game in games],
    )


def _logs_for(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}

    def load(row: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        club = canonical_tricode(str(row.get("team_abbr") or ""))
        try:
            return club, _games(club, row.get("espn_team_id"), with_scores=False)
        except AtsLogError as exc:
            logger.warning("ats sparkline skipped for %s: %s", club, exc)
            return club, []

    with ThreadPoolExecutor(max_workers=8) as pool:
        for club, games in pool.map(load, rows):
            found[club] = games
    return found


def _games(club: str, espn_id: Any, *, with_scores: bool) -> list[dict[str, Any]]:
    key = f"{club}:{int(with_scores)}"
    cached = _CACHE.get(key)
    if cached is not None and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    slug = SLUGS.get(club)
    if slug is None:
        raise AtsLogError(f"no ats log slug for {club}")
    try:
        with httpx.Client(timeout=httpx.Timeout(FEED_TIMEOUT_SECONDS), headers={"User-Agent": USER_AGENT}) as client:
            response = client.get(ATS_RESULTS.format(slug=slug))
            response.raise_for_status()
            games = parse_ats_results(response.text)
            if not games:
                raise AtsLogError(f"{club} ats log had no 2026-27 games")
            if with_scores and espn_id:
                schedule = client.get(SCHEDULE_URL.format(team_id=espn_id), params={"season": _season_year()})
                schedule.raise_for_status()
                payload = schedule.json()
                if isinstance(payload, dict):
                    attach_scores(games, payload, club)
    except AtsLogError:
        raise
    except Exception as exc:
        raise AtsLogError(f"{club} ats log failed") from exc
    _CACHE[key] = (time.time(), games)
    return games


def _tonight() -> tuple[dict[str, dict[str, Any]], dict[tuple[str, str], float]]:
    try:
        games = _rows(_table("radar_games").select("away_team,home_team,pregame_spread,pregame_favorite,game_status"))
        quotes = _rows(
            _table("nba_collection_observations")
            .select("yes_team_id,yes_bid,home_id,away_id,observed_at")
            .eq("kind", "kalshi")
            .order("observed_at", desc=True)
            .limit(400)
        )
    except _StoreError:
        logger.exception("tonight slate enrich failed")
        return {}, {}
    slate: dict[str, dict[str, Any]] = {}
    for game in games:
        if int(game.get("game_status") or 0) == 3:
            continue
        away = canonical_tricode(str(game.get("away_team") or ""))
        home = canonical_tricode(str(game.get("home_team") or ""))
        favorite = canonical_tricode(str(game.get("pregame_favorite") or ""))
        spread = _num(game.get("pregame_spread"))
        if away:
            slate[away] = {"opponent": home, "spread": _side_spread(away, favorite, spread), "home": False}
        if home:
            slate[home] = {"opponent": away, "spread": _side_spread(home, favorite, spread), "home": True}
    prices: dict[tuple[str, str], float] = {}
    for quote in quotes:
        yes = canonical_tricode(str(quote.get("yes_team_id") or ""))
        pair = {canonical_tricode(str(quote.get("home_id") or "")), canonical_tricode(str(quote.get("away_id") or ""))}
        pair.discard("")
        price = _num(quote.get("yes_bid"))
        if not yes or len(pair) != 2 or price is None or yes not in pair:
            continue
        opponent = next(team for team in pair if team != yes)
        prices.setdefault((yes, opponent), price)
    return slate, prices


def _state_rows() -> list[dict[str, Any]]:
    return _rows(_table("nba_team_state").select("*"))


def _state_row(club: str) -> dict[str, Any] | None:
    rows = _rows(_table("nba_team_state").select("*").eq("team_abbr", club).limit(1))
    return rows[0] if rows else None


class _StoreError(Exception):
    pass


def _table(name: str) -> Any:
    try:
        from db.client import get_client

        return get_client().table(name)
    except Exception as exc:
        raise _StoreError("supabase client is not configured") from exc


def _rows(query: Any) -> list[dict[str, Any]]:
    try:
        data = query.execute().data
    except Exception as exc:
        raise _StoreError(str(exc)) from exc
    if not isinstance(data, list):
        raise _StoreError("unexpected supabase payload")
    return [row for row in data if isinstance(row, dict)]


def _split(games: list[dict[str, Any]]) -> SplitOut:
    return SplitOut(
        wins=sum(game["result"] == "COVERED" for game in games),
        losses=sum(game["result"] == "MISSED" for game in games),
        pushes=sum(game["result"] == "PUSH" for game in games),
    )


def _accumulate(games: list[dict[str, Any]]) -> None:
    running = 0.0
    for game in games:
        running += float(game["units"])
        game["cumulative"] = round(running, 2)


def _grade(margin: float) -> tuple[str, float]:
    if margin > 0.05:
        return "COVERED", round(WIN_UNIT, 4)
    if margin < -0.05:
        return "MISSED", -1.0
    return "PUSH", 0.0


def _side_spread(team: str, favorite: str, spread: float | None) -> float | None:
    if spread is None or not team:
        return None
    if not favorite:
        return spread
    return spread if team == favorite else -spread


def _season_year() -> int:
    moment = datetime.now(timezone.utc)
    return moment.year + 1 if moment.month >= 10 else moment.year


def _played_at(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromtimestamp(float(raw), timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def _iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace("−", "-").replace("+", ""))
    except (TypeError, ValueError):
        return None


def _score(value: Any) -> int | None:
    if isinstance(value, dict):
        return _int(value.get("value") if value.get("value") is not None else value.get("displayValue"))
    return _int(value)


def _int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str | None, str]]] = []
        self._in_table = False
        self._depth = 0
        self._in_row = False
        self._in_cell = False
        self._sort: str | None = None
        self._cell: list[str] = []
        self._row: list[tuple[str | None, str]] = []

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
            self._sort = attributes.get("data-sort")
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_table:
            return
        if tag in {"td", "th"} and self._in_cell:
            self._row.append((self._sort, re.sub(r"\s+", " ", "".join(self._cell)).strip()))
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
