"""NBA slate from the games-page schedule. Market rows only enrich a listed game."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from domain.sports import EventStatus
from services.nba.game_view import (
    MarketSnapshot,
    ScheduleGame,
    _prior_games,
    _season_start,
    _team_view,
    _unavailable_team,
    _when,
    _with_earlier_finals,
    market_snapshot,
)
from services.nba.matchup_compute import MatchupInputs, build_summary, line_movement, rest_index_for, slate_date
from services.nba.matchup_models import MatchupSummary
from services.nba.prospective import ProspectiveObservation
from services.nba.results import CompletedGame, load_result_file
from services.nba.schedule import parse_nba_schedule

ROOT = Path(__file__).resolve().parents[2]
SCHEDULE_PATH = ROOT / "data" / "nba" / "nba_com_games_schedule.json"
OBSERVATION_PATH = ROOT / "data" / "nba" / "prospective" / "observations.jsonl"
RESULTS_PATH = ROOT / "data" / "nba" / "bref_completed_games.json"
_STATUS = {
    EventStatus.SCHEDULED: "scheduled",
    EventStatus.IN_PROGRESS: "live",
    EventStatus.FINAL: "final",
    EventStatus.POSTPONED: "postponed",
    EventStatus.CANCELED: "canceled",
    EventStatus.SUSPENDED: "suspended",
}
_UPCOMING = {"scheduled", "live", "postponed", "suspended", "canceled"}
_LIMITATION = (
    "Games come from NBA.com games pages, one league date at a time. "
    "The league CDN full schedule and the data.nba.com full schedule returned HTTP 403. "
    "This file is a snapshot, not a live feed. A postponement after the retrieval time is not included until the snapshot is replaced. "
    "The year index had no games after the coverage end. Dates before 2026-10-01 belong to the previous season and were not requested."
)


class ScheduleCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    retrieved_at: str | None
    coverage_start: str | None
    coverage_end: str | None
    games_listed: int
    games_omitted: int
    omission_reasons: dict[str, int]
    dates_failed: list[str]
    limitation: str


class SlateTeam(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: str
    tricode: str
    name: str
    form_available: bool
    wins: int | None = None
    losses: int | None = None
    last_five: list[str] = Field(default_factory=list)
    rest_days: int | None = None
    back_to_back: bool | None = None
    games_counted: int | None = None


class SlateGame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    league_date: str
    tipoff: str
    status: str
    season_type: str | None
    away: SlateTeam
    home: SlateTeam
    home_score: int | None
    away_score: int | None
    market: MarketSnapshot
    #: Additive. Rest, line movement, and an injury summary for the card. Null parts are not stored.
    matchup_summary: MatchupSummary | None = None


class SlateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule: ScheduleCoverage
    games: list[SlateGame]


class ScheduleLoad(BaseModel):
    model_config = ConfigDict(extra="forbid")

    games: list[ScheduleGame]
    coverage: ScheduleCoverage


_CACHE: tuple[Path, int, ScheduleLoad] | None = None


def load_schedule(path: Path | None = None) -> ScheduleLoad:
    source = path or SCHEDULE_PATH
    if not source.is_file():
        return ScheduleLoad(games=[], coverage=_empty_coverage(str(source)))
    stamp = source.stat().st_mtime_ns
    global _CACHE
    if _CACHE is not None and _CACHE[0] == source and _CACHE[1] == stamp:
        return _CACHE[2]
    loaded = parse_schedule_document(json.loads(source.read_text()))
    _CACHE = (source, stamp, loaded)
    return loaded


def scheduled_game(official_id: str, path: Path | None = None) -> ScheduleGame | None:
    for game in load_schedule(path).games:
        if game.official_game_id == official_id:
            return game
    return None


def parse_schedule_document(document: object) -> ScheduleLoad:
    parsed = parse_nba_schedule(document if isinstance(document, dict) else {})
    raw = _raw_games(document)
    games: list[ScheduleGame] = []
    for event in parsed.events:
        game_id = event.provider_ids.get("nba")
        if not isinstance(game_id, str):
            continue
        card = raw.get(game_id, {})
        status = _STATUS.get(event.status, "scheduled")
        home_score, away_score = _scores(card, status)
        season_type = card.get("seasonType") if isinstance(card.get("seasonType"), str) else None
        games.append(
            ScheduleGame(
                official_game_id=game_id,
                league_date=event.game_date.isoformat() if event.game_date is not None else "",
                tipoff=event.start_time,
                home_id=event.home.id,
                away_id=event.away.id,
                status=status,
                home_score=home_score,
                away_score=away_score,
                season_type=season_type,
            )
        )
    games.sort(key=lambda game: (game.tipoff, game.official_game_id))
    meta = document if isinstance(document, dict) else {}
    coverage_block = meta.get("coverage") if isinstance(meta.get("coverage"), dict) else {}
    failed = (coverage_block.get("dates_failed") if isinstance(coverage_block, dict) else None) or []
    dates_failed = [item["date"] for item in failed if isinstance(item, dict) and isinstance(item.get("date"), str)]
    dates = [game.league_date for game in games]
    reasons: dict[str, int] = {}
    for rejection in parsed.rejections:
        reasons[rejection.reason] = reasons.get(rejection.reason, 0) + 1
    source = meta.get("source") if isinstance(meta.get("source"), str) else "https://www.nba.com/games"
    retrieved = meta.get("retrieved_at") if isinstance(meta.get("retrieved_at"), str) else None
    return ScheduleLoad(
        games=games,
        coverage=ScheduleCoverage(
            source=source,
            retrieved_at=retrieved,
            coverage_start=min(dates) if dates else None,
            coverage_end=max(dates) if dates else None,
            games_listed=len(games),
            games_omitted=len(parsed.rejections),
            omission_reasons=reasons,
            dates_failed=dates_failed,
            limitation=_LIMITATION,
        ),
    )


def build_slate(
    schedule: ScheduleLoad,
    observations: list[ProspectiveObservation],
    results: list[CompletedGame] | None,
    *,
    league_date: str | None = None,
    status: str | None = None,
    matchup: MatchupInputs | None = None,
) -> SlateResponse:
    rest_index = rest_index_for(schedule.games)
    grouped: dict[str, list[ProspectiveObservation]] = {}
    for row in observations:
        grouped.setdefault(row.official_game_id, []).append(row)
    history = None
    if results is not None:
        horizon = datetime(9999, 1, 1, tzinfo=timezone.utc)
        history = _with_earlier_finals(results, observations, horizon)
    games: list[SlateGame] = []
    for game in schedule.games:
        if league_date is not None and game.league_date != league_date:
            continue
        if status == "upcoming" and game.status not in _UPCOMING:
            continue
        if status == "completed" and game.status != "final":
            continue
        tipoff = game.tipoff if game.tipoff.tzinfo is not None else game.tipoff.replace(tzinfo=timezone.utc)
        season = _season_start(datetime.fromisoformat(game.league_date).date()) if game.league_date else 0
        rows = grouped.get(game.official_game_id, [])
        score_home, score_away = _slate_score(game, rows)
        games.append(
            SlateGame(
                official_game_id=game.official_game_id,
                league_date=game.league_date,
                tipoff=_when(tipoff) or "",
                status=_slate_status(game, rows),
                season_type=game.season_type,
                away=_form(game.away_id, season, history, game.league_date, tipoff),
                home=_form(game.home_id, season, history, game.league_date, tipoff),
                home_score=score_home,
                away_score=score_away,
                market=market_snapshot(rows, game.home_id, game.away_id),
                matchup_summary=build_summary(
                    rest_index.context(game),
                    line_movement(rows),
                    matchup,
                    away_id=game.away_id,
                    home_id=game.home_id,
                    game_date=slate_date(tipoff),
                ),
            )
        )
    return SlateResponse(schedule=schedule.coverage, games=games)


def load_slate(
    *,
    league_date: str | None = None,
    status: str | None = None,
    schedule_path: Path | None = None,
    observation_path: Path | None = None,
    results_path: Path | None = None,
) -> SlateResponse:
    from services.nba.matchup_store import load_matchup_inputs
    from services.nba.observation_source import load_observations

    observations = load_observations(observation_path or OBSERVATION_PATH)
    results_file = results_path or RESULTS_PATH
    results = load_result_file(results_file).games if results_file.is_file() else None
    return build_slate(
        load_schedule(schedule_path),
        observations,
        results,
        league_date=league_date,
        status=status,
        matchup=load_matchup_inputs(),
    )


def _form(
    team_id: str,
    season: int,
    history: list[CompletedGame] | None,
    league_date: str,
    tipoff: datetime,
) -> SlateTeam:
    if history is None:
        blank = _unavailable_team(team_id, season)
        return SlateTeam(team_id=blank.team_id, tricode=blank.tricode, name=blank.name, form_available=False)
    team = _team_view(team_id, season, _prior_games(history, team_id, tipoff, season), league_date)
    record = team.record
    return SlateTeam(
        team_id=team.team_id,
        tricode=team.tricode,
        name=team.name,
        form_available=True,
        wins=None if record is None else record.wins,
        losses=None if record is None else record.losses,
        last_five=team.last_five,
        rest_days=team.rest_days,
        back_to_back=team.back_to_back,
        games_counted=team.games_counted,
    )


def _slate_status(game: ScheduleGame, rows: list[ProspectiveObservation]) -> str:
    outcome = next((row for row in rows if row.kind == "outcome" and row.status == "final"), None)
    if outcome is not None:
        return "final"
    return game.status


def _slate_score(game: ScheduleGame, rows: list[ProspectiveObservation]) -> tuple[int | None, int | None]:
    outcome = next(
        (row for row in rows if row.kind == "outcome" and row.status == "final" and row.home_score is not None),
        None,
    )
    if outcome is not None:
        return outcome.home_score, outcome.away_score
    if game.status in {"final", "live"}:
        return game.home_score, game.away_score
    return None, None


def _scores(card: dict[str, object], status: str) -> tuple[int | None, int | None]:
    if status not in {"final", "live"}:
        return None, None
    return _int_score(card.get("homeTeam")), _int_score(card.get("awayTeam"))


def _int_score(team: object) -> int | None:
    if not isinstance(team, dict):
        return None
    value = team.get("score")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _raw_games(document: object) -> dict[str, dict[str, object]]:
    found: dict[str, dict[str, object]] = {}
    if not isinstance(document, dict):
        return found
    league = document.get("leagueSchedule")
    dates = league.get("gameDates") if isinstance(league, dict) else None
    if not isinstance(dates, list):
        return found
    for bucket in dates:
        games = bucket.get("games") if isinstance(bucket, dict) else None
        if not isinstance(games, list):
            continue
        for game in games:
            if isinstance(game, dict) and isinstance(game.get("gameId"), str):
                found.setdefault(game["gameId"], game)
    return found


def _empty_coverage(source: str) -> ScheduleCoverage:
    return ScheduleCoverage(
        source=source,
        retrieved_at=None,
        coverage_start=None,
        coverage_end=None,
        games_listed=0,
        games_omitted=0,
        omission_reasons={},
        dates_failed=[],
        limitation=_LIMITATION,
    )
