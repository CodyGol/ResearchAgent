"""Inputs required before a Kalshi entry price can be judged.

This module does not calculate expected value and does not place an order.
Sportsbook comparisons stay outside these fields.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class EntryInputs(BaseModel):
    """A complete row can support a break-even price. Missing fields stay missing."""

    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    ticker: str
    captured_at: datetime | None = None
    yes_ask_dollars: Decimal | None = None
    yes_ask_size: Decimal | None = None
    fee_dollars: Decimal | None = None
    slippage_dollars: Decimal | None = None
    independent_probability: Decimal | None = None


def missing_entry_fields(row: EntryInputs) -> list[str]:
    """Name every input that is still absent. An ask alone is not a break-even price."""

    missing: list[str] = []
    if row.captured_at is None:
        missing.append("capture_timestamp")
    if row.yes_ask_dollars is None:
        missing.append("executable_ask")
    if row.yes_ask_size is None:
        missing.append("order_book_depth")
    if row.fee_dollars is None:
        missing.append("fee")
    if row.slippage_dollars is None:
        missing.append("slippage")
    if row.independent_probability is None:
        missing.append("independent_probability")
    return missing


class EntryReadiness(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ready_for_break_even: bool
    ready_for_expected_value: bool
    missing: list[str] = Field(default_factory=list)
    order: None = None


def entry_readiness(row: EntryInputs) -> EntryReadiness:
    missing = missing_entry_fields(row)
    price_inputs = {"executable_ask", "fee", "slippage"}
    return EntryReadiness(
        ready_for_break_even=not any(name in missing for name in price_inputs),
        ready_for_expected_value=not missing,
        missing=missing,
    )
