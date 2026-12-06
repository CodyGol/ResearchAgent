"""L2 logistic regression for the home-win probability. Inputs are pregame features only."""

from __future__ import annotations

import math

import numpy as np

LOGIT_VERSION = "nba-logit-v1"
CALIBRATED_VERSION = "nba-logit-calibrated-v1"


def fit_logistic(
    rows: list[list[float]],
    outcomes: list[int],
    *,
    l2: float = 1.0,
    steps: int = 200,
    learning_rate: float = 0.1,
) -> list[float]:
    """Deterministic gradient descent. The intercept is not penalized."""

    if not rows or len(rows) != len(outcomes):
        raise ValueError("logistic fit requires one outcome per row")
    design = np.asarray(rows, dtype=np.float64)
    target = np.asarray(outcomes, dtype=np.float64)
    count, width = design.shape
    weights = np.zeros(width, dtype=np.float64)
    penalty = np.full(width, l2, dtype=np.float64)
    penalty[0] = 0.0
    for _ in range(steps):
        probability = 1.0 / (1.0 + np.exp(-np.clip(design @ weights, -30.0, 30.0)))
        gradient = (design.T @ (probability - target)) / count + penalty * weights
        weights -= learning_rate * gradient
    return [float(weight) for weight in weights]


def predict_probability(weights: list[float], row: list[float]) -> float:
    score = sum(weight * value for weight, value in zip(weights, row, strict=True))
    probability = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, score))))
    return min(0.999, max(0.001, probability))


def fit_platt(probabilities: list[float], outcomes: list[int]) -> tuple[float, float]:
    """Calibrate on an earlier chronological slice. Returns intercept and slope on the logit."""

    rows = [[1.0, _logit(probability)] for probability in probabilities]
    weights = fit_logistic(rows, outcomes, l2=0.1, steps=200, learning_rate=0.05)
    return weights[0], weights[1]


def apply_platt(intercept: float, slope: float, probability: float) -> float:
    score = intercept + slope * _logit(probability)
    calibrated = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, score))))
    return min(0.999, max(0.001, calibrated))


def _logit(probability: float) -> float:
    clipped = min(0.999, max(0.001, probability))
    return math.log(clipped / (1.0 - clipped))
