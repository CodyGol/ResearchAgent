"""Read-only Kalshi fetch for the NBA collector and refresh. Public endpoints only."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from domain.sports import SportsEvent
from services.kalshi.client import get_json, markets_url, orderbook_url, trades_url
from services.kalshi.match import ContractMatch
from services.nba.prospective import resolve_contract

MAX_MARKET_PAGES = 3


def fetch_kalshi(
    events: list[SportsEvent],
    enabled: bool,
) -> tuple[dict[str, list[ContractMatch]], dict[str, object], dict[str, object], int]:
    from config import settings

    if not enabled or not events:
        return {}, {}, {}, 0
    contracts: dict[str, list[ContractMatch]] = {}
    pages = 0
    cursor = ""
    markets: list[object] = []
    while pages < MAX_MARKET_PAGES:
        url = markets_url(settings.kalshi_nba_series, origin=settings.kalshi_api_base)
        if cursor:
            url = f"{url}&cursor={quote(cursor)}"
        try:
            document = get_json(url, 30)
        except (httpx.HTTPError, ValueError):
            break
        pages += 1
        batch = document.get("markets") if isinstance(document, dict) else None
        if isinstance(batch, list):
            markets.extend(batch)
        cursor = document.get("cursor") if isinstance(document, dict) and isinstance(document.get("cursor"), str) else ""
        if not cursor:
            break
    for market in markets:
        matched = resolve_contract(market, events, expected_series=settings.kalshi_nba_series)
        if isinstance(matched, ContractMatch):
            game_id = matched.sports_event_id.removeprefix("evt_nba_")
            contracts.setdefault(game_id, []).append(matched)
    books: dict[str, object] = {}
    trades: dict[str, object] = {}
    calls = pages
    for contract in (item for group in contracts.values() for item in group):
        books[contract.ticker] = _public_json(orderbook_url(contract.ticker, origin=settings.kalshi_api_base))
        trades[contract.ticker] = _public_json(trades_url(contract.ticker, origin=settings.kalshi_api_base))
        calls += 2
    return contracts, books, trades, calls


def _public_json(url: str) -> object:
    try:
        return get_json(url, 30)
    except (httpx.HTTPError, ValueError):
        return {"error": "request_failed"}
