"""Structure for a later comparison with sportsbook prices.

The independent probability is stored on its own fields. A quote cannot replace it.
Nothing in this module reads an odds provider.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MarketBenchmarkQuote(BaseModel):
    """One devigged moneyline observed before tipoff. This is not a model probability."""

    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    bookmaker: str
    captured_at: datetime
    home_no_vig_probability: Decimal = Field(..., gt=0, lt=1)
    away_no_vig_probability: Decimal = Field(..., gt=0, lt=1)
    source: str


class MarketComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canonical_game_id: str
    identity: Literal["official", "unmapped"]
    model_id: str
    model_version: str
    home_model_probability: Decimal = Field(..., gt=0, lt=1)
    home_no_vig_probability: Decimal | None = None
    bookmaker: str | None = None
    captured_at: datetime | None = None
    comparable: bool
    reason: str


def compare_to_market(
    *,
    canonical_game_id: str,
    identity: Literal["official", "unmapped"],
    model_id: str,
    model_version: str,
    home_model_probability: Decimal,
    tipoff: datetime,
    quote: MarketBenchmarkQuote | None,
) -> MarketComparison:
    """A comparison is usable only with an official id and a quote captured before tipoff."""

    if identity != "official":
        reason = "identity_unmapped"
    elif quote is None:
        reason = "no_historical_quote"
    elif quote.official_game_id != canonical_game_id:
        reason = "quote_game_mismatch"
    elif quote.captured_at >= tipoff:
        reason = "quote_not_before_tipoff"
    else:
        reason = "comparable"
    comparable = reason == "comparable"
    return MarketComparison(
        canonical_game_id=canonical_game_id,
        identity=identity,
        model_id=model_id,
        model_version=model_version,
        home_model_probability=home_model_probability,
        home_no_vig_probability=quote.home_no_vig_probability if comparable and quote is not None else None,
        bookmaker=quote.bookmaker if comparable and quote is not None else None,
        captured_at=quote.captured_at if comparable and quote is not None else None,
        comparable=comparable,
        reason=reason,
    )


class HistoricalOddsInventory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stored_nba_moneylines: int
    comparable_games: int
    provider_called: bool
    gaps: list[str]
