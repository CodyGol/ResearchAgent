"""Join one NBA schedule, its sportsbook moneylines, and its Kalshi contracts.

The three stores meet on sports_events.id. Synthetic fixture prices are not read.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from domain.sports import SportsEvent
from services.kalshi.client import KalshiRejection, OrderBookSnapshot, parse_orderbook, parse_trades
from services.kalshi.match import MatchRejection, match_contract
from services.kalshi.store import MemoryKalshiStore
from services.nba.schedule import ScheduleParse, ScheduleRejection, parse_nba_schedule
from services.sports.odds_api import NbaOddsPreparation, NbaOddsRejection, assess_nba_moneylines
from services.sports.quality import DEFAULT_CLOCK_SKEW_TOLERANCE
from services.sports.store import MemoryQuoteStore, PersistenceUnavailable, QuoteStore


class FoundationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[str] = Field(default_factory=list)
    quote_ids: list[str] = Field(default_factory=list)
    contract_tickers: list[str] = Field(default_factory=list)
    executable_yes_ask: dict[str, str] = Field(default_factory=dict)
    last_trade_yes: dict[str, str] = Field(default_factory=dict)
    schedule_rejections: list[ScheduleRejection] = Field(default_factory=list)
    odds_rejections: list[NbaOddsRejection] = Field(default_factory=list)
    contract_rejections: list[MatchRejection] = Field(default_factory=list)
    book_rejections: list[KalshiRejection] = Field(default_factory=list)
    persistence_error: str | None = None


def upsert_canonical_events(store: QuoteStore, events: list[SportsEvent]) -> list[ScheduleRejection]:
    """Update a known game id in place. A second id for the same key is rejected."""

    existing = {event.canonical_key: event.id for event in store.load().events if event.canonical_key}
    accepted: list[SportsEvent] = []
    rejections: list[ScheduleRejection] = []
    for event in events:
        other = existing.get(event.canonical_key)
        if other is not None and other != event.id:
            rejections.append(
                ScheduleRejection(
                    reason="duplicate_game",
                    game_id=event.provider_ids.get("nba"),
                    detail=f"canonical key already belongs to {other}",
                )
            )
            continue
        accepted.append(event)
        existing[event.canonical_key] = event.id
    if accepted:
        store.upsert_events(accepted)
    return rejections


def connect_recorded_game(
    *,
    schedule_document: object,
    odds_payload: list[object],
    market: object,
    orderbook: object,
    trades: object,
    quote_store: QuoteStore | None = None,
    kalshi_store: MemoryKalshiStore | None = None,
    now: datetime,
    max_age: timedelta,
    expected_series: str = "KXNBAGAME",
    captured_at: datetime | None = None,
) -> FoundationReport:
    """Persist one recorded provider trio. Callers supply the payloads. This does not fetch."""

    quotes = quote_store if quote_store is not None else MemoryQuoteStore()
    kalshi = kalshi_store if kalshi_store is not None else MemoryKalshiStore()
    parsed: ScheduleParse = parse_nba_schedule(schedule_document)
    report = FoundationReport(schedule_rejections=list(parsed.rejections))
    try:
        report.schedule_rejections.extend(upsert_canonical_events(quotes, parsed.events))
        stored = [event for event in quotes.load().events if event.sport.value == "nba"]
        odds: NbaOddsPreparation = assess_nba_moneylines(odds_payload, stored, now=now, max_age=max_age)
        report.odds_rejections.extend(odds.rejections)
        if odds.quotes:
            written = quotes.append_quotes(odds.quotes, ingested_at=now)
            report.quote_ids.extend(written.persisted_ids)
        report.events = [event.id for event in quotes.load().events if event.sport.value == "nba"]
        _connect_contract(
            report,
            market=market,
            orderbook=orderbook,
            trades=trades,
            events=quotes.load().events,
            kalshi=kalshi,
            now=now,
            max_age=max_age,
            expected_series=expected_series,
            captured_at=captured_at or now,
        )
    except PersistenceUnavailable as exc:
        report.persistence_error = str(exc)
    return report


def _connect_contract(
    report: FoundationReport,
    *,
    market: object,
    orderbook: object,
    trades: object,
    events: list[SportsEvent],
    kalshi: MemoryKalshiStore,
    now: datetime,
    max_age: timedelta,
    expected_series: str,
    captured_at: datetime,
) -> None:
    matched = match_contract(market, events, expected_series=expected_series)
    if isinstance(matched, MatchRejection):
        report.contract_rejections.append(matched)
        kalshi.insert_rejection(matched, observed_at=now)
        return
    book = parse_orderbook(matched.ticker, orderbook, captured_at=captured_at)
    if isinstance(book, KalshiRejection):
        report.book_rejections.append(book)
        return
    if captured_at - now > DEFAULT_CLOCK_SKEW_TOLERANCE or now - captured_at > max_age:
        report.book_rejections.append(KalshiRejection(reason="stale_book", ticker=matched.ticker))
        return
    kalshi.insert_contract(matched, discovered_at=now)
    kalshi.insert_book(book, ingested_at=now)
    prints, trade_rejections = parse_trades(matched.ticker, trades)
    report.book_rejections.extend(trade_rejections)
    for trade in prints:
        kalshi.insert_trade(trade, ingested_at=now)
        report.last_trade_yes[matched.ticker] = format(trade.yes_price_dollars, "f")
    report.contract_tickers.append(matched.ticker)
    report.executable_yes_ask[matched.ticker] = format(book.yes_ask_dollars, "f")


def book_is_unchanged(store: MemoryKalshiStore, book: OrderBookSnapshot) -> bool:
    row = store.books.get(book.snapshot_key())
    return row is not None and row["depth"] == _depth(book)


def _depth(book: OrderBookSnapshot) -> dict[str, list[list[str]]]:
    return {
        "yes_dollars": [[format(level.price_dollars, "f"), format(level.count_fp, "f")] for level in book.yes_bids],
        "no_dollars": [[format(level.price_dollars, "f"), format(level.count_fp, "f")] for level in book.no_bids],
    }
