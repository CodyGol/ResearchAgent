"""Market completeness, freshness, and price movement.

Movement is computed only when two records share a selection identity and the
later timestamp is strictly after the earlier one. A line change is a different
selection, not a price move.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from domain.sports import (
    EXPECTED_SIDES,
    ExactDecimal,
    MarketQuoteStatus,
    MarketType,
    MarketWarning,
    OddsQuote,
    SelectionSide,
    SportsDataError,
    ensure_utc,
)
from services.sports.odds import (
    is_split_line,
    line_magnitude_key,
    raw_implied_probability,
    remove_margin_proportional,
    selection_identity,
    verify_quote_consistency,
)

DEFAULT_CLOCK_SKEW_TOLERANCE = timedelta(seconds=120)

_SIDE_ORDER = {side: index for index, side in enumerate(SelectionSide)}


class PricedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote_id: str
    side: SelectionSide
    line: ExactDecimal | None
    decimal_odds: ExactDecimal
    raw_implied_probability: ExactDecimal
    fair_probability: ExactDecimal | None
    captured_at: datetime
    source_format: str
    source_price: str


class SelectionPriceChange(BaseModel):
    """Open-to-latest change for one selection of one contract. Values come from the two snapshots."""

    model_config = ConfigDict(extra="forbid")

    side: SelectionSide
    line: ExactDecimal | None
    earlier_captured_at: datetime
    later_captured_at: datetime
    earlier_source_price: str
    later_source_price: str
    earlier_decimal_odds: ExactDecimal
    later_decimal_odds: ExactDecimal
    decimal_odds_delta: ExactDecimal
    earlier_raw_implied_probability: ExactDecimal
    later_raw_implied_probability: ExactDecimal
    raw_implied_probability_delta: ExactDecimal
    earlier_fair_probability: ExactDecimal
    later_fair_probability: ExactDecimal
    fair_probability_delta: ExactDecimal


class ContractMovement(BaseModel):
    """A comparable open-to-latest move. Absent when the contract has no second complete snapshot."""

    model_config = ConfigDict(extra="forbid")

    market_type: MarketType
    bookmaker: str
    provider: str
    line_key: str | None
    earlier_observed_at: datetime
    later_observed_at: datetime
    changes: list[SelectionPriceChange]


class MarketAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    market_type: MarketType
    bookmaker: str
    provider: str
    line_key: str | None
    display_line: ExactDecimal | None
    status: MarketQuoteStatus
    warnings: list[MarketWarning]
    overround: ExactDecimal | None
    margin_method: str | None
    prices_are_current: bool
    observed_at: datetime
    oldest_captured_at: datetime
    selections: list[PricedSelection]
    movement: ContractMovement | None = None


class PriceMovement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    market_type: MarketType
    side: SelectionSide
    bookmaker: str
    provider: str
    line_key: str | None
    earlier_captured_at: datetime
    later_captured_at: datetime
    earlier_decimal_odds: ExactDecimal
    later_decimal_odds: ExactDecimal
    decimal_odds_delta: ExactDecimal
    earlier_raw_implied_probability: ExactDecimal
    later_raw_implied_probability: ExactDecimal
    raw_implied_probability_delta: ExactDecimal


class FairProbabilityChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    side: SelectionSide
    line: ExactDecimal | None
    earlier_fair_probability: ExactDecimal
    later_fair_probability: ExactDecimal
    fair_probability_delta: ExactDecimal


class FairProbabilityChangeSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparable: bool
    reason: str | None = None
    changes: list[FairProbabilityChange] = Field(default_factory=list)


def market_group_key(quote: OddsQuote) -> tuple[str, str, str, str, str | None]:
    line_key = None if quote.line is None else line_magnitude_key(quote.line)
    return (quote.event_id, quote.market_type.value, quote.bookmaker, quote.provider, line_key)


def assess_quotes(
    quotes: list[OddsQuote] | tuple[OddsQuote, ...],
    *,
    now: datetime,
    max_age: timedelta,
    clock_skew_tolerance: timedelta = DEFAULT_CLOCK_SKEW_TOLERANCE,
) -> list[MarketAssessment]:
    grouped: dict[tuple[str, str, str, str, str | None], list[OddsQuote]] = defaultdict(list)
    for quote in quotes:
        grouped[market_group_key(quote)].append(quote)
    assessments = [
        assess_market(group, now=now, max_age=max_age, clock_skew_tolerance=clock_skew_tolerance)
        for group in grouped.values()
    ]
    return sorted(assessments, key=_assessment_sort_key)


def assess_market(
    quotes: list[OddsQuote] | tuple[OddsQuote, ...],
    *,
    now: datetime,
    max_age: timedelta,
    clock_skew_tolerance: timedelta = DEFAULT_CLOCK_SKEW_TOLERANCE,
) -> MarketAssessment:
    if not quotes:
        raise SportsDataError("assess_market requires at least one quote")
    now_utc = ensure_utc(now)
    if max_age <= timedelta(0):
        raise SportsDataError("max_age must be positive")
    if clock_skew_tolerance < timedelta(0):
        raise SportsDataError("clock_skew_tolerance cannot be negative")
    for quote in quotes:
        verify_quote_consistency(quote)
    keys = {market_group_key(quote) for quote in quotes}
    if len(keys) != 1:
        raise SportsDataError("quotes span more than one market")

    sample = quotes[0]
    expected = EXPECTED_SIDES[sample.market_type]
    chosen, conflicts = _latest_quotes_by_side(quotes)
    warnings: list[MarketWarning] = []
    if conflicts:
        warnings.append(MarketWarning.CONFLICTING_PRICES)

    line_warning = _line_warning(sample.market_type, chosen)
    if line_warning is not None:
        warnings.append(line_warning)

    missing = expected - set(chosen)
    if missing:
        warnings.append(MarketWarning.INCOMPLETE)

    if any(quote.line is not None and is_split_line(quote.line) for quote in chosen.values()):
        warnings.append(MarketWarning.SPLIT_LINE)

    skewed = any(quote.captured_at - now_utc > clock_skew_tolerance for quote in chosen.values())
    if skewed:
        warnings.append(MarketWarning.CLOCK_SKEW)

    if chosen and any(now_utc - quote.captured_at > max_age for quote in chosen.values()):
        warnings.append(MarketWarning.STALE)

    complete = not missing and not conflicts and line_warning is None
    overround: Decimal | None = None
    margin_method: str | None = None
    fair_by_side: dict[SelectionSide, Decimal | None] = {side: None for side in chosen}
    if complete and not skewed:
        ordered_sides = sorted(chosen, key=_SIDE_ORDER.get)
        raw = [raw_implied_probability(chosen[side].decimal_odds) for side in ordered_sides]
        margin = remove_margin_proportional(raw)
        overround = margin.overround
        margin_method = margin.method
        if margin.fair_probabilities is None:
            warnings.append(MarketWarning.UNDERROUND)
        else:
            fair_by_side = dict(zip(ordered_sides, margin.fair_probabilities, strict=True))

    status = _status_from_warnings(warnings)
    prices_are_current = status == MarketQuoteStatus.OK
    selections = _priced_selections(chosen, fair_by_side)
    priced_from = list(chosen.values()) if chosen else list(quotes)
    observed_at = max(quote.captured_at for quote in priced_from)
    oldest = min(quote.captured_at for quote in priced_from)
    return MarketAssessment(
        event_id=sample.event_id,
        market_type=sample.market_type,
        bookmaker=sample.bookmaker,
        provider=sample.provider,
        line_key=market_group_key(sample)[4],
        display_line=_display_line(sample.market_type, chosen),
        status=status,
        warnings=_unique(warnings),
        overround=overround,
        margin_method=margin_method,
        prices_are_current=prices_are_current,
        observed_at=observed_at,
        oldest_captured_at=oldest,
        selections=selections,
    )


def price_movement(earlier: OddsQuote, later: OddsQuote) -> PriceMovement:
    """Raw price change for one selection. Refuses mismatched identities and non-increasing timestamps."""

    verify_quote_consistency(earlier)
    verify_quote_consistency(later)
    if selection_identity(earlier) != selection_identity(later):
        raise SportsDataError("price movement requires two quotes for the same selection and line")
    if later.captured_at <= earlier.captured_at:
        raise SportsDataError("later quote must be strictly after the earlier quote")
    earlier_raw = raw_implied_probability(earlier.decimal_odds)
    later_raw = raw_implied_probability(later.decimal_odds)
    return PriceMovement(
        event_id=later.event_id,
        market_type=later.market_type,
        side=later.side,
        bookmaker=later.bookmaker,
        provider=later.provider,
        line_key=line_magnitude_key(later.line),
        earlier_captured_at=earlier.captured_at,
        later_captured_at=later.captured_at,
        earlier_decimal_odds=earlier.decimal_odds,
        later_decimal_odds=later.decimal_odds,
        decimal_odds_delta=later.decimal_odds - earlier.decimal_odds,
        earlier_raw_implied_probability=earlier_raw,
        later_raw_implied_probability=later_raw,
        raw_implied_probability_delta=later_raw - earlier_raw,
    )


def fair_probability_changes(
    earlier: MarketAssessment,
    later: MarketAssessment,
) -> FairProbabilityChangeSet:
    """Compare de-vigged probabilities for the same market at two times."""

    if _market_identity(earlier) != _market_identity(later):
        raise SportsDataError("fair-probability comparison requires the same market")
    if later.observed_at <= earlier.observed_at:
        raise SportsDataError("later assessment must be strictly after the earlier assessment")
    if not _has_fair_probabilities(earlier) or not _has_fair_probabilities(later):
        return FairProbabilityChangeSet(
            comparable=False,
            reason="fair probabilities are unavailable on one or both assessments",
        )
    earlier_by_side = {selection.side: selection for selection in earlier.selections}
    changes: list[FairProbabilityChange] = []
    for selection in later.selections:
        previous = earlier_by_side.get(selection.side)
        if previous is None or previous.fair_probability is None or selection.fair_probability is None:
            return FairProbabilityChangeSet(
                comparable=False,
                reason="selection sets differ or a fair probability is missing",
            )
        if previous.line != selection.line:
            return FairProbabilityChangeSet(comparable=False, reason="line changed")
        changes.append(
            FairProbabilityChange(
                side=selection.side,
                line=selection.line,
                earlier_fair_probability=previous.fair_probability,
                later_fair_probability=selection.fair_probability,
                fair_probability_delta=selection.fair_probability - previous.fair_probability,
            )
        )
    return FairProbabilityChangeSet(comparable=True, changes=changes)


def open_to_latest_movement(
    quotes: list[OddsQuote] | tuple[OddsQuote, ...],
    *,
    max_age: timedelta,
) -> ContractMovement | None:
    """Compare the earliest and latest complete snapshots of one contract.

    A different line is a different contract and must not be passed in this list.
    Returns None when fewer than two complete, strictly ordered snapshots exist.
    """

    if len(quotes) < 2:
        return None
    keys = {market_group_key(quote) for quote in quotes}
    if len(keys) != 1:
        raise SportsDataError("movement requires quotes from a single contract")
    by_time: dict[datetime, list[OddsQuote]] = defaultdict(list)
    for quote in quotes:
        by_time[quote.captured_at].append(quote)
    usable: list[tuple[datetime, MarketAssessment]] = []
    for captured_at in sorted(by_time):
        snapshot = assess_market(by_time[captured_at], now=captured_at, max_age=max_age)
        if snapshot.status == MarketQuoteStatus.OK and _has_fair_probabilities(snapshot):
            usable.append((captured_at, snapshot))
    if len(usable) < 2:
        return None
    opening_at, opening = usable[0]
    latest_at, latest = usable[-1]
    if latest.observed_at <= opening.observed_at:
        return None
    change = fair_probability_changes(opening, latest)
    if not change.comparable:
        return None
    opening_quotes = by_time[opening_at]
    latest_quotes = by_time[latest_at]
    changes: list[SelectionPriceChange] = []
    fair_by_side = {item.side: item for item in change.changes}
    for side in sorted(fair_by_side, key=_SIDE_ORDER.get):
        earlier_quote = _single_side_quote(opening_quotes, side)
        later_quote = _single_side_quote(latest_quotes, side)
        raw_move = price_movement(earlier_quote, later_quote)
        fair = fair_by_side[side]
        changes.append(
            SelectionPriceChange(
                side=side,
                line=later_quote.line,
                earlier_captured_at=raw_move.earlier_captured_at,
                later_captured_at=raw_move.later_captured_at,
                earlier_source_price=earlier_quote.source_price,
                later_source_price=later_quote.source_price,
                earlier_decimal_odds=raw_move.earlier_decimal_odds,
                later_decimal_odds=raw_move.later_decimal_odds,
                decimal_odds_delta=raw_move.decimal_odds_delta,
                earlier_raw_implied_probability=raw_move.earlier_raw_implied_probability,
                later_raw_implied_probability=raw_move.later_raw_implied_probability,
                raw_implied_probability_delta=raw_move.raw_implied_probability_delta,
                earlier_fair_probability=fair.earlier_fair_probability,
                later_fair_probability=fair.later_fair_probability,
                fair_probability_delta=fair.fair_probability_delta,
            )
        )
    return ContractMovement(
        market_type=latest.market_type,
        bookmaker=latest.bookmaker,
        provider=latest.provider,
        line_key=latest.line_key,
        earlier_observed_at=opening.observed_at,
        later_observed_at=latest.observed_at,
        changes=changes,
    )


def _single_side_quote(quotes: list[OddsQuote], side: SelectionSide) -> OddsQuote:
    matches = [quote for quote in quotes if quote.side == side]
    if not matches:
        raise SportsDataError("snapshot is missing a selection included in the assessment")
    prices = {quote.decimal_odds for quote in matches}
    if len(prices) != 1:
        raise SportsDataError("snapshot has conflicting prices for one selection")
    return matches[-1]


def _latest_quotes_by_side(
    quotes: list[OddsQuote] | tuple[OddsQuote, ...],
) -> tuple[dict[SelectionSide, OddsQuote], bool]:
    grouped: dict[SelectionSide, list[OddsQuote]] = defaultdict(list)
    for quote in quotes:
        grouped[quote.side].append(quote)
    chosen: dict[SelectionSide, OddsQuote] = {}
    conflict = False
    for side, items in grouped.items():
        newest_at = max(item.captured_at for item in items)
        newest = [item for item in items if item.captured_at == newest_at]
        prices = {item.decimal_odds for item in newest}
        if len(prices) > 1:
            conflict = True
            continue
        chosen[side] = newest[-1]
    return chosen, conflict


def _line_warning(
    market_type: MarketType,
    chosen: dict[SelectionSide, OddsQuote],
) -> MarketWarning | None:
    if market_type in {MarketType.SPREAD, MarketType.ASIAN_HANDICAP}:
        home = chosen.get(SelectionSide.HOME)
        away = chosen.get(SelectionSide.AWAY)
        if home is not None and away is not None and home.line is not None and away.line is not None:
            if home.line != -away.line:
                return MarketWarning.INVALID_LINE
    if market_type == MarketType.TOTAL:
        over = chosen.get(SelectionSide.OVER)
        under = chosen.get(SelectionSide.UNDER)
        if over is not None and under is not None and over.line != under.line:
            return MarketWarning.INVALID_LINE
    return None


def _display_line(market_type: MarketType, chosen: dict[SelectionSide, OddsQuote]) -> Decimal | None:
    if market_type in {MarketType.SPREAD, MarketType.ASIAN_HANDICAP}:
        home = chosen.get(SelectionSide.HOME)
        if home is not None:
            return home.line
        away = chosen.get(SelectionSide.AWAY)
        return None if away is None else away.line
    if market_type == MarketType.TOTAL:
        over = chosen.get(SelectionSide.OVER)
        if over is not None:
            return over.line
        under = chosen.get(SelectionSide.UNDER)
        return None if under is None else under.line
    return None


def _priced_selections(
    chosen: dict[SelectionSide, OddsQuote],
    fair_by_side: dict[SelectionSide, Decimal | None],
) -> list[PricedSelection]:
    selections: list[PricedSelection] = []
    for side in sorted(chosen, key=_SIDE_ORDER.get):
        quote = chosen[side]
        selections.append(
            PricedSelection(
                quote_id=quote.id,
                side=side,
                line=quote.line,
                decimal_odds=quote.decimal_odds,
                raw_implied_probability=raw_implied_probability(quote.decimal_odds),
                fair_probability=fair_by_side.get(side),
                captured_at=quote.captured_at,
                source_format=quote.source_format.value,
                source_price=quote.source_price,
            )
        )
    return selections


def _status_from_warnings(warnings: list[MarketWarning]) -> MarketQuoteStatus:
    if MarketWarning.CONFLICTING_PRICES in warnings:
        return MarketQuoteStatus.CONFLICTING_PRICES
    if MarketWarning.INVALID_LINE in warnings:
        return MarketQuoteStatus.INVALID_LINE
    if MarketWarning.INCOMPLETE in warnings:
        return MarketQuoteStatus.INCOMPLETE
    if MarketWarning.CLOCK_SKEW in warnings:
        return MarketQuoteStatus.CLOCK_SKEW
    if MarketWarning.UNDERROUND in warnings:
        return MarketQuoteStatus.UNDERROUND
    if MarketWarning.STALE in warnings:
        return MarketQuoteStatus.STALE
    return MarketQuoteStatus.OK


def _unique(warnings: list[MarketWarning]) -> list[MarketWarning]:
    seen: list[MarketWarning] = []
    for warning in warnings:
        if warning not in seen:
            seen.append(warning)
    return seen


def _has_fair_probabilities(assessment: MarketAssessment) -> bool:
    return bool(assessment.selections) and all(
        selection.fair_probability is not None for selection in assessment.selections
    )


def _market_identity(assessment: MarketAssessment) -> tuple[str, str, str, str, str | None]:
    return (
        assessment.event_id,
        assessment.market_type.value,
        assessment.bookmaker,
        assessment.provider,
        assessment.line_key,
    )


def _assessment_sort_key(assessment: MarketAssessment) -> tuple[str, str, str, str]:
    return (
        assessment.event_id,
        assessment.market_type.value,
        assessment.bookmaker,
        assessment.line_key or "",
    )
