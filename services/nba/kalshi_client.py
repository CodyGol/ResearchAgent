"""One public Kalshi read for the radar tick. A failure returns no books and never raises."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from services.nba.team_state import canonical_tricode

logger = logging.getLogger("radar.kalshi")

MARKETS_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"
ORDERBOOK_URL = "https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}/orderbook"
TIMEOUT_SECONDS = 4.0
ORDERBOOK_TIMEOUT_SECONDS = 2.0
_TICKER = re.compile(
    r"^KXNBAGAME-(?P<yy>\d{2})(?P<mon>[A-Z]{3})(?P<dd>\d{2})(?P<left>[A-Z]{3})(?P<right>[A-Z]{3})-(?P<yes>[A-Z]{3})$"
)
_MONTHS = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

BookKey = tuple[date, frozenset[str]]


@dataclass(frozen=True)
class SideQuote:
    ticker: str
    team: str
    yes_bid: int | None
    yes_ask: int | None
    last_price: int | None
    volume: int | None
    open_interest: int | None


@dataclass(frozen=True)
class GameBook:
    """Both moneyline contracts for one NBA game date."""

    game_date: date
    sides: dict[str, SideQuote]

    def fields(self, away: str, home: str) -> dict[str, Any]:
        away_side = self.sides.get(canonical_tricode(away))
        home_side = self.sides.get(canonical_tricode(home))
        volumes = [side.volume for side in (away_side, home_side) if side is not None and side.volume is not None]
        interest = [
            side.open_interest
            for side in (away_side, home_side)
            if side is not None and side.open_interest is not None
        ]
        return {
            "kalshi_away_ticker": None if away_side is None else away_side.ticker,
            "kalshi_away_bid": None if away_side is None else away_side.yes_bid,
            "kalshi_away_ask": None if away_side is None else away_side.yes_ask,
            "kalshi_home_ticker": None if home_side is None else home_side.ticker,
            "kalshi_home_bid": None if home_side is None else home_side.yes_bid,
            "kalshi_home_ask": None if home_side is None else home_side.yes_ask,
            "kalshi_volume": None if not volumes else sum(volumes),
            "kalshi_open_interest": None if not interest else sum(interest),
        }


def fetch_nba_books() -> dict[BookKey, GameBook]:
    """Open KXNBAGAME markets, one request. An HTTP or parse failure returns an empty book."""

    try:
        with httpx.Client(timeout=httpx.Timeout(TIMEOUT_SECONDS)) as client:
            payload = _get_markets(client)
    except Exception as exc:
        logger.warning("kalshi nba markets unavailable: %s", exc)
        return {}
    markets = payload.get("markets") if isinstance(payload, dict) else None
    if not isinstance(markets, list):
        logger.warning("kalshi nba markets payload had no markets list")
        return {}
    if isinstance(payload, dict) and payload.get("cursor"):
        logger.warning("kalshi nba markets page was truncated at %s rows", len(markets))
    return parse_nba_books(markets)


def _get_markets(client: httpx.Client) -> dict:
    """One markets page. A fast 429 or 5xx is retried once. A timeout is not."""

    params = {"series_ticker": "KXNBAGAME", "status": "open", "limit": 200}
    headers = {"Accept": "application/json"}
    response: httpx.Response | None = None
    for attempt in range(2):
        response = client.get(MARKETS_URL, params=params, headers=headers)
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 0:
                time.sleep(0.25)
                continue
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("kalshi markets payload was not an object")
        return payload
    if response is None:
        raise RuntimeError("kalshi markets request did not run")
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("kalshi markets payload was not an object")
    return payload


def parse_nba_books(markets: list[object]) -> dict[BookKey, GameBook]:
    """Group moneyline contracts by game date and the two teams. Prices are cents."""

    found: dict[BookKey, dict[str, SideQuote]] = {}
    for market in markets:
        quote = _side_quote(market)
        if quote is None:
            continue
        parsed = _TICKER.fullmatch(quote.ticker)
        if parsed is None:
            continue
        played = _ticker_date(parsed.group("yy"), parsed.group("mon"), parsed.group("dd"))
        left = canonical_tricode(parsed.group("left"))
        right = canonical_tricode(parsed.group("right"))
        if played is None or not left or not right or quote.team not in {left, right}:
            continue
        found.setdefault((played, frozenset({left, right})), {})[quote.team] = quote
    return {
        key: GameBook(game_date=key[0], sides=sides)
        for key, sides in found.items()
        if sides
    }


def get_kalshi_orderbook(ticker: str) -> list[tuple[int, int]] | None:
    """YES bid ladder as ``(price_cents, contracts)``. Any failure returns None."""

    if not ticker:
        return None
    url = ORDERBOOK_URL.format(ticker=ticker)
    try:
        with httpx.Client(timeout=httpx.Timeout(ORDERBOOK_TIMEOUT_SECONDS)) as client:
            response = client.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        logger.warning("kalshi orderbook unavailable ticker=%s: %s", ticker, exc)
        return None
    levels = parse_yes_bids(payload)
    return levels or None


def parse_yes_bids(payload: object) -> list[tuple[int, int]]:
    """YES bids from ``orderbook_fp.yes_dollars``, otherwise the legacy cent ladder."""

    if not isinstance(payload, dict):
        return []
    fixed = payload.get("orderbook_fp")
    if isinstance(fixed, dict) and isinstance(fixed.get("yes_dollars"), list):
        return _bid_levels(fixed["yes_dollars"], dollars=True)
    book = payload.get("orderbook")
    if isinstance(book, dict) and isinstance(book.get("yes"), list):
        return _bid_levels(book["yes"], dollars=False)
    return []


def quote_for(books: dict[BookKey, GameBook], away: str, home: str, game_date: str | None) -> dict[str, Any]:
    """Home and away cents for one slate game. A missing date or pair returns nothing."""

    played = _iso_date(game_date)
    if played is None or not away or not home:
        return {}
    book = books.get((played, frozenset({canonical_tricode(away), canonical_tricode(home)})))
    if book is None:
        return {}
    return book.fields(away, home)


def _side_quote(market: object) -> SideQuote | None:
    if not isinstance(market, dict):
        return None
    ticker = market.get("ticker") if isinstance(market.get("ticker"), str) else ""
    parsed = _TICKER.fullmatch(ticker)
    if parsed is None:
        return None
    team = canonical_tricode(parsed.group("yes"))
    if not team:
        return None
    return SideQuote(
        ticker=ticker,
        team=team,
        yes_bid=_cents(market.get("yes_bid"), market.get("yes_bid_dollars")),
        yes_ask=_cents(market.get("yes_ask"), market.get("yes_ask_dollars")),
        last_price=_cents(market.get("last_price"), market.get("last_price_dollars")),
        volume=_contracts(market.get("volume_fp"), market.get("volume")),
        open_interest=_contracts(market.get("open_interest_fp"), market.get("open_interest")),
    )


def _cents(raw: object, dollars: object) -> int | None:
    """Integer cents win. The public API currently sends the same price as a 0–1 dollar string."""

    parsed = _in_cents(raw)
    if parsed is not None:
        return parsed
    dollar = _number(dollars)
    if dollar is None or not 0 <= dollar <= 1:
        return None
    return int(round(dollar * 100))


def _in_cents(value: object) -> int | None:
    number = _number(value)
    if number is None or not 0 <= number <= 100:
        return None
    return int(round(number))


def _contracts(fractional: object, raw: object) -> int | None:
    """Fixed-point string first, then the legacy number. Missing or unparseable is None."""

    parsed = _count(fractional)
    if parsed is not None:
        return parsed
    return _count(raw)


def _count(value: object) -> int | None:
    number = _number(value)
    if number is None or number < 0 or number != number or number in {float("inf"), float("-inf")}:
        return None
    return int(round(number))


def _number(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _ticker_date(year: str, month: str, day: str) -> date | None:
    month_number = _MONTHS.get(month)
    if month_number is None:
        return None
    try:
        return date(2000 + int(year), month_number, int(day))
    except ValueError:
        return None


def _bid_levels(rows: list[object], *, dollars: bool) -> list[tuple[int, int]]:
    levels: list[tuple[int, int]] = []
    for item in rows:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        price = _bid_cents(item[0], dollars=dollars)
        size = _count(item[1])
        if price is None or size is None or size <= 0 or not 1 <= price <= 99:
            continue
        levels.append((price, size))
    return levels


def _bid_cents(value: object, *, dollars: bool) -> int | None:
    number = _number(value)
    if number is None:
        return None
    cents = number * 100 if dollars else number
    if not 0 <= cents <= 100:
        return None
    return int(round(cents))


def _iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None
