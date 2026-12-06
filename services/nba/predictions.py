"""Immutable independent predictions and the ratings used to reproduce them."""

from __future__ import annotations

import hashlib
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from domain.sports import ensure_utc
from services.sports.odds import PROBABILITY_SUM_TOLERANCE


class IndependentPrediction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    canonical_game_id: str
    predicted_at: datetime
    model_id: str
    model_version: str
    feature_version: str
    data_cutoff: datetime | None
    home_win_probability: Decimal | None
    away_win_probability: Decimal | None
    uncertainty: str
    limitations: list[str] = Field(default_factory=list)
    feature_snapshot: dict[str, object] = Field(default_factory=dict)
    status: Literal["issued", "abstained"]

    @model_validator(mode="after")
    def probabilities_match_status(self) -> IndependentPrediction:
        issued = self.status == "issued"
        present = self.home_win_probability is not None and self.away_win_probability is not None
        if issued != present:
            raise ValueError("issued predictions require both probabilities, and abstentions have neither")
        if present:
            total = self.home_win_probability + self.away_win_probability
            if abs(total - Decimal(1)) > PROBABILITY_SUM_TOLERANCE:
                raise ValueError("home and away probabilities must sum to 1")
        return self


class PredictionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persisted: int = 0
    duplicates: int = 0
    conflicts: int = 0


def prediction_id(canonical_game_id: str, model_id: str, model_version: str, feature_version: str) -> str:
    identity = "|".join((canonical_game_id, model_id, model_version, feature_version))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


class MemoryPredictionStore:
    """Insert-only store. A second write with the same id does not replace the first row."""

    def __init__(self) -> None:
        self.predictions: dict[str, IndependentPrediction] = {}
        self.ratings: list[dict[str, object]] = []

    def insert(self, prediction: IndependentPrediction) -> PredictionWrite:
        existing = self.predictions.get(prediction.id)
        if existing is None:
            self.predictions[prediction.id] = prediction
            return PredictionWrite(persisted=1)
        if existing.model_dump(mode="json") == prediction.model_dump(mode="json"):
            return PredictionWrite(duplicates=1)
        return PredictionWrite(conflicts=1)

    def insert_rating(self, row: dict[str, object]) -> PredictionWrite:
        key = (row["team_id"], row["as_of_game_id"], row["model_version"])
        for current in self.ratings:
            if (current["team_id"], current["as_of_game_id"], current["model_version"]) == key:
                return PredictionWrite(duplicates=1)
        self.ratings.append(dict(row))
        return PredictionWrite(persisted=1)


def issued_prediction(
    *,
    canonical_game_id: str,
    predicted_at: datetime,
    model_id: str,
    model_version: str,
    feature_version: str,
    data_cutoff: datetime | None,
    home_win_probability: Decimal,
    uncertainty: str,
    limitations: list[str],
    feature_snapshot: dict[str, object],
) -> IndependentPrediction:
    away = (Decimal(1) - home_win_probability).quantize(Decimal("0.00000001"))
    home = home_win_probability.quantize(Decimal("0.00000001"))
    return IndependentPrediction(
        id=prediction_id(canonical_game_id, model_id, model_version, feature_version),
        canonical_game_id=canonical_game_id,
        predicted_at=ensure_utc(predicted_at),
        model_id=model_id,
        model_version=model_version,
        feature_version=feature_version,
        data_cutoff=None if data_cutoff is None else ensure_utc(data_cutoff),
        home_win_probability=home,
        away_win_probability=away,
        uncertainty=uncertainty,
        limitations=limitations,
        feature_snapshot=feature_snapshot,
        status="issued",
    )


def abstained_prediction(
    *,
    canonical_game_id: str,
    predicted_at: datetime,
    model_id: str,
    model_version: str,
    feature_version: str,
    data_cutoff: datetime | None,
    uncertainty: str,
    limitations: list[str],
    feature_snapshot: dict[str, object],
) -> IndependentPrediction:
    return IndependentPrediction(
        id=prediction_id(canonical_game_id, model_id, model_version, feature_version),
        canonical_game_id=canonical_game_id,
        predicted_at=ensure_utc(predicted_at),
        model_id=model_id,
        model_version=model_version,
        feature_version=feature_version,
        data_cutoff=None if data_cutoff is None else ensure_utc(data_cutoff),
        home_win_probability=None,
        away_win_probability=None,
        uncertainty=uncertainty,
        limitations=limitations,
        feature_snapshot=feature_snapshot,
        status="abstained",
    )
