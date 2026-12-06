"""Chronological Elo ratings. A game updates ratings only after its pregame probability is read."""

from __future__ import annotations

from decimal import Decimal, localcontext

from pydantic import BaseModel, ConfigDict, Field

ELO_VERSION = "nba-elo-v1"
ELO_MEAN = Decimal("1500")
ELO_K = Decimal("20")
ELO_HOME = Decimal("100")
ELO_REGRESSION = Decimal("0.75")
_SCALE = Decimal("400")


class RatingSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: str
    rating: Decimal
    games_played: int = Field(..., ge=0)
    season_start_year: int


class EloState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = ELO_VERSION
    ratings: dict[str, Decimal] = Field(default_factory=dict)
    games_played: dict[str, int] = Field(default_factory=dict)
    season_start_year: int | None = None


def rating_of(state: EloState, team_id: str) -> Decimal:
    return state.ratings.get(team_id, ELO_MEAN)


def begin_season(state: EloState, season_start_year: int, *, regression: Decimal = ELO_REGRESSION) -> EloState:
    """Pull every stored rating toward 1500 when the season changes. The first season does not move."""

    if state.season_start_year is None or state.season_start_year == season_start_year:
        return state.model_copy(update={"season_start_year": season_start_year})
    regressed = {
        team_id: ELO_MEAN + regression * (rating - ELO_MEAN)
        for team_id, rating in state.ratings.items()
    }
    return state.model_copy(update={"ratings": regressed, "season_start_year": season_start_year})


def home_win_probability(
    state: EloState,
    home_id: str,
    away_id: str,
    *,
    home_advantage: Decimal = ELO_HOME,
) -> Decimal:
    """Pregame home win probability. This does not change ratings."""

    difference = rating_of(state, home_id) + home_advantage - rating_of(state, away_id)
    return _expected(difference)


def update_ratings(
    state: EloState,
    home_id: str,
    away_id: str,
    *,
    home_won: bool,
    k: Decimal = ELO_K,
    home_advantage: Decimal = ELO_HOME,
) -> EloState:
    """Apply the result after the pregame probability has been stored."""

    expected = home_win_probability(state, home_id, away_id, home_advantage=home_advantage)
    actual = Decimal(1) if home_won else Decimal(0)
    delta = k * (actual - expected)
    ratings = dict(state.ratings)
    games = dict(state.games_played)
    ratings[home_id] = rating_of(state, home_id) + delta
    ratings[away_id] = rating_of(state, away_id) - delta
    games[home_id] = games.get(home_id, 0) + 1
    games[away_id] = games.get(away_id, 0) + 1
    return state.model_copy(update={"ratings": ratings, "games_played": games})


def snapshot(state: EloState, team_id: str) -> RatingSnapshot:
    return RatingSnapshot(
        team_id=team_id,
        rating=rating_of(state, team_id),
        games_played=state.games_played.get(team_id, 0),
        season_start_year=state.season_start_year or 0,
    )


def _expected(difference: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 28
        exponent = -difference / _SCALE
        denominator = Decimal(1) + Decimal(10) ** exponent
        probability = Decimal(1) / denominator
    return probability.quantize(Decimal("0.00000001"))
