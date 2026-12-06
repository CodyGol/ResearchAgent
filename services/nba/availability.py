"""Interface for validated player availability. This phase does not estimate player impact."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class PlayerAvailability(BaseModel):
    """A later phase may supply a validated snapshot. Missing means the team model must say so."""

    model_config = ConfigDict(extra="forbid")

    game_key: str
    status: Literal["missing", "validated", "uncertain"]
    validated_at: datetime | None = None


def availability_limitation(snapshot: PlayerAvailability | None) -> str | None:
    if snapshot is None or snapshot.status == "missing":
        return "availability_missing"
    if snapshot.status == "uncertain":
        return "availability_uncertain"
    return None
