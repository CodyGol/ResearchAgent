"""Ingestion reports. These models do not calculate probabilities."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from domain.sports import WeekScope
from services.sports.slate import SlateProjection

IngestionStatusName = Literal["succeeded", "partial", "failed"]
ReadStatusName = Literal["never", "succeeded", "partial", "failed"]


class Rejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str | None = None
    reason: str


class IngestionRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    provider: str
    status: IngestionStatusName
    started_at: datetime
    finished_at: datetime
    fetched_count: int = Field(..., ge=0)
    accepted_count: int = Field(..., ge=0)
    rejected_count: int = Field(..., ge=0)
    persisted_count: int = Field(..., ge=0)
    duplicate_count: int = Field(..., ge=0)
    error: str | None = None
    rejections: list[Rejection] = Field(default_factory=list)

    @property
    def counts_as_success(self) -> bool:
        """A run that stored or reconfirmed observations. A total rejection does not."""

        if self.status == "failed":
            return False
        if self.status == "succeeded":
            return True
        return self.persisted_count > 0 or self.duplicate_count > 0


class IngestionReport(BaseModel):
    """Operator-facing result of one ingest call."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    provider: str
    status: IngestionStatusName
    started_at: datetime
    finished_at: datetime
    fetched_count: int
    accepted_count: int
    rejected_count: int
    persisted_count: int
    duplicate_count: int
    error: str | None = None
    rejections: list[Rejection] = Field(default_factory=list)

    @classmethod
    def from_run(cls, run: IngestionRun) -> IngestionReport:
        return cls(
            run_id=run.run_id,
            provider=run.provider,
            status=run.status,
            started_at=run.started_at,
            finished_at=run.finished_at,
            fetched_count=run.fetched_count,
            accepted_count=run.accepted_count,
            rejected_count=run.rejected_count,
            persisted_count=run.persisted_count,
            duplicate_count=run.duplicate_count,
            error=run.error,
            rejections=list(run.rejections),
        )


class IngestionStatusView(BaseModel):
    """Separate from quote observation time. A failed attempt does not refresh prices."""

    model_config = ConfigDict(extra="forbid")

    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_status: ReadStatusName
    last_error: str | None
    ingestion_is_current: bool
    fetched_count: int = 0
    accepted_count: int = 0
    rejected_count: int = 0
    persisted_count: int = 0
    duplicate_count: int = 0


class StoredSlateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["persisted", "fixture"]
    ingestion: IngestionStatusView | None
    projection: SlateProjection
    scope: WeekScope | None = None
    sites: dict[str, str] = Field(default_factory=dict)
