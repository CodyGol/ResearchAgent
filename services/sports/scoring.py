"""Proper scoring rules for probabilistic forecasts.

These functions grade a probability against an outcome. They do not produce
a probability. Empty samples raise rather than returning a placeholder score.
"""

from __future__ import annotations

from decimal import Decimal

from domain.sports import ProbabilisticForecast, SportsDataError, SportsEvent
from services.sports.odds import PROBABILITY_SUM_TOLERANCE


def binary_brier_score(probability: Decimal, outcome: int) -> Decimal:
    """Squared error of one binary forecast. Outcome is 1 if the selection happened."""

    _require_probability(probability)
    if outcome not in (0, 1):
        raise SportsDataError("outcome must be 0 or 1")
    error = probability - Decimal(outcome)
    return error * error


def binary_log_loss(probability: Decimal, outcome: int) -> Decimal:
    """Natural-log loss of one binary forecast. Lower is better."""

    _require_probability(probability)
    if outcome not in (0, 1):
        raise SportsDataError("outcome must be 0 or 1")
    if outcome == 1:
        return -probability.ln()
    return -((Decimal(1) - probability).ln())


def multiclass_brier_score(probabilities: list[Decimal] | tuple[Decimal, ...], outcome_index: int) -> Decimal:
    """Sum of squared errors across mutually exclusive outcomes for one forecast."""

    if len(probabilities) < 2:
        raise SportsDataError("multiclass score requires at least two outcomes")
    if outcome_index < 0 or outcome_index >= len(probabilities):
        raise SportsDataError("outcome_index is outside the probability vector")
    total = Decimal(0)
    for probability in probabilities:
        _require_probability(probability)
        total += probability
    if abs(total - Decimal(1)) > PROBABILITY_SUM_TOLERANCE:
        raise SportsDataError("multiclass probabilities must sum to 1")
    score = Decimal(0)
    for index, probability in enumerate(probabilities):
        observed = Decimal(1) if index == outcome_index else Decimal(0)
        error = probability - observed
        score += error * error
    return score


def mean_score(scores: list[Decimal] | tuple[Decimal, ...]) -> Decimal:
    if not scores:
        raise SportsDataError("cannot average an empty score list")
    return sum(scores, Decimal(0)) / Decimal(len(scores))


def forecast_binds_to_event(forecast: ProbabilisticForecast, event: SportsEvent) -> None:
    """Refuse to grade or display a forecast against a different event or kickoff.

    A postponed event keeps its id and gets a new start time. The old forecast
    stays archived and does not bind to the new start. Issue a new forecast.
    """

    if forecast.event_id != event.id:
        raise SportsDataError("forecast event_id does not match the event")
    if forecast.event_start_time != event.start_time:
        raise SportsDataError(
            "forecast start time does not match the event; do not retarget a forecast after a postponement"
        )
    if forecast.issued_at >= event.start_time:
        raise SportsDataError("forecast was not issued before the event start")


def _require_probability(probability: Decimal) -> None:
    if probability <= 0 or probability >= 1:
        raise SportsDataError("probability must be strictly between 0 and 1")
