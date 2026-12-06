"""Canonical NBA schedule ingestion.

Production input is the league schedule document, keyed by the official game id.
The synthetic slate fixture is not a source. Team identity is the closed tricode
registry. A reschedule updates the same game id. A second row for that id is rejected.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import team_by_tricode
from domain.sports import Competitor, EventStatus, Sport, SportsEvent, ensure_utc

_GAME_ID = re.compile(r"^\d{10}$")
_ACCEPTED_PREFIXES = {"001", "002", "004", "005"}
_DATE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})")


class ScheduleRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    game_id: str | None = None
    detail: str = ""


class ScheduleParse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[SportsEvent] = Field(default_factory=list)
    rejections: list[ScheduleRejection] = Field(default_factory=list)


def parse_nba_schedule(document: object) -> ScheduleParse:
    """Parse one league schedule document. Invalid games are rejected, not guessed."""

    if not isinstance(document, dict):
        return ScheduleParse(
            rejections=[ScheduleRejection(reason="malformed_schedule", detail="document is not an object")]
        )
    league = document.get("leagueSchedule")
    if not isinstance(league, dict):
        return ScheduleParse(
            rejections=[ScheduleRejection(reason="malformed_schedule", detail="leagueSchedule is missing")]
        )
    dates = league.get("gameDates")
    if not isinstance(dates, list):
        return ScheduleParse(
            rejections=[ScheduleRejection(reason="malformed_schedule", detail="gameDates is missing")]
        )
    found: dict[str, SportsEvent] = {}
    rejections: list[ScheduleRejection] = []
    for bucket in dates:
        if not isinstance(bucket, dict):
            rejections.append(ScheduleRejection(reason="malformed_schedule", detail="gameDates entry is not an object"))
            continue
        games = bucket.get("games")
        if not isinstance(games, list):
            rejections.append(ScheduleRejection(reason="malformed_schedule", detail="games is missing"))
            continue
        for game in games:
            event, rejection = _game(game)
            if rejection is not None:
                rejections.append(rejection)
                continue
            assert event is not None and event.canonical_key is not None
            previous = found.get(event.canonical_key)
            if previous is None:
                found[event.canonical_key] = event
                continue
            if _same_identity(previous, event):
                rejections.append(
                    ScheduleRejection(
                        reason="duplicate_game",
                        game_id=event.provider_ids.get("nba"),
                        detail="the same game id was repeated",
                    )
                )
                continue
            found.pop(event.canonical_key, None)
            rejections.append(
                ScheduleRejection(
                    reason="conflicting_game",
                    game_id=event.provider_ids.get("nba"),
                    detail="the same game id was listed with a different identity",
                )
            )
    return ScheduleParse(events=list(found.values()), rejections=rejections)


def _same_identity(left: SportsEvent, right: SportsEvent) -> bool:
    return (
        left.home.id == right.home.id
        and left.away.id == right.away.id
        and left.start_time == right.start_time
        and left.status == right.status
        and left.game_date == right.game_date
    )


def _game(game: object) -> tuple[SportsEvent | None, ScheduleRejection | None]:
    if not isinstance(game, dict):
        return None, ScheduleRejection(reason="malformed_schedule", detail="game is not an object")
    raw_id = game.get("gameId")
    game_id = raw_id if isinstance(raw_id, str) else None
    if game_id is None or _GAME_ID.fullmatch(game_id) is None or game_id[:3] not in _ACCEPTED_PREFIXES:
        return None, ScheduleRejection(reason="invalid_game_id", game_id=game_id, detail="gameId is not an official NBA id")
    home = _competitor(game.get("homeTeam"))
    away = _competitor(game.get("awayTeam"))
    if isinstance(home, ScheduleRejection):
        home.game_id = game_id
        return None, home
    if isinstance(away, ScheduleRejection):
        away.game_id = game_id
        return None, away
    if home.team_id == away.team_id:
        return None, ScheduleRejection(reason="missing_team_identity", game_id=game_id, detail="home and away are the same team")
    league_date = _league_date(game.get("gameDate") if isinstance(game.get("gameDate"), str) else None)
    if league_date is None:
        slate = game.get("gameDate")
        return None, ScheduleRejection(
            reason="missing_league_date",
            game_id=game_id,
            detail="gameDate is missing" if not isinstance(slate, str) else "gameDate is not MM/DD/YYYY",
        )
    try:
        start = ensure_utc(_parse_time(game.get("gameDateTimeUTC")))
    except ValueError:
        return None, ScheduleRejection(reason="invalid_start_time", game_id=game_id, detail="gameDateTimeUTC is missing or invalid")
    status = _status(game)
    arena = game.get("arenaName")
    event = SportsEvent(
        id=f"evt_nba_{game_id}",
        sport=Sport.NBA,
        league="nba",
        home=home.competitor,
        away=away.competitor,
        start_time=start,
        status=status,
        provider_ids={"nba": game_id},
        site=arena if isinstance(arena, str) and arena.strip() else None,
        neutral_site=False,
        canonical_key=f"nba:{game_id}",
        game_date=league_date,
    )
    return event, None


class _ParsedTeam(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: str
    competitor: Competitor


def _competitor(value: object) -> _ParsedTeam | ScheduleRejection:
    if not isinstance(value, dict):
        return ScheduleRejection(reason="missing_team_identity", detail="team object is missing")
    raw = value.get("teamTricode")
    if not isinstance(raw, str) or not raw.strip():
        return ScheduleRejection(reason="missing_team_identity", detail="teamTricode is missing")
    team = team_by_tricode(raw)
    if team is None:
        return ScheduleRejection(reason="unknown_team", detail="teamTricode is not an NBA team")
    nba_id = value.get("teamId")
    provider_ids = {"nba": str(nba_id)} if isinstance(nba_id, int) else {}
    if provider_ids and provider_ids["nba"] != team.nba_team_id:
        return ScheduleRejection(reason="unknown_team", detail="teamId does not match the tricode registry")
    return _ParsedTeam(
        team_id=team.team_id,
        competitor=Competitor(id=team.team_id, name=team.official_name, provider_ids=provider_ids),
    )


def _league_date(value: str | None) -> date | None:
    if value is None:
        return None
    match = _DATE.match(value.strip())
    if match is None:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_time(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _status(game: dict[str, object]) -> EventStatus:
    text = game.get("gameStatusText")
    folded = text.casefold() if isinstance(text, str) else ""
    if "postpon" in folded or game.get("isPostponed") is True:
        return EventStatus.POSTPONED
    if "cancel" in folded:
        return EventStatus.CANCELED
    if "suspend" in folded:
        return EventStatus.SUSPENDED
    code = game.get("gameStatus")
    if code == 2:
        return EventStatus.IN_PROGRESS
    if code == 3:
        return EventStatus.FINAL
    return EventStatus.SCHEDULED
