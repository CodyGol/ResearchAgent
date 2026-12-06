"""Chronological Elo diagnostics. The test period does not choose the model."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from services.nba.elo import (
    ELO_HOME,
    ELO_K,
    ELO_MEAN,
    ELO_REGRESSION,
    ELO_VERSION,
    EloState,
    begin_season,
    home_win_probability,
    rating_of,
    update_ratings,
)
from services.nba.evaluate import MIN_TEAM_GAMES
from services.nba.logistic import apply_platt, fit_platt
from services.nba.results import CompletedGame
from services.sports.scoring import binary_brier_score, binary_log_loss

TRAIN_FRACTION = 0.60
ISOTONIC_MIN_GAMES = 500
_CLIP = 0.001
_Z = 1.96


@dataclass(frozen=True)
class EloRow:
    canonical_key: str
    season_start_year: int
    league_date: date
    home_id: str
    away_id: str
    home_rating: Decimal
    away_rating: Decimal
    home_won: bool
    probability: Decimal
    home_prior: int
    away_prior: int
    home_season_games: int
    away_season_games: int
    period: str


class PeriodScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: str
    method: str
    games: int
    brier: float | None = None
    brier_low: float | None = None
    brier_high: float | None = None
    log_loss: float | None = None
    mean_predicted: float | None = None
    observed: float | None = None
    observed_low: float | None = None
    observed_high: float | None = None


class ProbabilityBucket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: str
    method: str
    bucket: str
    games: int
    mean_predicted: float | None = None
    observed: float | None = None
    calibration_error: float | None = None
    observed_low: float | None = None
    observed_high: float | None = None
    mean_inside_interval: bool | None = None


class SliceScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: str
    slice_name: str
    games: int
    brier: float | None = None
    mean_predicted: float | None = None
    observed: float | None = None
    observed_low: float | None = None
    observed_high: float | None = None


class VariantScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    games: int
    brier: float | None = None
    log_loss: float | None = None
    beats_baseline: bool
    sent_to_test: bool = False


class CalibrationAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str
    attempted: bool
    reason: str
    validation: PeriodScore | None = None
    beats_baseline: bool = False
    sent_to_test: bool = False


class SeasonStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    season_start_year: int
    teams: int
    rating_mean: float
    rating_std: float


class ChampionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str
    production_model: str
    calibration_selected_on_validation: str | None = None
    survived_untouched_test: bool
    reason: str


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    train_games: int
    validation_games: int
    test_games: int
    validation_starts: date | None
    test_starts: date | None
    equal_strength_home_probability: float
    season_starts: list[SeasonStart]
    baseline: list[PeriodScore]
    buckets: list[ProbabilityBucket]
    slices: list[SliceScore]
    variants: list[VariantScore]
    calibration: list[CalibrationAttempt]
    test_confirmation: PeriodScore | None = None
    champion: ChampionDecision
    findings: list[str] = Field(default_factory=list)
    market_inputs: list[str] = Field(default_factory=list)


def replay_elo(
    games: list[CompletedGame],
    periods: dict[str, str],
    *,
    k: Decimal = ELO_K,
    home_advantage: Decimal = ELO_HOME,
    regression: Decimal = ELO_REGRESSION,
    min_games: int = MIN_TEAM_GAMES,
) -> tuple[list[EloRow], list[SeasonStart]]:
    """Pregame probabilities. A result updates the rating only after the row is recorded."""

    state = EloState()
    season_games: dict[str, int] = {}
    active_season: int | None = None
    rows: list[EloRow] = []
    starts: list[SeasonStart] = []
    for game in sorted(games, key=lambda item: (item.start_time, item.source_key)):
        state = begin_season(state, game.season_start_year, regression=regression)
        if active_season != game.season_start_year:
            active_season = game.season_start_year
            season_games = {}
            starts.append(_season_start(state, game.season_start_year))
        home_prior = state.games_played.get(game.home_id, 0)
        away_prior = state.games_played.get(game.away_id, 0)
        period = periods.get(game.canonical_key)
        if period is not None and home_prior >= min_games and away_prior >= min_games:
            rows.append(
                EloRow(
                    canonical_key=game.canonical_key,
                    season_start_year=game.season_start_year,
                    league_date=game.league_date,
                    home_id=game.home_id,
                    away_id=game.away_id,
                    home_rating=rating_of(state, game.home_id),
                    away_rating=rating_of(state, game.away_id),
                    home_won=game.home_won,
                    probability=home_win_probability(state, game.home_id, game.away_id, home_advantage=home_advantage),
                    home_prior=home_prior,
                    away_prior=away_prior,
                    home_season_games=season_games.get(game.home_id, 0),
                    away_season_games=season_games.get(game.away_id, 0),
                    period=period,
                )
            )
        state = update_ratings(state, game.home_id, game.away_id, home_won=game.home_won, k=k, home_advantage=home_advantage)
        season_games[game.home_id] = season_games.get(game.home_id, 0) + 1
        season_games[game.away_id] = season_games.get(game.away_id, 0) + 1
    return rows, starts


def period_map(games: list[CompletedGame]) -> tuple[dict[str, str], date | None, date | None]:
    """First 60 percent of the 2025 season trains. The rest of 2025 validates. 2026 is untouched."""

    ordered = sorted(games, key=lambda game: (game.start_time, game.source_key))
    prior = [game for game in ordered if game.season_start_year == 2025]
    later = [game for game in ordered if game.season_start_year == 2026]
    cut = int(len(prior) * TRAIN_FRACTION)
    periods = {game.canonical_key: "train" for game in prior[:cut]}
    periods.update({game.canonical_key: "validation" for game in prior[cut:]})
    periods.update({game.canonical_key: "test" for game in later})
    validation_starts = prior[cut].league_date if cut < len(prior) else None
    test_starts = later[0].league_date if later else None
    return periods, validation_starts, test_starts


def build_validation_report(games: list[CompletedGame]) -> ValidationReport:
    periods, validation_starts, test_starts = period_map(games)
    baseline_rows, starts = replay_elo(games, periods)
    by_period = _group(baseline_rows)
    baseline_scores = [_score(period, "elo", by_period.get(period, [])) for period in ("train", "validation", "test")]
    buckets = []
    for period in ("validation", "test"):
        buckets.extend(_buckets(period, "elo", by_period.get(period, [])))
    slices = []
    for period in ("validation", "test"):
        slices.extend(_slices(period, by_period.get(period, [])))
    variants = _variants(games, periods, baseline_scores[1])
    attempts, selected = _calibration(by_period.get("train", []), by_period.get("validation", []), baseline_scores[1])
    confirmation = None
    survived = False
    if selected is None:
        champion = ChampionDecision(
            model_id=ELO_VERSION,
            production_model=ELO_VERSION,
            calibration_selected_on_validation=None,
            survived_untouched_test=False,
            reason="No calibration beat raw Elo on both validation Brier score and validation log loss.",
        )
    else:
        transformed = _apply(by_period.get("test", []), selected, _fitted(by_period.get("train", [])))
        confirmation = _score("test", selected, transformed)
        survived = _beats(confirmation, baseline_scores[2])
        for attempt in attempts:
            if attempt.method == selected:
                attempt.sent_to_test = True
        if survived:
            champion = ChampionDecision(
                model_id=f"{ELO_VERSION}+{selected}",
                production_model=ELO_VERSION,
                calibration_selected_on_validation=selected,
                survived_untouched_test=True,
                reason="The validation choice also had lower test Brier score and lower test log loss than raw Elo.",
            )
        else:
            champion = ChampionDecision(
                model_id=ELO_VERSION,
                production_model=ELO_VERSION,
                calibration_selected_on_validation=selected,
                survived_untouched_test=False,
                reason="The validation choice did not improve both scores on the untouched 2026-27 test. Raw Elo stays the champion.",
            )
    report = ValidationReport(
        train_games=len(by_period.get("train", [])),
        validation_games=len(by_period.get("validation", [])),
        test_games=len(by_period.get("test", [])),
        validation_starts=validation_starts,
        test_starts=test_starts,
        equal_strength_home_probability=float(home_win_probability(EloState(), "bos", "nyk")),
        season_starts=starts,
        baseline=baseline_scores,
        buckets=buckets,
        slices=slices,
        variants=variants,
        calibration=attempts,
        test_confirmation=confirmation,
        champion=champion,
        market_inputs=[],
        findings=_findings(baseline_scores, buckets, starts, variants),
    )
    return report


def _variants(games: list[CompletedGame], periods: dict[str, str], baseline: PeriodScore) -> list[VariantScore]:
    """One change at a time, scored on validation only. None of these settings are sent to the test."""

    specs: list[tuple[str, dict[str, Decimal | int]]] = [
        ("k_10", {"k": Decimal("10")}),
        ("k_40", {"k": Decimal("40")}),
        ("home_50", {"home_advantage": Decimal("50")}),
        ("home_150", {"home_advantage": Decimal("150")}),
        ("regression_0.60", {"regression": Decimal("0.60")}),
        ("regression_1.00", {"regression": Decimal("1.00")}),
    ]
    scored: list[VariantScore] = []
    for name, kwargs in specs:
        rows, _starts = replay_elo(games, periods, **kwargs)
        validation = [row for row in rows if row.period == "validation"]
        summary = _score("validation", name, validation)
        scored.append(
            VariantScore(
                name=name,
                games=summary.games,
                brier=summary.brier,
                log_loss=summary.log_loss,
                beats_baseline=_beats(summary, baseline),
                sent_to_test=False,
            )
        )
    for name, minimum in (("min_games_5", 5), ("min_games_20", 20)):
        rows, _starts = replay_elo(games, periods, min_games=minimum)
        summary = _score("validation", name, [row for row in rows if row.period == "validation"])
        scored.append(
            VariantScore(
                name=name,
                games=summary.games,
                brier=summary.brier,
                log_loss=summary.log_loss,
                beats_baseline=False,
                sent_to_test=False,
            )
        )
    return scored


def _calibration(
    train: list[EloRow],
    validation: list[EloRow],
    baseline: PeriodScore,
) -> tuple[list[CalibrationAttempt], str | None]:
    fitted = _fitted(train)
    attempts: list[CalibrationAttempt] = []
    winner: str | None = None
    winner_brier: float | None = None
    winner_loss: float | None = None
    for method, reason, allowed in (
        ("shrink_0.25", "Shrink one quarter of the way toward the training home-win rate.", True),
        ("shrink_0.50", "Shrink halfway toward the training home-win rate.", True),
        ("platt", "Platt coefficients are fit on training predictions only.", True),
        (
            "isotonic",
            f"Isotonic regression requires at least {ISOTONIC_MIN_GAMES} training predictions.",
            len(train) >= ISOTONIC_MIN_GAMES,
        ),
    ):
        if not allowed or fitted is None:
            attempts.append(CalibrationAttempt(method=method, attempted=False, reason=reason))
            continue
        summary = _score("validation", method, _apply(validation, method, fitted))
        beats = _beats(summary, baseline)
        attempts.append(
            CalibrationAttempt(method=method, attempted=True, reason=reason, validation=summary, beats_baseline=beats)
        )
        if not beats or summary.brier is None or summary.log_loss is None:
            continue
        better = winner is None or summary.brier < winner_brier or (summary.brier == winner_brier and summary.log_loss < winner_loss)
        if better:
            winner = method
            winner_brier = summary.brier
            winner_loss = summary.log_loss
    return attempts, winner


def _fitted(train: list[EloRow]) -> dict[str, object] | None:
    if len(train) < 8:
        return None
    probabilities = [float(row.probability) for row in train]
    outcomes = [1 if row.home_won else 0 for row in train]
    rate = (sum(outcomes) + 1) / (len(outcomes) + 2)
    intercept, slope = fit_platt(probabilities, outcomes)
    blocks = _fit_isotonic(list(zip(probabilities, outcomes, strict=True))) if len(train) >= ISOTONIC_MIN_GAMES else None
    return {"rate": rate, "platt": (intercept, slope), "isotonic": blocks}


def _apply(rows: list[EloRow], method: str, fitted: dict[str, object]) -> list[EloRow]:
    applied: list[EloRow] = []
    for row in rows:
        probability = _transform(float(row.probability), method, fitted)
        applied.append(
            EloRow(
                canonical_key=row.canonical_key,
                season_start_year=row.season_start_year,
                league_date=row.league_date,
                home_id=row.home_id,
                away_id=row.away_id,
                home_rating=row.home_rating,
                away_rating=row.away_rating,
                home_won=row.home_won,
                probability=Decimal(str(probability)),
                home_prior=row.home_prior,
                away_prior=row.away_prior,
                home_season_games=row.home_season_games,
                away_season_games=row.away_season_games,
                period=row.period,
            )
        )
    return applied


def _transform(probability: float, method: str, fitted: dict[str, object]) -> float:
    rate = float(fitted["rate"])
    if method == "shrink_0.25":
        value = 0.75 * probability + 0.25 * rate
    elif method == "shrink_0.50":
        value = 0.50 * probability + 0.50 * rate
    elif method == "platt":
        intercept, slope = fitted["platt"]
        value = apply_platt(float(intercept), float(slope), probability)
    elif method == "isotonic":
        blocks = fitted["isotonic"]
        value = probability if not isinstance(blocks, list) else _apply_isotonic(blocks, probability)
    else:
        value = probability
    return min(1.0 - _CLIP, max(_CLIP, value))


def _fit_isotonic(pairs: list[tuple[float, int]]) -> list[tuple[float, float]]:
    ordered = sorted(pairs, key=lambda item: (item[0], item[1]))
    blocks: list[list[float]] = []
    for probability, outcome in ordered:
        blocks.append([float(outcome), 1.0, probability])
        while len(blocks) >= 2 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1] + 1e-15:
            total, count, _edge = blocks.pop()
            blocks[-1][0] += total
            blocks[-1][1] += count
            blocks[-1][2] = probability
    return [(block[2], block[0] / block[1]) for block in blocks]


def _apply_isotonic(blocks: list[tuple[float, float]], probability: float) -> float:
    for edge, value in blocks:
        if probability <= edge:
            return value
    return blocks[-1][1]


def _findings(
    scores: list[PeriodScore],
    buckets: list[ProbabilityBucket],
    starts: list[SeasonStart],
    variants: list[VariantScore],
) -> list[str]:
    by_period = {score.period: score for score in scores}
    validation = by_period.get("validation")
    test = by_period.get("test")
    lines = [
        "Elo settings other than nba-elo-v1 were scored on validation only and were not applied to the 2026-27 test.",
        "Market prices are not inputs.",
    ]
    if validation is not None and test is not None and validation.brier is not None and test.brier is not None:
        lines.append(
            f"Validation Brier is {validation.brier:.4f} on {validation.games} games. "
            f"The untouched 2026-27 test Brier is {test.brier:.4f} on {test.games} games."
        )
    if test is not None and test.mean_predicted is not None and test.observed is not None:
        lines.append(
            f"On the test, mean home probability is {test.mean_predicted:.3f} and the observed home-win rate is {test.observed:.3f}."
        )
        if test.observed_high is not None and test.mean_predicted > test.observed_high:
            lines.append("The test mean probability sits above the 95 percent interval for the observed home-win rate.")
    weak = [
        bucket
        for bucket in buckets
        if bucket.period == "test" and bucket.bucket == "0.4-0.5" and bucket.games > 0
    ]
    if weak:
        bucket = weak[0]
        lines.append(
            f"Test bucket 0.4-0.5 has {bucket.games} games, mean probability {bucket.mean_predicted:.3f}, "
            f"observed rate {bucket.observed:.3f}, calibration error {bucket.calibration_error:.3f}."
        )
    if starts:
        opening = ", ".join(f"{item.season_start_year} std {item.rating_std:.1f}" for item in starts)
        lines.append(f"Rating spread at each season's first game: {opening}. The 2025 season starts from {ELO_MEAN}.")
    beaten = [item.name for item in variants if item.beats_baseline]
    if beaten:
        lines.append(
            "These validation-only settings beat raw Elo on both validation scores and were still not sent to the test: "
            + ", ".join(beaten)
            + "."
        )
    else:
        lines.append("No one-at-a-time Elo setting beat raw Elo on both validation scores.")
    unchanged = [
        item.name
        for item in variants
        if item.name.startswith(("regression_", "min_games_")) and item.brier is not None and validation is not None and validation.brier is not None and abs(item.brier - validation.brier) < 1e-12
    ]
    if unchanged:
        lines.append(
            "Season regression and the minimum-history cuts do not change validation scores. "
            "Validation ends before the 2026-27 season, and every team in that window already has a long record."
        )
    if validation is not None and any(
        item.name.startswith("min_games_") and item.games != validation.games for item in variants
    ):
        lines.append("A minimum-history cut that scores a different validation sample cannot replace the baseline.")
    return lines


def _group(rows: list[EloRow]) -> dict[str, list[EloRow]]:
    grouped: dict[str, list[EloRow]] = {}
    for row in rows:
        grouped.setdefault(row.period, []).append(row)
    return grouped


def _score(period: str, method: str, rows: list[EloRow]) -> PeriodScore:
    if not rows:
        return PeriodScore(period=period, method=method, games=0)
    briers = [float(binary_brier_score(row.probability, 1 if row.home_won else 0)) for row in rows]
    losses = [float(binary_log_loss(row.probability, 1 if row.home_won else 0)) for row in rows]
    wins = sum(1 for row in rows if row.home_won)
    mean_brier = sum(briers) / len(briers)
    low, high = _mean_interval(briers)
    observed_low, observed_high = _wilson(wins, len(rows))
    return PeriodScore(
        period=period,
        method=method,
        games=len(rows),
        brier=mean_brier,
        brier_low=low,
        brier_high=high,
        log_loss=sum(losses) / len(losses),
        mean_predicted=sum(float(row.probability) for row in rows) / len(rows),
        observed=wins / len(rows),
        observed_low=observed_low,
        observed_high=observed_high,
    )


def _buckets(period: str, method: str, rows: list[EloRow]) -> list[ProbabilityBucket]:
    grouped: dict[str, list[EloRow]] = {}
    for row in rows:
        grouped.setdefault(_bucket(row.probability), []).append(row)
    buckets: list[ProbabilityBucket] = []
    for name in sorted(grouped):
        sample = grouped[name]
        wins = sum(1 for row in sample if row.home_won)
        mean_predicted = sum(float(row.probability) for row in sample) / len(sample)
        observed = wins / len(sample)
        low, high = _wilson(wins, len(sample))
        buckets.append(
            ProbabilityBucket(
                period=period,
                method=method,
                bucket=name,
                games=len(sample),
                mean_predicted=mean_predicted,
                observed=observed,
                calibration_error=mean_predicted - observed,
                observed_low=low,
                observed_high=high,
                mean_inside_interval=low <= mean_predicted <= high,
            )
        )
    return buckets


def _slices(period: str, rows: list[EloRow]) -> list[SliceScore]:
    groups: dict[str, list[EloRow]] = {}
    for row in rows:
        favorite = "home_favorite" if row.probability >= Decimal("0.5") else "home_underdog"
        groups.setdefault(favorite, []).append(row)
        limited = min(row.home_prior, row.away_prior) < 20
        groups.setdefault("limited_history" if limited else "established_history", []).append(row)
        early = row.home_season_games < 20 and row.away_season_games < 20
        groups.setdefault("early_season" if early else "later_season", []).append(row)
        groups.setdefault(_bucket(row.probability), []).append(row)
    slices: list[SliceScore] = []
    for name in sorted(groups):
        sample = groups[name]
        summary = _score(period, name, sample)
        slices.append(
            SliceScore(
                period=period,
                slice_name=name,
                games=summary.games,
                brier=summary.brier,
                mean_predicted=summary.mean_predicted,
                observed=summary.observed,
                observed_low=summary.observed_low,
                observed_high=summary.observed_high,
            )
        )
    return slices


def _beats(candidate: PeriodScore, baseline: PeriodScore) -> bool:
    if candidate.brier is None or candidate.log_loss is None or baseline.brier is None or baseline.log_loss is None:
        return False
    if candidate.games != baseline.games or candidate.games == 0:
        return False
    return candidate.brier < baseline.brier and candidate.log_loss < baseline.log_loss


def _season_start(state: EloState, season_start_year: int) -> SeasonStart:
    ratings = [float(rating_of(state, team_id)) for team_id in state.ratings]
    if not ratings:
        return SeasonStart(season_start_year=season_start_year, teams=0, rating_mean=float(ELO_MEAN), rating_std=0.0)
    mean = sum(ratings) / len(ratings)
    variance = sum((rating - mean) ** 2 for rating in ratings) / len(ratings)
    return SeasonStart(
        season_start_year=season_start_year,
        teams=len(ratings),
        rating_mean=mean,
        rating_std=math.sqrt(variance),
    )


def _bucket(probability: Decimal) -> str:
    lower = min(int(float(probability) * 10), 9) / 10
    return f"{lower:.1f}-{lower + 0.1:.1f}"


def _wilson(wins: int, games: int) -> tuple[float, float]:
    if games == 0:
        return 0.0, 0.0
    proportion = wins / games
    z2 = _Z * _Z
    denominator = 1.0 + z2 / games
    center = (proportion + z2 / (2.0 * games)) / denominator
    half = _Z * math.sqrt((proportion * (1.0 - proportion) + z2 / (4.0 * games)) / games) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def _mean_interval(values: list[float]) -> tuple[float, float]:
    mean = sum(values) / len(values)
    if len(values) < 2:
        return mean, mean
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    half = _Z * math.sqrt(variance / len(values))
    return mean - half, mean + half
