"""Pregame features from results that already happened. Market prices are not inputs."""

from __future__ import annotations

import math
from datetime import date, timedelta
from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import HOME_CITY_LATLON
from services.nba.elo import EloState, rating_of
from services.nba.results import CompletedGame

FEATURE_VERSION = "nba-features-v1"
_SHRINK_GAMES = 10
_RECENT = 10


class FeatureRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_version: str = FEATURE_VERSION
    home_id: str
    away_id: str
    elo_diff: float
    rest_diff: float | None
    home_back_to_back: int | None
    away_back_to_back: int | None
    recent_margin_diff: float
    schedule_density_diff: float
    travel_diff_km: float | None
    limitations: list[str] = Field(default_factory=list)
    data_cutoff: str | None = None


class TeamHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    margins: list[float] = Field(default_factory=list)
    dates: list[date] = Field(default_factory=list)
    sites: list[str] = Field(default_factory=list)


def empty_histories() -> dict[str, TeamHistory]:
    return {}


def feature_row(
    game_home: str,
    game_away: str,
    league_date: date,
    state: EloState,
    histories: dict[str, TeamHistory],
    *,
    data_cutoff: str | None,
) -> FeatureRow:
    limitations: list[str] = []
    home_rest = _rest(histories.get(game_home), league_date)
    away_rest = _rest(histories.get(game_away), league_date)
    rest_diff = None
    home_b2b = None
    away_b2b = None
    if home_rest is None or away_rest is None:
        limitations.append("rest_unknown")
    else:
        rest_diff = float(home_rest - away_rest)
        home_b2b = 1 if home_rest == 1 else 0
        away_b2b = 1 if away_rest == 1 else 0
    travel = _travel_diff(histories.get(game_home), histories.get(game_away), game_home)
    if travel is None:
        limitations.append("travel_unknown")
    return FeatureRow(
        home_id=game_home,
        away_id=game_away,
        elo_diff=float(rating_of(state, game_home) - rating_of(state, game_away)),
        rest_diff=rest_diff,
        home_back_to_back=home_b2b,
        away_back_to_back=away_b2b,
        recent_margin_diff=_shrunk_margin(histories.get(game_home)) - _shrunk_margin(histories.get(game_away)),
        schedule_density_diff=_density(histories.get(game_home), league_date) - _density(histories.get(game_away), league_date),
        travel_diff_km=travel,
        limitations=limitations,
        data_cutoff=data_cutoff,
    )


def record_result(histories: dict[str, TeamHistory], game: CompletedGame) -> None:
    """Append a finished game. Call this only after the pregame feature row is stored."""

    _append(histories, game.home_id, game.home_score - game.away_score, game.league_date, game.home_id)
    _append(histories, game.away_id, game.away_score - game.home_score, game.league_date, game.home_id)


def vector(row: FeatureRow) -> list[float]:
    """Model columns. Missing rest or travel is zero and is named in limitations."""

    return [
        1.0,
        row.elo_diff / 400.0,
        0.0 if row.rest_diff is None else row.rest_diff,
        0.0 if row.home_back_to_back is None else float(row.home_back_to_back),
        0.0 if row.away_back_to_back is None else float(row.away_back_to_back),
        row.recent_margin_diff,
        row.schedule_density_diff,
        0.0 if row.travel_diff_km is None else row.travel_diff_km / 1000.0,
    ]


FEATURE_NAMES = (
    "intercept",
    "elo_diff_400",
    "rest_diff",
    "home_back_to_back",
    "away_back_to_back",
    "recent_margin_diff",
    "schedule_density_diff",
    "travel_diff_1000km",
)

DATA_GAPS = (
    "Adjusted offensive rating, defensive rating, net rating, pace, effective field-goal percentage, "
    "turnover rate, rebounding rate, and free-throw rate are absent. The schedule results have no box scores.",
    "Player availability is not ingested. The team model records that gap and does not assign a player impact.",
    "Basketball-reference keys are not official NBA game ids and are not joined to sportsbook or Kalshi rows.",
)


def _append(histories: dict[str, TeamHistory], team_id: str, margin: int, league_date: date, site_team_id: str) -> None:
    history = histories.setdefault(team_id, TeamHistory())
    history.margins.append(float(margin))
    history.dates.append(league_date)
    history.sites.append(site_team_id)


def _rest(history: TeamHistory | None, league_date: date) -> int | None:
    if history is None or not history.dates:
        return None
    return (league_date - history.dates[-1]).days


def _density(history: TeamHistory | None, league_date: date) -> float:
    if history is None:
        return 0.0
    window_start = league_date - timedelta(days=7)
    return float(sum(1 for played in history.dates if window_start <= played < league_date))


def _shrunk_margin(history: TeamHistory | None) -> float:
    if history is None or not history.margins:
        return 0.0
    recent = history.margins[-_RECENT:]
    return sum(recent) / (len(recent) + _SHRINK_GAMES)


def _travel_diff(home_history: TeamHistory | None, away_history: TeamHistory | None, home_id: str) -> float | None:
    home_travel = _travel_km(home_history, home_id)
    away_travel = _travel_km(away_history, home_id)
    if home_travel is None or away_travel is None:
        return None
    return away_travel - home_travel


def _travel_km(history: TeamHistory | None, destination_team_id: str) -> float | None:
    if history is None or not history.sites:
        return None
    origin = HOME_CITY_LATLON.get(history.sites[-1])
    destination = HOME_CITY_LATLON.get(destination_team_id)
    if origin is None or destination is None:
        return None
    return _haversine(origin, destination)


def _haversine(origin: tuple[float, float], destination: tuple[float, float]) -> float:
    lat1, lon1 = origin
    lat2, lon2 = destination
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))

