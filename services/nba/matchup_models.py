"""Matchup Snapshot contracts. Every field is additive and optional on the existing responses.

Ratings are points per 100 possessions. Rates are fractions in [0, 1] (0.541 is 54.1%).
Probabilities and their delta are decimal strings, matching the rest of the NBA contract.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

InjuryStatus = Literal["OUT", "Doubtful", "Questionable"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- computed from stored data -------------------------------------------------------------


class TeamRest(_Model):
    """`rest_days` is days with no game between the previous game and this one: 0 is a back-to-back."""

    rest_days: int | None
    is_b2b: bool
    is_3_in_4: bool


class ScheduleContext(_Model):
    away: TeamRest
    home: TeamRest
    #: home.rest_days - away.rest_days. Positive favors home, negative favors away. Null if either is unknown.
    rest_edge: int | None


class LineMovement(_Model):
    """First stored consensus observation to the latest one. `open` is not the market opening."""

    open_home_prob: str | None
    current_home_prob: str | None
    home_prob_delta: str | None
    observation_count: int
    first_observed_at: str | None
    last_observed_at: str | None


# --- fetched in refresh and stored ----------------------------------------------------------


class RatingSet(_Model):
    games: int | None = None
    ortg: float | None = None
    drtg: float | None = None
    net_rtg: float | None = None


class FourFactors(_Model):
    pace: float | None = None
    efg_pct: float | None = None
    tov_pct: float | None = None
    oreb_pct: float | None = None
    dreb_pct: float | None = None
    #: Free-throw rate, FTA / FGA.
    ftr: float | None = None
    #: Three-point attempt rate, 3PA / FGA.
    three_par: float | None = None


class TeamStats(_Model):
    season: RatingSet | None = None
    last10: RatingSet | None = None
    #: Ratings in home games only.
    home: RatingSet | None = None
    #: Ratings in road games only.
    road: RatingSet | None = None
    four_factors: FourFactors | None = None


class TeamStatsPayload(_Model):
    """Stored `team_stats` snapshot. Keys are internal team ids such as ``por``."""

    season: str
    teams: dict[str, TeamStats] = Field(default_factory=dict)


class InjuredPlayer(_Model):
    player_name: str
    status: InjuryStatus
    reason: str | None = None
    mpg: float | None = None
    usg_pct: float | None = None
    on_off_net_rtg: float | None = None


class TeamInjuryReport(_Model):
    #: False when the team appears on the report but has not submitted. Unknown is not "healthy".
    submitted: bool
    game_date: str | None = None
    players: list[InjuredPlayer] = Field(default_factory=list)


class InjuryPayload(_Model):
    """Stored `injuries` snapshot. Keys are internal team ids."""

    report_at: str | None = None
    teams: dict[str, TeamInjuryReport] = Field(default_factory=dict)


# --- API views --------------------------------------------------------------------------------


class EfficiencySide(_Model):
    season: RatingSet | None
    last10: RatingSet | None
    #: The split that applies to this side in this game: Home for the home team, Road for the away team.
    split: RatingSet | None
    split_label: Literal["Home", "Road"]


class Efficiency(_Model):
    away: EfficiencySide | None
    home: EfficiencySide | None


class FourFactorsView(_Model):
    away: FourFactors | None
    home: FourFactors | None


class InjurySummarySide(_Model):
    out_count: int
    doubtful_count: int
    questionable_count: int
    notable_players: list[str]


class InjurySummary(_Model):
    away: InjurySummarySide | None
    home: InjurySummarySide | None


class TeamInjuries(_Model):
    out_count: int
    doubtful_count: int
    questionable_count: int
    notable_players: list[str]
    players: list[InjuredPlayer]


class InjuriesView(_Model):
    away: TeamInjuries | None
    home: TeamInjuries | None
    report_at: str | None = None


class MatchupSummary(_Model):
    """Tier 1: what a slate card needs."""

    schedule: ScheduleContext | None
    line_movement: LineMovement | None
    injury_summary: InjurySummary | None


class MatchupSnapshot(_Model):
    """Tier 2: what the game detail needs."""

    schedule: ScheduleContext | None
    line_movement: LineMovement | None
    efficiency: Efficiency | None
    four_factors: FourFactorsView | None
    injuries: InjuriesView | None
    team_stats_captured_at: str | None = None
    injuries_captured_at: str | None = None
