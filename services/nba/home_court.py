"""Home-court diagnostics on the validation season only.

The locked 2026-27 test is not scored. Nothing here changes nba-elo-v1.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from services.nba.diagnostics import EloRow, period_map, replay_elo
from services.nba.elo import ELO_HOME, ELO_VERSION, EloState, home_win_probability
from services.nba.results import CompletedGame
from services.sports.scoring import binary_brier_score, binary_log_loss

EXPERIMENT_POINTS = (Decimal("0"), Decimal("50"), Decimal("75"), Decimal("100"), Decimal("150"))
TEAM_MIN_GAMES = 8


class HomeSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    home_points: str
    games: int
    brier: float
    log_loss: float
    mean_predicted: float
    observed: float
    beats_baseline_on_validation: bool
    promoted: bool = False


class RatingBand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    band: str
    games: int
    mean_rating_diff: float
    mean_predicted: float
    observed: float


class TeamPattern(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minimum_games: int
    teams: int
    overpredicted: int
    underpredicted: int


class HomeCourtStudy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_version: str = ELO_VERSION
    locked_test_used: bool = False
    promoted_version: str | None = None
    equal_strength_home_probability: float
    validation_games: int
    train_mean_predicted: float
    train_observed: float
    settings: list[HomeSetting]
    rating_bands: list[RatingBand]
    team_pattern: TeamPattern
    findings: list[str] = Field(default_factory=list)


def study_home_court(games: list[CompletedGame]) -> HomeCourtStudy:
    """Compare home-court settings on validation. The test period is never scored."""

    periods, _validation_starts, _test_starts = period_map(games)
    collected: list[tuple[Decimal, list[EloRow], list[EloRow]]] = []
    for points in EXPERIMENT_POINTS:
        rows, _starts = replay_elo(games, periods, home_advantage=points)
        validation = [row for row in rows if row.period == "validation"]
        if any(row.period == "test" for row in validation):
            raise RuntimeError("validation rows included the locked test")
        train_rows = [row for row in rows if row.period == "train"]
        collected.append((points, validation, train_rows))
    baseline_rows = next(validation for points, validation, _train in collected if points == ELO_HOME)
    train_rows = next(train for points, _validation, train in collected if points == ELO_HOME)
    baseline_summary = _setting(ELO_HOME, baseline_rows, None).model_copy(update={"beats_baseline_on_validation": False})
    scored = [
        baseline_summary if points == ELO_HOME else _setting(points, validation, baseline_summary)
        for points, validation, _train in collected
    ]
    pattern = _teams(baseline_rows)
    bands = _bands(baseline_rows)
    train_predicted, train_observed = _rate(train_rows)
    study = HomeCourtStudy(
        equal_strength_home_probability=float(home_win_probability(EloState(), "bos", "nyk")),
        validation_games=baseline_summary.games,
        train_mean_predicted=train_predicted,
        train_observed=train_observed,
        settings=scored,
        rating_bands=bands,
        team_pattern=pattern,
        findings=_findings(baseline_summary, scored, pattern, bands),
    )
    return study


def _setting(points: Decimal, rows: list[EloRow], baseline: HomeSetting | None) -> HomeSetting:
    predicted, observed, brier, log_loss = _metrics(rows)
    version = ELO_VERSION if points == ELO_HOME else f"nba-elo-home{points}-experiment"
    beats = False
    if baseline is not None and points != ELO_HOME and rows:
        beats = brier < baseline.brier and log_loss < baseline.log_loss and len(rows) == baseline.games
    return HomeSetting(
        version=version,
        home_points=format(points, "f"),
        games=len(rows),
        brier=brier,
        log_loss=log_loss,
        mean_predicted=predicted,
        observed=observed,
        beats_baseline_on_validation=beats,
        promoted=False,
    )


def _metrics(rows: list[EloRow]) -> tuple[float, float, float, float]:
    if not rows:
        return 0.0, 0.0, 0.0, 0.0
    brier = sum(float(binary_brier_score(row.probability, 1 if row.home_won else 0)) for row in rows) / len(rows)
    loss = sum(float(binary_log_loss(row.probability, 1 if row.home_won else 0)) for row in rows) / len(rows)
    predicted = sum(float(row.probability) for row in rows) / len(rows)
    observed = sum(1 for row in rows if row.home_won) / len(rows)
    return predicted, observed, brier, loss


def _rate(rows: list[EloRow]) -> tuple[float, float]:
    if not rows:
        return 0.0, 0.0
    return (
        sum(float(row.probability) for row in rows) / len(rows),
        sum(1 for row in rows if row.home_won) / len(rows),
    )


def _bands(rows: list[EloRow]) -> list[RatingBand]:
    grouped: dict[str, list[EloRow]] = defaultdict(list)
    for row in rows:
        grouped[_band(float(row.home_rating - row.away_rating))].append(row)
    bands: list[RatingBand] = []
    for name in ("below -150", "-150 to -50", "-50 to 50", "50 to 150", "above 150"):
        sample = grouped.get(name, [])
        if not sample:
            continue
        bands.append(
            RatingBand(
                band=name,
                games=len(sample),
                mean_rating_diff=sum(float(row.home_rating - row.away_rating) for row in sample) / len(sample),
                mean_predicted=sum(float(row.probability) for row in sample) / len(sample),
                observed=sum(1 for row in sample if row.home_won) / len(sample),
            )
        )
    return bands


def _band(diff: float) -> str:
    if diff < -150:
        return "below -150"
    if diff < -50:
        return "-150 to -50"
    if diff < 50:
        return "-50 to 50"
    if diff <= 150:
        return "50 to 150"
    return "above 150"


def _teams(rows: list[EloRow]) -> TeamPattern:
    grouped: dict[str, list[EloRow]] = defaultdict(list)
    for row in rows:
        grouped[row.home_id].append(row)
    over = 0
    under = 0
    used = 0
    for sample in grouped.values():
        if len(sample) < TEAM_MIN_GAMES:
            continue
        used += 1
        error = sum(float(row.probability) for row in sample) / len(sample) - sum(1 for row in sample if row.home_won) / len(sample)
        if error > 0:
            over += 1
        elif error < 0:
            under += 1
    return TeamPattern(minimum_games=TEAM_MIN_GAMES, teams=used, overpredicted=over, underpredicted=under)


def _findings(baseline: HomeSetting, settings: list[HomeSetting], pattern: TeamPattern, bands: list[RatingBand]) -> list[str]:
    gap = baseline.mean_predicted - baseline.observed
    lines = [
        f"On validation, nba-elo-v1 mean home probability is {baseline.mean_predicted:.3f} and the observed home-win rate is {baseline.observed:.3f}.",
        "The locked 2026-27 test was not scored and no home-court setting was promoted.",
        f"Equal ratings convert to {float(home_win_probability(EloState(), 'bos', 'nyk')):.3f} because the home term is {ELO_HOME} points on a 400-point scale.",
    ]
    winners = [item.version for item in settings if item.beats_baseline_on_validation]
    if winners:
        lines.append(
            "These validation-only settings beat nba-elo-v1 on both scores and stay unpromoted because the only later window is the locked test: "
            + ", ".join(winners)
            + "."
        )
    else:
        lines.append("No alternate home-court value beat nba-elo-v1 on both validation scores.")
    if pattern.teams:
        lines.append(
            f"{pattern.overpredicted} of {pattern.teams} teams with at least {pattern.minimum_games} validation home games were overpredicted."
        )
    near = next((band for band in bands if band.band == "-50 to 50"), None)
    if near is not None:
        lines.append(
            f"Games with a rating difference between -50 and 50: mean probability {near.mean_predicted:.3f}, observed {near.observed:.3f}, {near.games} games."
        )
    lines.append(f"The validation probability gap is {gap:.3f}. It is not treated as a constant to subtract from future predictions.")
    return lines
