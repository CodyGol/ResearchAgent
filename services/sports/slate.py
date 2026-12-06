"""Project normalized events and raw quotes into a pregame slate.

Readiness stops at market_only. This module does not publish model probabilities.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from domain.sports import (
    READINESS_MESSAGES,
    AnalysisReadiness,
    EventStatus,
    MarketWarning,
    OddsQuote,
    RawOddsQuote,
    ReadinessReason,
    SportsEvent,
    ensure_utc,
)
from services.sports.odds import normalize_raw_quote
from services.sports.quality import (
    MarketAssessment,
    assess_quotes,
    market_group_key,
    open_to_latest_movement,
)

_NOT_SCHEDULED = frozenset(
    {EventStatus.POSTPONED, EventStatus.CANCELED, EventStatus.SUSPENDED}
)
_WINDOW_CLOSED = frozenset({EventStatus.IN_PROGRESS, EventStatus.FINAL})


class SlateRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    sport: str
    league: str
    home_name: str
    away_name: str
    start_time: datetime
    status: EventStatus
    analysis_readiness: AnalysisReadiness
    readiness_reason: ReadinessReason
    readiness_message: str
    warnings: list[MarketWarning]
    markets: list[MarketAssessment]


class SlateProjection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime
    max_age_seconds: int = Field(..., gt=0)
    rows: list[SlateRow]
    unmatched_quote_ids: list[str]


def build_slate_projection(
    events: list[SportsEvent] | tuple[SportsEvent, ...],
    raw_quotes: list[RawOddsQuote] | tuple[RawOddsQuote, ...],
    *,
    generated_at: datetime,
    max_age: timedelta,
) -> SlateProjection:
    """Build a slate from records the caller already holds. Does not fetch providers."""

    generated = ensure_utc(generated_at)
    if max_age <= timedelta(0):
        raise ValueError("max_age must be positive")
    quotes = [normalize_raw_quote(raw) for raw in raw_quotes]
    known_ids = {event.id for event in events}
    matched = [quote for quote in quotes if quote.event_id in known_ids]
    unmatched = [quote.id for quote in quotes if quote.event_id not in known_ids]
    assessments = _attach_movement(
        assess_quotes(matched, now=generated, max_age=max_age),
        matched,
        max_age=max_age,
    )
    by_event: dict[str, list[MarketAssessment]] = {event.id: [] for event in events}
    for assessment in assessments:
        by_event[assessment.event_id].append(assessment)

    rows = [
        _row(event, by_event[event.id])
        for event in sorted(events, key=lambda event: (event.start_time, event.id))
    ]
    return SlateProjection(
        generated_at=generated,
        max_age_seconds=int(max_age.total_seconds()),
        rows=rows,
        unmatched_quote_ids=sorted(unmatched),
    )


def _attach_movement(
    assessments: list[MarketAssessment],
    quotes: list[OddsQuote],
    *,
    max_age: timedelta,
) -> list[MarketAssessment]:
    grouped: dict[tuple[str, str, str, str, str | None], list[OddsQuote]] = defaultdict(list)
    for quote in quotes:
        grouped[market_group_key(quote)].append(quote)
    attached: list[MarketAssessment] = []
    for assessment in assessments:
        key = (
            assessment.event_id,
            assessment.market_type.value,
            assessment.bookmaker,
            assessment.provider,
            assessment.line_key,
        )
        movement = open_to_latest_movement(grouped.get(key, []), max_age=max_age)
        attached.append(assessment.model_copy(update={"movement": movement}))
    return attached


def _row(event: SportsEvent, markets: list[MarketAssessment]) -> SlateRow:
    reason, warnings = _readiness(event, markets)
    return SlateRow(
        event_id=event.id,
        sport=event.sport.value,
        league=event.league,
        home_name=event.home.name,
        away_name=event.away.name,
        start_time=event.start_time,
        status=event.status,
        analysis_readiness=(
            AnalysisReadiness.MARKET_ONLY
            if reason == ReadinessReason.MARKET_ONLY
            else AnalysisReadiness.INSUFFICIENT
        ),
        readiness_reason=reason,
        readiness_message=READINESS_MESSAGES[reason],
        warnings=warnings,
        markets=markets,
    )


def _readiness(
    event: SportsEvent,
    markets: list[MarketAssessment],
) -> tuple[ReadinessReason, list[MarketWarning]]:
    if event.status in _NOT_SCHEDULED:
        return ReadinessReason.EVENT_NOT_SCHEDULED, [MarketWarning.EVENT_NOT_SCHEDULED]
    if event.status in _WINDOW_CLOSED:
        return ReadinessReason.PREGAME_WINDOW_CLOSED, [MarketWarning.PREGAME_WINDOW_CLOSED]
    if not markets:
        return ReadinessReason.NO_MARKET_DATA, [MarketWarning.NO_MARKET_DATA]

    warnings: list[MarketWarning] = []
    for market in markets:
        for warning in market.warnings:
            if warning not in warnings:
                warnings.append(warning)

    if any(market.prices_are_current for market in markets):
        return ReadinessReason.MARKET_ONLY, warnings
    if any(market.status.value == "stale" for market in markets):
        if MarketWarning.STALE not in warnings:
            warnings.append(MarketWarning.STALE)
        return ReadinessReason.STALE_PRICES, warnings
    return ReadinessReason.NO_COMPLETE_MARKET, warnings
