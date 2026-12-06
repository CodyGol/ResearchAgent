"""Read-only Kalshi market data client.

Public requests use https://external-api.kalshi.com/trade-api/v2. The order book
returns bids only. A YES ask is one dollar minus the best NO bid. The last
trade is not an executable price.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Callable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from domain.sports import ensure_utc

KALSHI_ORIGIN = "https://external-api.kalshi.com/trade-api/v2"
FetchJson = Callable[[str, float], object]


class KalshiRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    ticker: str | None = None
    detail: str = ""


class OrderLevel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price_dollars: Decimal
    count_fp: Decimal


class OrderBookSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    captured_at: datetime
    yes_bids: list[OrderLevel]
    no_bids: list[OrderLevel]
    yes_bid_dollars: Decimal
    yes_ask_dollars: Decimal
    no_bid_dollars: Decimal
    no_ask_dollars: Decimal
    yes_bid_size: Decimal
    yes_ask_size: Decimal

    def snapshot_key(self) -> str:
        payload = {
            "ticker": self.ticker,
            "captured_at": ensure_utc(self.captured_at).isoformat(),
            "yes": [[format(level.price_dollars, "f"), format(level.count_fp, "f")] for level in self.yes_bids],
            "no": [[format(level.price_dollars, "f"), format(level.count_fp, "f")] for level in self.no_bids],
        }
        encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class TradePrint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_id: str
    ticker: str
    traded_at: datetime
    yes_price_dollars: Decimal
    count_fp: Decimal
    taker_side: str | None = None


def get_json(url: str, timeout: float) -> object:
    with httpx.Client(timeout=timeout) as client:
        response = client.get(url)
    if response.status_code != 200:
        raise httpx.HTTPStatusError(
            f"HTTP {response.status_code}",
            request=response.request,
            response=response,
        )
    return response.json()


def markets_url(series_ticker: str, *, origin: str = KALSHI_ORIGIN) -> str:
    return f"{origin}/markets?series_ticker={series_ticker}&status=open&limit=200"


def orderbook_url(ticker: str, *, origin: str = KALSHI_ORIGIN) -> str:
    return f"{origin}/markets/{ticker}/orderbook"


def trades_url(ticker: str, *, origin: str = KALSHI_ORIGIN) -> str:
    return f"{origin}/markets/trades?ticker={ticker}&limit=100"


def parse_orderbook(
    ticker: str,
    payload: object,
    *,
    captured_at: datetime,
) -> OrderBookSnapshot | KalshiRejection:
    """Parse orderbook_fp. Empty either side cannot price a purchase."""

    if not isinstance(payload, dict):
        return KalshiRejection(reason="malformed_order_book", ticker=ticker, detail="order book is not an object")
    book = payload.get("orderbook_fp")
    if not isinstance(book, dict):
        return KalshiRejection(reason="malformed_order_book", ticker=ticker, detail="orderbook_fp is missing")
    yes = _levels(book.get("yes_dollars"))
    no = _levels(book.get("no_dollars"))
    if isinstance(yes, KalshiRejection):
        yes.ticker = ticker
        return yes
    if isinstance(no, KalshiRejection):
        no.ticker = ticker
        return no
    if not yes or not no:
        return KalshiRejection(
            reason="incomplete_order_book",
            ticker=ticker,
            detail="both YES and NO bids are required to derive asks",
        )
    yes_bid = yes[-1]
    no_bid = no[-1]
    yes_ask = Decimal("1") - no_bid.price_dollars
    no_ask = Decimal("1") - yes_bid.price_dollars
    if not _price(yes_ask) or not _price(no_ask) or not _price(yes_bid.price_dollars) or not _price(no_bid.price_dollars):
        return KalshiRejection(reason="incomplete_order_book", ticker=ticker, detail="derived ask is outside (0, 1)")
    return OrderBookSnapshot(
        ticker=ticker,
        captured_at=ensure_utc(captured_at),
        yes_bids=yes,
        no_bids=no,
        yes_bid_dollars=yes_bid.price_dollars,
        yes_ask_dollars=yes_ask,
        no_bid_dollars=no_bid.price_dollars,
        no_ask_dollars=no_ask,
        yes_bid_size=yes_bid.count_fp,
        yes_ask_size=no_bid.count_fp,
    )


def parse_trades(ticker: str, payload: object) -> tuple[list[TradePrint], list[KalshiRejection]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("trades"), list):
        return [], [KalshiRejection(reason="malformed_trades", ticker=ticker, detail="trades list is missing")]
    prints: list[TradePrint] = []
    rejections: list[KalshiRejection] = []
    for item in payload["trades"]:
        parsed = _trade(ticker, item)
        if isinstance(parsed, KalshiRejection):
            rejections.append(parsed)
        else:
            prints.append(parsed)
    return prints, rejections


def _levels(value: object) -> list[OrderLevel] | KalshiRejection:
    if not isinstance(value, list):
        return KalshiRejection(reason="malformed_order_book", detail="bid ladder is missing")
    levels: list[OrderLevel] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 2:
            return KalshiRejection(reason="malformed_order_book", detail="bid level is not a price and size pair")
        try:
            price = Decimal(str(item[0]))
            count = Decimal(str(item[1]))
        except (InvalidOperation, ValueError):
            return KalshiRejection(reason="malformed_order_book", detail="bid level is not a decimal")
        if count <= 0 or not _price(price):
            return KalshiRejection(reason="malformed_order_book", detail="bid price or size is invalid")
        levels.append(OrderLevel(price_dollars=price, count_fp=count))
    prices = [level.price_dollars for level in levels]
    if prices != sorted(prices):
        return KalshiRejection(reason="malformed_order_book", detail="bid ladder is not sorted ascending")
    return levels


def _trade(ticker: str, item: object) -> TradePrint | KalshiRejection:
    if not isinstance(item, dict):
        return KalshiRejection(reason="malformed_trades", ticker=ticker, detail="trade is not an object")
    trade_id = item.get("trade_id")
    price = item.get("yes_price_dollars")
    count = item.get("count_fp")
    traded = item.get("created_time")
    if not isinstance(trade_id, str) or not trade_id.strip():
        return KalshiRejection(reason="malformed_trades", ticker=ticker, detail="trade_id is missing")
    try:
        yes_price = Decimal(str(price))
        size = Decimal(str(count))
        traded_at = ensure_utc(datetime.fromisoformat(str(traded).replace("Z", "+00:00")))
    except (InvalidOperation, ValueError, TypeError):
        return KalshiRejection(reason="malformed_trades", ticker=ticker, detail=trade_id)
    if not _price(yes_price) or size <= 0:
        return KalshiRejection(reason="malformed_trades", ticker=ticker, detail=trade_id)
    side = item.get("taker_side")
    return TradePrint(
        trade_id=trade_id,
        ticker=ticker,
        traded_at=traded_at,
        yes_price_dollars=yes_price,
        count_fp=size,
        taker_side=side if isinstance(side, str) else None,
    )


def _price(value: Decimal) -> bool:
    return value > 0 and value < 1
