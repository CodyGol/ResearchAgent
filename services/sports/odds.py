"""Odds parsing, implied probability, and proportional margin removal.

Margin removal uses the proportional method: each raw implied probability is
divided by the sum of raw implied probabilities. That attributes overround in
proportion to price. It is a transparent baseline, not an estimate of the
bookmaker's true margin or of a fair win probability beyond the quoted contract.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict

from domain.sports import (
    LINE_MARKETS,
    ExactDecimal,
    OddsFormat,
    OddsQuote,
    RawOddsQuote,
    SportsDataError,
)

_AMERICAN = re.compile(r"[+-][1-9]\d*")
_DECIMAL = re.compile(r"[1-9]\d*(\.\d+)?")
_FRACTIONAL = re.compile(r"([1-9]\d*)/([1-9]\d*)")

# Raw probabilities within this distance of a unit sum are treated as already coherent.
PROBABILITY_SUM_TOLERANCE = Decimal("0.000000001")
# Published fair probabilities are fixed at 8 decimal places and sum to exactly 1.
PROBABILITY_QUANTUM = Decimal("0.00000001")


class MarginRemoval(BaseModel):
    """Result of attempting to remove bookmaker margin. Fair probabilities may be absent."""

    model_config = ConfigDict(extra="forbid")

    method: Literal["proportional"] | None
    raw_probabilities: list[ExactDecimal]
    fair_probabilities: list[ExactDecimal] | None
    overround: ExactDecimal
    applied: bool
    reason: str | None = None


def american_to_decimal(american: int) -> Decimal:
    if american == 0:
        raise SportsDataError("american odds cannot be 0")
    if american > 0:
        return (Decimal(american) + Decimal(100)) / Decimal(100)
    magnitude = Decimal(-american)
    return (magnitude + Decimal(100)) / magnitude


def fractional_to_decimal(numerator: int, denominator: int) -> Decimal:
    if numerator <= 0 or denominator <= 0:
        raise SportsDataError("fractional odds require a positive numerator and denominator")
    return (Decimal(numerator) / Decimal(denominator)) + Decimal(1)


def parse_quoted_price(odds_format: OddsFormat, source_price: str) -> Decimal:
    """Parse a provider price into decimal odds greater than 1."""

    text = source_price.strip()
    if odds_format == OddsFormat.AMERICAN:
        if not _AMERICAN.fullmatch(text):
            raise SportsDataError("american odds require an explicit sign and a non-zero integer")
        decimal_odds = american_to_decimal(int(text))
    elif odds_format == OddsFormat.DECIMAL:
        if not _DECIMAL.fullmatch(text):
            raise SportsDataError("decimal odds must be a base-10 number greater than 1")
        decimal_odds = Decimal(text)
    elif odds_format == OddsFormat.FRACTIONAL:
        match = _FRACTIONAL.fullmatch(text)
        if match is None:
            raise SportsDataError("fractional odds must look like 6/4")
        decimal_odds = fractional_to_decimal(int(match.group(1)), int(match.group(2)))
    else:
        raise SportsDataError(f"unsupported odds format: {odds_format}")
    if decimal_odds <= 1:
        raise SportsDataError("decimal odds must be greater than 1")
    return decimal_odds


def raw_implied_probability(decimal_odds: Decimal) -> Decimal:
    if decimal_odds <= 1:
        raise SportsDataError("decimal odds must be greater than 1")
    return Decimal(1) / decimal_odds


def remove_margin_proportional(raw_probabilities: list[Decimal] | tuple[Decimal, ...]) -> MarginRemoval:
    """Remove overround in proportion to each selection's raw implied probability.

    Underround markets and incomplete price lists do not receive fair probabilities.
    A sum that is already 1 is returned unchanged and marked as not applied.
    """

    if len(raw_probabilities) < 2:
        raise SportsDataError("margin removal requires at least two selections")
    cleaned: list[Decimal] = []
    total = Decimal(0)
    for probability in raw_probabilities:
        if probability <= 0 or probability >= 1:
            raise SportsDataError("each raw implied probability must be strictly between 0 and 1")
        cleaned.append(probability)
        total += probability
    overround = total - Decimal(1)
    if overround < -PROBABILITY_SUM_TOLERANCE:
        return MarginRemoval(
            method=None,
            raw_probabilities=cleaned,
            fair_probabilities=None,
            overround=overround,
            applied=False,
            reason="underround",
        )
    if overround <= PROBABILITY_SUM_TOLERANCE:
        return MarginRemoval(
            method=None,
            raw_probabilities=cleaned,
            fair_probabilities=list(cleaned),
            overround=overround,
            applied=False,
            reason="no measurable overround",
        )
    fair = _allocate_proportional(cleaned)
    return MarginRemoval(
        method="proportional",
        raw_probabilities=cleaned,
        fair_probabilities=fair,
        overround=overround,
        applied=True,
        reason=None,
    )


def _allocate_proportional(raw_probabilities: list[Decimal]) -> list[Decimal]:
    """Split the unit interval in proportion to raw prices.

    All but the last selection are rounded to 8 decimal places. The last
    selection receives the remainder so the published vector sums to 1.
    """

    with localcontext() as ctx:
        ctx.prec = 50
        total = sum(raw_probabilities, Decimal(0))
        ratios = [probability / total for probability in raw_probabilities]
    head = [
        ratio.quantize(PROBABILITY_QUANTUM, rounding=ROUND_HALF_EVEN) for ratio in ratios[:-1]
    ]
    last = Decimal(1) - sum(head, Decimal(0))
    if last <= 0 or last >= 1:
        raise SportsDataError("proportional allocation produced a non-probability")
    return [_stored_probability(probability) for probability in [*head, last]]


def _stored_probability(value: Decimal) -> Decimal:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return Decimal(text)


def normalize_raw_quote(raw: RawOddsQuote) -> OddsQuote:
    """Derive decimal odds from the source price. The client-supplied decimal is ignored because it is not on the raw record."""

    decimal_odds = parse_quoted_price(raw.source_format, raw.source_price)
    return OddsQuote(
        id=raw.id,
        event_id=raw.event_id,
        market_type=raw.market_type,
        side=raw.side,
        line=raw.line,
        bookmaker=raw.bookmaker,
        provider=raw.provider,
        decimal_odds=decimal_odds,
        captured_at=raw.captured_at,
        source_format=raw.source_format,
        source_price=raw.source_price.strip(),
        provider_event_id=raw.provider_event_id,
    )


def verify_quote_consistency(quote: OddsQuote) -> None:
    """Reject a normalized quote whose decimal odds were not produced from its source price."""

    parsed = parse_quoted_price(quote.source_format, quote.source_price)
    if parsed != quote.decimal_odds:
        raise SportsDataError(
            f"quote {quote.id} decimal_odds does not match {quote.source_format.value} {quote.source_price}"
        )
    if quote.market_type in LINE_MARKETS and quote.line is None:
        raise SportsDataError(f"quote {quote.id} is missing a line")


def line_magnitude_key(line: Decimal | None) -> str | None:
    if line is None:
        return None
    return format(abs(line).normalize(), "f")


def is_split_line(line: Decimal) -> bool:
    """True when the line is not a multiple of 0.5, so settlement can split the stake."""

    twice = line * 2
    return twice != twice.to_integral_value()


def selection_identity(quote: OddsQuote) -> tuple[str, str, str, str, str, str | None]:
    return (
        quote.event_id,
        quote.market_type.value,
        quote.side.value,
        quote.bookmaker,
        quote.provider,
        line_magnitude_key(quote.line),
    )
