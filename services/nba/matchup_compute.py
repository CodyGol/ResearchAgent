"""Pure matchup helpers. No I/O: rest from the stored schedule, line movement from stored consensus rows,
and the API views over stored team-stat and injury snapshots.

Calendar days use the Eastern slate date, the same rule as the league dates in the schedule file.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol
from zoneinfo import ZoneInfo

from services.nba.matchup_models import (
    Efficiency,
    EfficiencySide,
    FourFactorsView,
    InjuriesView,
    InjurySummary,
    InjurySummarySide,
    InjuryPayload,
    LineMovement,
    MatchupSnapshot,
    MatchupSummary,
    ScheduleContext,
    TeamInjuries,
    TeamInjuryReport,
    TeamRest,
    TeamStatsPayload,
)

if TYPE_CHECKING:
    from services.nba.prospective import ProspectiveObservation

LEAGUE_ZONE = ZoneInfo("America/New_York")
#: A game postponed or canceled is not a game the team plays on that date.
_NOT_PLAYED = frozenset({"canceled", "postponed"})
_NOTABLE_PLAYERS = 2
_STATUS_RANK = {"OUT": 0, "Doubtful": 1, "Questionable": 2}


class GameLike(Protocol):
    official_game_id: str
    tipoff: datetime
    home_id: str
    away_id: str
    status: str


@dataclass(frozen=True)
class MatchupInputs:
    """Stored snapshots read for one request. ``None`` means the snapshot is not available."""

    team_stats: TeamStatsPayload | None = None
    team_stats_at: str | None = None
    injuries: InjuryPayload | None = None
    injuries_at: str | None = None


def slate_date(tipoff: datetime) -> date:
    aware = tipoff if tipoff.tzinfo is not None else tipoff.replace(tzinfo=timezone.utc)
    return aware.astimezone(LEAGUE_ZONE).date()


class RestIndex:
    """Each team's game dates from the stored schedule. Built once, queried per game."""

    def __init__(self, games: Iterable[GameLike]) -> None:
        dates: dict[str, list[date]] = {}
        for game in games:
            if game.status in _NOT_PLAYED:
                continue
            day = slate_date(game.tipoff)
            dates.setdefault(game.home_id, []).append(day)
            dates.setdefault(game.away_id, []).append(day)
        self._dates = {team: sorted(days) for team, days in dates.items()}

    def team_rest(self, team_id: str, tipoff: datetime) -> TeamRest:
        day = slate_date(tipoff)
        days = self._dates.get(team_id, [])
        before = bisect_left(days, day)
        previous = days[before - 1] if before > 0 else None
        rest = None if previous is None else (day - previous).days - 1
        window_start = bisect_left(days, day - timedelta(days=3))
        games_in_window = before - window_start + 1  # earlier games in the 4-day window, plus this one
        return TeamRest(rest_days=rest, is_b2b=rest == 0, is_3_in_4=games_in_window >= 3)

    def context(self, game: GameLike) -> ScheduleContext:
        return self.context_for(game.away_id, game.home_id, game.tipoff)

    def context_for(self, away_id: str, home_id: str, tipoff: datetime) -> ScheduleContext:
        away = self.team_rest(away_id, tipoff)
        home = self.team_rest(home_id, tipoff)
        edge = None if home.rest_days is None or away.rest_days is None else home.rest_days - away.rest_days
        return ScheduleContext(away=away, home=home, rest_edge=edge)


_INDEX_CACHE: list[tuple[list[GameLike], RestIndex]] = []


def rest_index_for(games: list[GameLike]) -> RestIndex:
    """Index for a loaded schedule. The cache holds the list itself, so identity cannot be reused."""

    if _INDEX_CACHE and _INDEX_CACHE[0][0] is games:
        return _INDEX_CACHE[0][1]
    index = RestIndex(games)
    _INDEX_CACHE[:] = [(games, index)]
    return index


# A consensus row carries a usable no-vig probability when it is a valid in-window comparison or an
# outside-window snapshot (for example an overnight line). Other statuses are not stored consensus lines.
_MOVEMENT_STATUSES = frozenset({"valid", "outside_window"})


def line_movement(rows: Iterable[ProspectiveObservation]) -> LineMovement:
    """Earliest to latest stored consensus for one game, in chronological order.

    Outside-window rows count, so an overnight open can be compared with a later in-window price.
    ``observation_count`` is the number of distinct consensus timestamps.
    """

    stored = sorted(
        (
            row
            for row in rows
            if row.kind == "consensus" and row.status in _MOVEMENT_STATUSES and row.home_no_vig is not None
        ),
        key=lambda row: (row.observed_at, row.observation_id),
    )
    if not stored:
        return LineMovement(
            open_home_prob=None,
            current_home_prob=None,
            home_prob_delta=None,
            observation_count=0,
            first_observed_at=None,
            last_observed_at=None,
        )
    first, last = stored[0], stored[-1]
    opened: Decimal = first.home_no_vig  # type: ignore[assignment]  # filtered above
    current: Decimal = last.home_no_vig  # type: ignore[assignment]
    return LineMovement(
        open_home_prob=format(opened, "f"),
        current_home_prob=format(current, "f"),
        home_prob_delta=format(current - opened, "f"),
        observation_count=len({row.observed_at for row in stored}),
        first_observed_at=_utc(first.observed_at),
        last_observed_at=_utc(last.observed_at),
    )


