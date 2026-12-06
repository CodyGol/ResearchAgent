"""Normalized sports entities for pregame market intelligence.

Raw provider payloads stay outside these models. OddsQuote is the normalized
price record: decimal_odds must be the exact parse of source_price, which
services.sports.odds.normalize_raw_quote enforces.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


class SportsDataError(ValueError):
    """Fatal sports-data contract error.

    The input is invalid. Retrying the same payload will fail the same way.
    """


def parse_exact_decimal(value: object) -> Decimal:
    """Accept integers and decimal strings. Reject JSON floats."""

    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, bool) or isinstance(value, float):
        raise ValueError("numeric values must be strings or integers, not floats")
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        try:
            result = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("invalid decimal string") from exc
    else:
        raise ValueError("invalid decimal")
    if not result.is_finite():
        raise ValueError("decimal must be finite")
    return result


ExactDecimal = Annotated[Decimal, BeforeValidator(parse_exact_decimal)]

_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_SLUG = re.compile(r"[a-z][a-z0-9_]{1,63}")


def _token(value: str) -> str:
    if not _TOKEN.fullmatch(value):
        raise ValueError("must be a 1-80 character token without whitespace")
    return value


def _slug(value: str) -> str:
    slug = value.strip().lower()
    if not _SLUG.fullmatch(slug):
        raise ValueError("must be a lowercase slug")
    return slug


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


class Sport(str, Enum):
    SOCCER = "soccer"
    NFL = "nfl"
    NBA = "nba"


class SeasonType(str, Enum):
    PRESEASON = "preseason"
    REGULAR = "regular"
    POSTSEASON = "postseason"


class WeekScope(BaseModel):
    """Sport, season, and week together. A bare week number is not a scope."""

    model_config = ConfigDict(extra="forbid")

    sport: Sport
    season_year: int = Field(..., ge=1990, le=2100)
    season_type: SeasonType
    week: int = Field(..., ge=1, le=22)
    label: str = Field(..., min_length=1, max_length=80)
    bye_teams: list[str] = Field(default_factory=list)
    schedule_source: str = Field(..., min_length=1, max_length=600)
    schedule_retrieved_at: AwareDatetime
    odds_status: str = Field(..., min_length=1, max_length=240)

    @field_validator("schedule_retrieved_at")
    @classmethod
    def retrieved_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class EventStatus(str, Enum):
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    FINAL = "final"
    POSTPONED = "postponed"
    CANCELED = "canceled"
    SUSPENDED = "suspended"


class MarketType(str, Enum):
    MONEYLINE = "moneyline"
    MATCH_RESULT = "match_result"
    SPREAD = "spread"
    TOTAL = "total"
    ASIAN_HANDICAP = "asian_handicap"


class SelectionSide(str, Enum):
    HOME = "home"
    AWAY = "away"
    DRAW = "draw"
    OVER = "over"
    UNDER = "under"


class OddsFormat(str, Enum):
    DECIMAL = "decimal"
    AMERICAN = "american"
    FRACTIONAL = "fractional"


class AnalysisReadiness(str, Enum):
    INSUFFICIENT = "insufficient"
    MARKET_ONLY = "market_only"


class ReadinessReason(str, Enum):
    EVENT_NOT_SCHEDULED = "event_not_scheduled"
    PREGAME_WINDOW_CLOSED = "pregame_window_closed"
    NO_MARKET_DATA = "no_market_data"
    STALE_PRICES = "stale_prices"
    NO_COMPLETE_MARKET = "no_complete_market"
    MARKET_ONLY = "market_only"


class MarketQuoteStatus(str, Enum):
    OK = "ok"
    INCOMPLETE = "incomplete"
    STALE = "stale"
    UNDERROUND = "underround"
    CONFLICTING_PRICES = "conflicting_prices"
    INVALID_LINE = "invalid_line"
    CLOCK_SKEW = "clock_skew"


class MarketWarning(str, Enum):
    STALE = "stale"
    INCOMPLETE = "incomplete"
    UNDERROUND = "underround"
    CONFLICTING_PRICES = "conflicting_prices"
    INVALID_LINE = "invalid_line"
    CLOCK_SKEW = "clock_skew"
    SPLIT_LINE = "split_line"
    NO_MARKET_DATA = "no_market_data"
    EVENT_NOT_SCHEDULED = "event_not_scheduled"
    PREGAME_WINDOW_CLOSED = "pregame_window_closed"


# Sides that form a complete contract. A missing side means the market is incomplete.
EXPECTED_SIDES: dict[MarketType, frozenset[SelectionSide]] = {
    MarketType.MONEYLINE: frozenset({SelectionSide.HOME, SelectionSide.AWAY}),
    MarketType.MATCH_RESULT: frozenset(
        {SelectionSide.HOME, SelectionSide.DRAW, SelectionSide.AWAY}
    ),
    MarketType.SPREAD: frozenset({SelectionSide.HOME, SelectionSide.AWAY}),
    MarketType.TOTAL: frozenset({SelectionSide.OVER, SelectionSide.UNDER}),
    MarketType.ASIAN_HANDICAP: frozenset({SelectionSide.HOME, SelectionSide.AWAY}),
}

LINE_MARKETS = frozenset(
    {MarketType.SPREAD, MarketType.TOTAL, MarketType.ASIAN_HANDICAP}
)

READINESS_MESSAGES: dict[ReadinessReason, str] = {
    ReadinessReason.EVENT_NOT_SCHEDULED: "Event is postponed, canceled, or suspended.",
    ReadinessReason.PREGAME_WINDOW_CLOSED: "Pregame window is closed for this event.",
    ReadinessReason.NO_MARKET_DATA: "No odds quotes are stored for this event.",
    ReadinessReason.STALE_PRICES: "The latest complete prices are older than the freshness window.",
    ReadinessReason.NO_COMPLETE_MARKET: "No complete, coherent market is available.",
    ReadinessReason.MARKET_ONLY: (
        "Market-implied probabilities are available. No model forecast is published."
    ),
}


class Competitor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(..., min_length=1, max_length=120)
    provider_ids: dict[str, str] = Field(default_factory=dict)

    @field_validator("id")
    @classmethod
    def id_token(cls, value: str) -> str:
        return _token(value)


class SportsEvent(BaseModel):
    """Durable event. Keep this id when a start time changes."""

    model_config = ConfigDict(extra="forbid")

    id: str
    sport: Sport
    league: str
    home: Competitor
    away: Competitor
    start_time: AwareDatetime
    status: EventStatus
    provider_ids: dict[str, str] = Field(default_factory=dict)
    season_year: int | None = Field(default=None, ge=1990, le=2100)
    season_type: SeasonType | None = None
    week: int | None = Field(default=None, ge=1, le=22)
    site: str | None = Field(default=None, max_length=160)
    neutral_site: bool = False
    canonical_key: str | None = None
    game_date: date | None = None

    @field_validator("id")
    @classmethod
    def id_token(cls, value: str) -> str:
        return _token(value)

    @field_validator("league")
    @classmethod
    def league_slug(cls, value: str) -> str:
        return _slug(value)

    @field_validator("start_time")
    @classmethod
    def start_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)

    @model_validator(mode="after")
    def distinct_competitors(self) -> SportsEvent:
        if self.home.id == self.away.id:
            raise ValueError("home and away competitors must differ")
        if self.canonical_key is not None:
            _token(self.canonical_key)
        scope = (self.season_year, self.season_type, self.week)
        if any(part is not None for part in scope) and any(part is None for part in scope):
            raise ValueError("season_year, season_type, and week must be set together")
        return self


class RawOddsQuote(BaseModel):
    """Price as received from a provider or a fixture. Decimal odds are not trusted here."""

    model_config = ConfigDict(extra="forbid")

    id: str
    event_id: str
    market_type: MarketType
    side: SelectionSide
    line: ExactDecimal | None = None
    bookmaker: str
    provider: str
    captured_at: AwareDatetime
    source_format: OddsFormat
    source_price: str = Field(..., min_length=1, max_length=32)
    provider_event_id: str | None = None

    @field_validator("id", "event_id")
    @classmethod
    def tokens(cls, value: str) -> str:
        return _token(value)

    @field_validator("bookmaker", "provider")
    @classmethod
    def slugs(cls, value: str) -> str:
        return _slug(value)

    @field_validator("captured_at")
    @classmethod
    def captured_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)

    @model_validator(mode="after")
    def line_matches_market(self) -> RawOddsQuote:
        _validate_line_and_side(self.market_type, self.side, self.line)
        return self


class OddsQuote(BaseModel):
    """Normalized selection price. decimal_odds is the parsed source price."""

    model_config = ConfigDict(extra="forbid")

    id: str
    event_id: str
    market_type: MarketType
    side: SelectionSide
    line: ExactDecimal | None = None
    bookmaker: str
    provider: str
    decimal_odds: ExactDecimal
    captured_at: AwareDatetime
    source_format: OddsFormat
    source_price: str = Field(..., min_length=1, max_length=32)
    provider_event_id: str | None = None

    @field_validator("id", "event_id")
    @classmethod
    def tokens(cls, value: str) -> str:
        return _token(value)

    @field_validator("bookmaker", "provider")
    @classmethod
    def slugs(cls, value: str) -> str:
        return _slug(value)

    @field_validator("captured_at")
    @classmethod
    def captured_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)

    @field_validator("decimal_odds")
    @classmethod
    def odds_above_one(cls, value: Decimal) -> Decimal:
        if value <= 1:
            raise ValueError("decimal odds must be greater than 1")
        return value

    @model_validator(mode="after")
    def line_matches_market(self) -> OddsQuote:
        _validate_line_and_side(self.market_type, self.side, self.line)
        return self


class ProbabilisticForecast(BaseModel):
    """Immutable pregame probability. Absence of a record means the system abstained.

    A postponement does not rewrite this row. Issue a new forecast bound to the
    updated start time, and keep this one for the audit trail.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    event_id: str
    market_type: MarketType
    side: SelectionSide
    line: ExactDecimal | None = None
    probability: ExactDecimal
    model_id: str
    model_version: str = Field(..., min_length=1, max_length=64)
    issued_at: AwareDatetime
    event_start_time: AwareDatetime

    @field_validator("id", "event_id", "model_id")
    @classmethod
    def tokens(cls, value: str) -> str:
        return _token(value)

    @field_validator("issued_at", "event_start_time")
    @classmethod
    def timestamps_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)

    @field_validator("probability")
    @classmethod
    def open_interval(cls, value: Decimal) -> Decimal:
        if value <= 0 or value >= 1:
            raise ValueError("probability must be strictly between 0 and 1")
        return value

    @model_validator(mode="after")
    def line_matches_market(self) -> ProbabilisticForecast:
        _validate_line_and_side(self.market_type, self.side, self.line)
        if self.issued_at >= self.event_start_time:
            raise ValueError("issued_at must be strictly before event_start_time")
        return self


def _validate_line_and_side(
    market_type: MarketType,
    side: SelectionSide,
    line: Decimal | None,
) -> None:
    if side not in EXPECTED_SIDES[market_type]:
        raise ValueError(f"{side.value} is not a selection in {market_type.value}")
    if market_type in LINE_MARKETS:
        if line is None:
            raise ValueError("line is required for this market")
        if market_type == MarketType.TOTAL and line <= 0:
            raise ValueError("total line must be positive")
        return
    if line is not None:
        raise ValueError("line is not used for this market")


def fixture_fingerprint(
    sport: Sport,
    league: str,
    home_key: str,
    away_key: str,
    start: datetime,
) -> str:
    """Fingerprint of a first sighting. Not a durable primary key.

    Look up provider event ids before creating a SportsEvent. On postponement,
    keep SportsEvent.id and change start_time. Calling this again with the new
    start time returns a different fingerprint on purpose.
    """

    stamp = ensure_utc(start).strftime("%Y%m%dT%H%M%SZ")
    raw = "|".join(
        (
            sport.value,
            _slug(league),
            home_key.strip().lower(),
            away_key.strip().lower(),
            stamp,
        )
    )
    return raw
