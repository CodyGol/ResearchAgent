"""Estimated Kalshi taker fee: rounding, quantities, multipliers, and the additive market-block fields."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from services.nba.game_view import market_snapshot
from services.nba.kalshi_fees import FeeInputError, effective_ask, fee_per_contract, fee_text, kalshi_fee
from services.nba.prospective import ProspectiveObservation

D = Decimal


@pytest.mark.parametrize(
    ("price", "cents"),
    [("0.10", "0.63"), ("0.25", "1.32"), ("0.50", "1.75"), ("0.75", "1.32"), ("0.90", "0.63")],
)
def test_one_contract_fee_matches_the_reference_values(price: str, cents: str) -> None:
    assert kalshi_fee(D(price)) * 100 == D(cents)


def test_the_fee_is_rounded_up_never_to_nearest() -> None:
    # 0.07 * 0.25 * 0.75 = 0.013125 -> 0.0132 (nearest would give 0.0131)
    assert kalshi_fee(D("0.25")) == D("0.0132")
    # 0.07 * 0.01 * 0.99 = 0.000693 -> 0.0007
    assert kalshi_fee(D("0.01")) == D("0.0007")
    # An exact centicent is not bumped: 0.07 * 0.5 * 0.5 = 0.0175
    assert kalshi_fee(D("0.50")) == D("0.0175")


def test_the_fee_is_symmetric_around_fifty_cents_and_peaks_there() -> None:
    assert kalshi_fee(D("0.30")) == kalshi_fee(D("0.70"))
    assert kalshi_fee(D("0.50")) > kalshi_fee(D("0.40")) > kalshi_fee(D("0.10"))


def test_quantities_round_once_on_the_whole_order() -> None:
    assert kalshi_fee(D("0.50"), contracts=100) == D("1.7500")
    # 100 * 0.013125 = 1.3125 -> 1.3125 exactly representable at 4 dp
    assert kalshi_fee(D("0.25"), contracts=100) == D("1.3125")
    # 3 * 0.013125 = 0.039375 -> rounds up once to 0.0394, not 3 * 0.0132 = 0.0396
    assert kalshi_fee(D("0.25"), contracts=3) == D("0.0394")
    assert fee_per_contract(D("0.25"), contracts=3) == D("0.013134")
    assert fee_per_contract(D("0.50"), contracts=100) == D("0.0175")


def test_the_multiplier_scales_the_fee_and_is_configurable() -> None:
    assert kalshi_fee(D("0.50"), multiplier=D("0.5")) == D("0.0088")  # 0.00875 rounds up
    assert kalshi_fee(D("0.50"), multiplier=D("2")) == D("0.0350")
    assert kalshi_fee(D("0.50"), multiplier=D("1")) == D("0.0175")


def test_effective_ask_adds_the_fee_to_the_ask() -> None:
    """A higher ask is the cost of the fee. Edge math then subtracts it."""
    assert effective_ask(D("0.50")) == D("0.5175")
    assert effective_ask(D("0.10")) == D("0.1063")


def test_a_fifty_cent_win_nets_less_than_fifty_cents() -> None:
    """Taker fee at 50¢ is 1.75¢. Profit is (100 - 50) - fee, not plus fee."""
    fee = kalshi_fee(D("0.50")) * 100
    win = D(50) - fee
    assert fee == D("1.75")
    assert win == D("48.25")
    assert win < 50


def test_a_fifty_cent_loss_is_deeper_than_fifty_cents_by_the_fee() -> None:
    fee = kalshi_fee(D("0.50")) * 100
    loss = -D(50) - fee
    assert loss == -D("51.75")
    assert loss == -D(50) - fee


def test_net_ev_is_strictly_below_gross_ev_when_the_fee_is_positive() -> None:
    price = D("0.50")
    consensus = D("0.60")
    fee = fee_per_contract(price)
    gross_ev = consensus - price
    net_ev = consensus - effective_ask(price)
    assert fee > 0
    assert net_ev == gross_ev - fee
    assert net_ev < gross_ev


def test_ledger_pnl_subtracts_the_maker_fee_at_fifty_cents() -> None:
    from decimal import ROUND_HALF_UP

    from services.nba.deadball import MAKER_FEE_MULTIPLIER
    from services.nba.radar import _ledger_net_pnl

    fee = kalshi_fee(D("0.50"), 1, MAKER_FEE_MULTIPLIER) * 100
    win = _ledger_net_pnl("WON", 50)
    loss = _ledger_net_pnl("LOST", 50)
    assert fee > 0
    assert win == (D(50) - fee).quantize(D("0.01"), rounding=ROUND_HALF_UP)
    assert win < 50
    assert loss == (-D(50) - fee).quantize(D("0.01"), rounding=ROUND_HALF_UP)
    assert loss < -50
    assert D(50) - win == -D(50) - loss


@pytest.mark.parametrize("price", ["0", "1", "-0.1", "1.2", "NaN", "Infinity"])
def test_prices_outside_zero_one_are_rejected(price: str) -> None:
    with pytest.raises(FeeInputError):
        kalshi_fee(D(price))


@pytest.mark.parametrize("contracts", [0, -1, True])
def test_a_bad_quantity_is_rejected(contracts: int) -> None:
    with pytest.raises(FeeInputError):
        kalshi_fee(D("0.5"), contracts=contracts)


@pytest.mark.parametrize("multiplier", ["0", "-1", "NaN"])
def test_a_bad_multiplier_is_rejected(multiplier: str) -> None:
    with pytest.raises(FeeInputError):
        kalshi_fee(D("0.5"), multiplier=D(multiplier))


def test_fee_text_is_none_when_the_ask_cannot_be_priced() -> None:
    assert fee_text(None, D(1)) is None
    assert fee_text("abc", D(1)) is None
    assert fee_text("0", D(1)) is None
    assert fee_text("1.0000", D(1)) is None
    assert fee_text("0.5000", D(1)) == "0.0175"
    assert fee_text("0.1000", D(1)) == "0.0063"
    assert fee_text("0.5000", D("2")) == "0.035"


# ---- market block ----

TIP = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)


def row(kind: str, at: datetime, **fields: object) -> ProspectiveObservation:
    payload: dict[str, object] = {
        "observation_id": f"{kind}-{at.isoformat()}-{fields.get('yes_team_id', '')}-{fields.get('window', '')}",
        "official_game_id": "0022601300",
        "league_date": "2026-12-06",
        "home_id": "atl",
        "away_id": "bos",
        "tipoff": TIP,
        "kind": kind,
        "market_type": "kalshi" if kind == "kalshi" else "h2h",
        "status": "valid",
        "window": "inside",
        "comparable": True,
        "observed_at": at,
    }
    payload.update(fields)
    return ProspectiveObservation.model_validate(payload)


def in_window_rows(home_ask: str = "0.5200", away_ask: str = "0.4800"):
    at = TIP - timedelta(minutes=15)
    return [
        row("sportsbook", at, bookmaker="fanduel", home_american=-110, away_american=-110, home_no_vig="0.5000", away_no_vig="0.5000"),
        row("consensus", at, bookmaker="consensus", home_no_vig="0.5000", away_no_vig="0.5000"),
        row("kalshi", at, ticker="KX-ATL", yes_team_id="atl", yes_ask=home_ask, no_ask=away_ask, comparable=False),
        row("kalshi", at, ticker="KX-BOS", yes_team_id="bos", yes_ask=away_ask, no_ask=home_ask, comparable=False),
    ]  # fmt: skip


def test_the_market_block_carries_fees_beside_the_asks() -> None:
    market = market_snapshot(in_window_rows(), "atl", "bos", D(1))
    assert market.kalshi_home_ask == "0.5200" and market.kalshi_home_fee == "0.0175"
    assert market.kalshi_away_ask == "0.4800" and market.kalshi_away_fee == "0.0175"
    assert (market.kalshi_fee_multiplier, market.kalshi_fee_contracts, market.kalshi_fee_basis) == ("1", 1, "estimated")
    assert market.latest_kalshi_home_fee is None


def test_the_raw_asks_and_consensus_are_unchanged_by_the_fee_fields() -> None:
    market = market_snapshot(in_window_rows(), "atl", "bos", D(1))
    assert market.consensus_home == "0.5000" and market.kalshi_home_ask == "0.5200"
    assert market.freshness == "in_window"


def test_the_multiplier_reaches_the_market_block() -> None:
    market = market_snapshot(in_window_rows(), "atl", "bos", D("2"))
    assert market.kalshi_home_fee == "0.035" and market.kalshi_fee_multiplier == "2"


def test_the_default_multiplier_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from config import settings

    monkeypatch.setattr(settings, "kalshi_fee_multiplier", D("0.5"))
    assert market_snapshot(in_window_rows(), "atl", "bos").kalshi_home_fee == "0.0088"


def test_pre_window_asks_get_their_own_fee_fields() -> None:
    early = TIP - timedelta(hours=9)
    pre = {"status": "outside_window", "window": "before_window", "comparable": False}
    rows = [
        row("consensus", early, bookmaker="consensus", home_no_vig="0.6100", away_no_vig="0.3900", **pre),
        row("kalshi", early, ticker="KX-ATL", yes_team_id="atl", yes_ask="0.6400", no_ask="0.4000", **pre),
        row("kalshi", early, ticker="KX-BOS", yes_team_id="bos", yes_ask="0.4200", no_ask="0.6000", **pre),
    ]
    market = market_snapshot(rows, "atl", "bos", D(1))
    assert market.freshness == "outside_window"
    assert market.kalshi_home_fee is None and market.kalshi_away_fee is None
    assert market.latest_kalshi_home_fee == "0.0162" and market.latest_kalshi_away_fee == "0.0171"
    assert market.kalshi_fee_basis == "estimated"


def test_no_ask_means_no_fee_and_no_fee_metadata() -> None:
    at = TIP - timedelta(hours=9)
    pre = {"status": "outside_window", "window": "before_window", "comparable": False}
    market = market_snapshot([row("consensus", at, bookmaker="consensus", home_no_vig="0.6", away_no_vig="0.4", **pre)], "atl", "bos", D(1))
    assert market.kalshi_home_fee is None and market.kalshi_fee_multiplier is None and market.kalshi_fee_basis is None
    assert market_snapshot([], "atl", "bos", D(1)).freshness == "unavailable"