def _utc(value: datetime) -> str:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _usable(report: TeamInjuryReport | None, game_date: date) -> TeamInjuryReport | None:
    """A report counts only when the team submitted and the report is for this game's date."""

    if report is None or not report.submitted:
        return None
    if report.game_date is not None and report.game_date != game_date.isoformat():
        return None
    return report


def _notable(report: TeamInjuryReport) -> list[str]:
    ranked = sorted(
        report.players,
        key=lambda player: (-(player.mpg if player.mpg is not None else -1.0), _STATUS_RANK[player.status], player.player_name),
    )
    return [player.player_name for player in ranked[:_NOTABLE_PLAYERS]]


def _counts(report: TeamInjuryReport) -> tuple[int, int, int]:
    statuses = [player.status for player in report.players]
    return statuses.count("OUT"), statuses.count("Doubtful"), statuses.count("Questionable")


def _summary_side(report: TeamInjuryReport | None, game_date: date) -> InjurySummarySide | None:
    usable = _usable(report, game_date)
    if usable is None:
        return None
    out, doubtful, questionable = _counts(usable)
    return InjurySummarySide(
        out_count=out,
        doubtful_count=doubtful,
        questionable_count=questionable,
        notable_players=_notable(usable),
    )


def _injuries_side(report: TeamInjuryReport | None, game_date: date) -> TeamInjuries | None:
    usable = _usable(report, game_date)
    if usable is None:
        return None
    out, doubtful, questionable = _counts(usable)
    ordered = sorted(
        usable.players,
        key=lambda player: (_STATUS_RANK[player.status], -(player.mpg if player.mpg is not None else -1.0), player.player_name),
    )
    return TeamInjuries(
        out_count=out,
        doubtful_count=doubtful,
        questionable_count=questionable,
        notable_players=_notable(usable),
        players=ordered,
    )


def injury_summary(inputs: MatchupInputs | None, away_id: str, home_id: str, game_date: date) -> InjurySummary | None:
    if inputs is None or inputs.injuries is None:
        return None
    teams = inputs.injuries.teams
    away = _summary_side(teams.get(away_id), game_date)
    home = _summary_side(teams.get(home_id), game_date)
    if away is None and home is None:
        return None
    return InjurySummary(away=away, home=home)


def build_summary(
    schedule: ScheduleContext | None,
    movement: LineMovement | None,
    inputs: MatchupInputs | None,
    *,
    away_id: str,
    home_id: str,
    game_date: date,
) -> MatchupSummary:
    return MatchupSummary(
        schedule=schedule,
        line_movement=movement,
        injury_summary=injury_summary(inputs, away_id, home_id, game_date),
    )


def build_snapshot(
    schedule: ScheduleContext | None,
    movement: LineMovement | None,
    inputs: MatchupInputs | None,
    *,
    away_id: str,
    home_id: str,
    game_date: date,
) -> MatchupSnapshot:
    efficiency = four_factors = injuries = None
    stats_at = injuries_at = None
    if inputs is not None and inputs.team_stats is not None:
        stats_at = inputs.team_stats_at
        teams = inputs.team_stats.teams
        away_stats, home_stats = teams.get(away_id), teams.get(home_id)
        efficiency = Efficiency(
            away=None
            if away_stats is None
            else EfficiencySide(season=away_stats.season, last10=away_stats.last10, split=away_stats.road, split_label="Road"),
            home=None
            if home_stats is None
            else EfficiencySide(season=home_stats.season, last10=home_stats.last10, split=home_stats.home, split_label="Home"),
        )
        four_factors = FourFactorsView(
            away=None if away_stats is None else away_stats.four_factors,
            home=None if home_stats is None else home_stats.four_factors,
        )
    if inputs is not None and inputs.injuries is not None:
        away_report = _injuries_side(inputs.injuries.teams.get(away_id), game_date)
        home_report = _injuries_side(inputs.injuries.teams.get(home_id), game_date)
        if away_report is not None or home_report is not None:
            injuries = InjuriesView(away=away_report, home=home_report, report_at=inputs.injuries.report_at)
            injuries_at = inputs.injuries_at
    return MatchupSnapshot(
        schedule=schedule,
        line_movement=movement,
        efficiency=efficiency,
        four_factors=four_factors,
        injuries=injuries,
        team_stats_captured_at=stats_at,
        injuries_captured_at=injuries_at,
    )
