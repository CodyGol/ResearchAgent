"""Estimated Kalshi taker fee. Pure Decimal arithmetic, no I/O.

    fee = round_up_to_centicent(M * 0.07 * C * P * (1 - P))

``P`` is the executable ask in dollars (0 < P < 1), ``C`` the number of contracts, and ``M`` a multiplier that
defaults to 1 and is configurable (``KALSHI_FEE_MULTIPLIER``). The result is an *estimate*: the schedule can
change and the exchange's own fee API is not consulted. Rounding goes up to the next $0.0001.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal

FEE_RATE = Decimal("0.07")
CENTICENT = Decimal("0.0001")
BASIS = "estimated"
MICRO = Decimal("0.000001")


class FeeInputError(ValueError):
    """The price, quantity, or multiplier cannot produce a meaningful fee."""


def _check(price: Decimal, contracts: int, multiplier: Decimal) -> None:
    if not isinstance(contracts, int) or isinstance(contracts, bool) or contracts < 1:
        raise FeeInputError("contracts must be a whole number of at least 1")
    if not price.is_finite() or not Decimal(0) < price < Decimal(1):
        raise FeeInputError("price must be a dollar amount above 0 and below 1")
    if not multiplier.is_finite() or multiplier <= 0:
        raise FeeInputError("fee multiplier must be above 0")


def kalshi_fee(price: Decimal, contracts: int = 1, multiplier: Decimal = Decimal(1)) -> Decimal:
    """Total fee in dollars for ``contracts`` contracts at ``price``, rounded up to $0.0001."""

    _check(price, contracts, multiplier)
    raw = multiplier * FEE_RATE * contracts * price * (Decimal(1) - price)
    return raw.quantize(CENTICENT, rounding=ROUND_CEILING)


def fee_per_contract(price: Decimal, contracts: int = 1, multiplier: Decimal = Decimal(1)) -> Decimal:
    """The total fee shared across the order (rounded up to $0.000001 so it never understates the fee)."""

    return (kalshi_fee(price, contracts, multiplier) / contracts).quantize(MICRO, rounding=ROUND_CEILING)


def effective_ask(price: Decimal, contracts: int = 1, multiplier: Decimal = Decimal(1)) -> Decimal:
    """Executable ask plus the estimated fee per contract."""

    return price + fee_per_contract(price, contracts, multiplier)


def fee_text(ask: str | None, multiplier: Decimal, contracts: int = 1) -> str | None:
    """Per-contract fee as a plain decimal string for an ask string, or ``None`` when the ask cannot be priced."""

    if ask is None:
        return None
    try:
        price = Decimal(ask)
        return format(fee_per_contract(price, contracts, multiplier).normalize(), "f")
    except (ArithmeticError, FeeInputError):
        return None
