"""Completed NBA games. Scores come from a source document. None are invented.

The league schedule document supplies official game ids when those rows include
scores. The basketball-reference regular-season page supplies a dated box-score
key, which is not the official 10-digit game id and is not joined to it here.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import team_by_official_name
from domain.sports import ensure_utc
from services.nba.schedule import parse_nba_schedule

_ET = ZoneInfo("America/New_York")
_TIP = re.compile(r"^(\d{1,2}):(\d{2})([ap])$")
_ROW = re.compile(
    r'data-stat="date_game" csk="(?P<key>\d{8}0[A-Z]{3})".*?'
    r'data-stat="game_start_time"[^>]*>\s*(?P<tip>[^<]*)</td>.*?'
    r'data-stat="visitor_team_name".*?<a[^>]*>(?P<away>[^<]+)</a>.*?'
    r'data-stat="visitor_pts"[^>]*>\s*(?P<away_pts>[^<]*)</td>.*?'
    r'data-stat="home_team_name".*?<a[^>]*>(?P<home>[^<]+)</a>.*?'
    r'data-stat="home_pts"[^>]*>\s*(?P<home_pts>[^<]*)</td>.*?'
    r'data-stat="arena_name"[^>]*>\s*(?P<arena>[^<]*)</td>',
    re.S,
)


class ResultRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    source_key: str | None = None
    detail: str = ""


class CompletedGame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_key: str
    identity_source: str
    canonical_key: str
    season_start_year: int = Field(..., ge=1990, le=2100)
    league_date: date
    start_time: datetime
    home_id: str
    away_id: str
    home_name: str
    away_name: str
    home_score: int = Field(..., ge=0)
    away_score: int = Field(..., ge=0)
    arena: str | None = None

    @property
    def home_won(self) -> bool:
        return self.home_score > self.away_score


class ResultParse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    games: list[CompletedGame] = Field(default_factory=list)
    rejections: list[ResultRejection] = Field(default_factory=list)


def finals_from_league_schedule(document: object) -> ResultParse:
    """Read final scores from the same document shape as the NBA schedule parser."""

    parsed = parse_nba_schedule(document)
    events = {event.provider_ids.get("nba"): event for event in parsed.events}
    rejections = [
        ResultRejection(reason=item.reason, source_key=item.game_id, detail=item.detail)
        for item in parsed.rejections
        if item.reason != "duplicate_game"
    ]
    if not isinstance(document, dict):
        return ResultParse(rejections=rejections)
    league = document.get("leagueSchedule")
    dates = league.get("gameDates") if isinstance(league, dict) else None
    games: list[CompletedGame] = []
    if not isinstance(dates, list):
        return ResultParse(rejections=rejections)
    for bucket in dates:
        if not isinstance(bucket, dict):
            continue
        for game in bucket.get("games") or []:
            if not isinstance(game, dict) or game.get("gameStatus") != 3:
                continue
            game_id = game.get("gameId") if isinstance(game.get("gameId"), str) else None
            event = events.get(game_id)
            home_score = _score((game.get("homeTeam") or {}).get("score") if isinstance(game.get("homeTeam"), dict) else None)
            away_score = _score((game.get("awayTeam") or {}).get("score") if isinstance(game.get("awayTeam"), dict) else None)
            if event is None or event.game_date is None:
                rejections.append(ResultRejection(reason="unjoined_final", source_key=game_id, detail="final game is not on the parsed schedule"))
                continue
            if home_score is None or away_score is None:
                rejections.append(ResultRejection(reason="missing_score", source_key=game_id))
                continue
            if home_score == away_score:
                rejections.append(ResultRejection(reason="invalid_result", source_key=game_id, detail="tied score"))
                continue
            games.append(
                CompletedGame(
                    source_key=game_id or event.id,
                    identity_source="nba_game_id",
                    canonical_key=event.canonical_key or f"nba:{game_id}",
                    season_start_year=_season_from_game_id(game_id) or event.game_date.year,
                    league_date=event.game_date,
                    start_time=event.start_time,
                    home_id=event.home.id,
                    away_id=event.away.id,
                    home_name=event.home.name,
                    away_name=event.away.name,
                    home_score=home_score,
                    away_score=away_score,
                    arena=event.site,
                )
            )
    games.sort(key=lambda item: (item.start_time, item.source_key))
    return ResultParse(games=games, rejections=rejections)


def parse_bref_schedule_html(html: str) -> ResultParse:
    """Parse a basketball-reference regular-season schedule page."""

    games: list[CompletedGame] = []
    rejections: list[ResultRejection] = []
    seen: set[str] = set()
    for match in _ROW.finditer(html):
        key = match.group("key")
        if key in seen:
            rejections.append(ResultRejection(reason="duplicate_game", source_key=key))
            continue
        seen.add(key)
        home = team_by_official_name(match.group("home"))
        away = team_by_official_name(match.group("away"))
        if home is None or away is None or home.team_id == away.team_id:
            rejections.append(ResultRejection(reason="unknown_team", source_key=key))
            continue
        home_score = _score(match.group("home_pts"))
        away_score = _score(match.group("away_pts"))
        if home_score is None or away_score is None:
            continue
        if home_score == away_score:
            rejections.append(ResultRejection(reason="invalid_result", source_key=key, detail="tied score"))
            continue
        league_date = _key_date(key)
        if league_date is None:
            rejections.append(ResultRejection(reason="invalid_start_time", source_key=key))
            continue
        try:
            start = _tip_utc(league_date, match.group("tip").strip())
        except ValueError:
            rejections.append(ResultRejection(reason="invalid_start_time", source_key=key))
            continue
        arena = match.group("arena").strip() or None
        games.append(
            CompletedGame(
                source_key=key,
                identity_source="bref_boxscore",
                canonical_key=f"bref:{key}",
                season_start_year=_season_start(league_date),
                league_date=league_date,
                start_time=start,
                home_id=home.team_id,
                away_id=away.team_id,
                home_name=home.official_name,
                away_name=away.official_name,
                home_score=home_score,
                away_score=away_score,
                arena=arena,
            )
        )
    games.sort(key=lambda item: (item.start_time, item.source_key))
    return ResultParse(games=games, rejections=rejections)


def load_result_file(path: Path) -> ResultParse:
    document = json.loads(path.read_text())
    if not isinstance(document, dict) or not isinstance(document.get("games"), list):
        return ResultParse(rejections=[ResultRejection(reason="malformed_results", detail="games list is missing")])
    games: list[CompletedGame] = []
    rejections: list[ResultRejection] = []
    for item in document["games"]:
        try:
            games.append(CompletedGame.model_validate(item))
        except ValueError as exc:
            rejections.append(ResultRejection(reason="malformed_results", detail=str(exc)[:160]))
    games.sort(key=lambda item: (item.start_time, item.source_key))
    return ResultParse(games=games, rejections=rejections)


def _score(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    if not text or not text.isdigit():
        return None
    return int(text)


def _key_date(key: str) -> date | None:
    try:
        return date(int(key[0:4]), int(key[4:6]), int(key[6:8]))
    except ValueError:
        return None


def _season_start(league_date: date) -> int:
    return league_date.year if league_date.month >= 8 else league_date.year - 1


def _season_from_game_id(game_id: str | None) -> int | None:
    if game_id is None or len(game_id) < 5 or not game_id[3:5].isdigit():
        return None
    return 2000 + int(game_id[3:5])


def _tip_utc(league_date: date, tip: str) -> datetime:
    match = _TIP.fullmatch(tip.replace(" ", "").lower())
    if match is None:
        raise ValueError("tip")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if match.group(3) == "p" and hour != 12:
        hour += 12
    if match.group(3) == "a" and hour == 12:
        hour = 0
    local = datetime(league_date.year, league_date.month, league_date.day, hour, minute, tzinfo=_ET)
    return ensure_utc(local)

