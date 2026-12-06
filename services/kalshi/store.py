"""Append-only Kalshi snapshots. Rows are inserted. They are not updated."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from domain.sports import ensure_utc
from services.kalshi.client import OrderBookSnapshot, TradePrint
from services.kalshi.match import ContractMatch, MatchRejection
from services.sports.store import PersistenceUnavailable, safe_db_error

KALSHI_SCHEMA_PROBES = (
    ("kalshi_contracts", "ticker,sports_event_id,yes_team_id,rules_primary,discovered_at"),
    ("kalshi_book_snapshots", "id,snapshot_key,contract_ticker,captured_at,ingested_at,depth"),
    ("kalshi_trade_snapshots", "trade_id,contract_ticker,traded_at,ingested_at,yes_price_dollars"),
    ("kalshi_match_rejections", "id,contract_ticker,reason,observed_at"),
)


class KalshiWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persisted: int = 0
    duplicates: int = 0


class MemoryKalshiStore:
    """Test double. A broken store raises before any insert."""

    def __init__(self, *, broken: bool = False) -> None:
        self.broken = broken
        self.contracts: dict[str, dict[str, object]] = {}
        self.books: dict[str, dict[str, object]] = {}
        self.trades: dict[str, dict[str, object]] = {}
        self.rejections: list[dict[str, object]] = []

    def insert_contract(self, match: ContractMatch, *, discovered_at: datetime) -> KalshiWrite:
        self._guard()
        if match.ticker in self.contracts:
            return KalshiWrite(duplicates=1)
        self.contracts[match.ticker] = _contract_row(match, discovered_at)
        return KalshiWrite(persisted=1)

    def insert_book(self, book: OrderBookSnapshot, *, ingested_at: datetime) -> KalshiWrite:
        self._guard()
        key = book.snapshot_key()
        if key in self.books:
            return KalshiWrite(duplicates=1)
        self.books[key] = _book_row(book, ingested_at)
        return KalshiWrite(persisted=1)

    def insert_trade(self, trade: TradePrint, *, ingested_at: datetime) -> KalshiWrite:
        self._guard()
        if trade.trade_id in self.trades:
            return KalshiWrite(duplicates=1)
        self.trades[trade.trade_id] = _trade_row(trade, ingested_at)
        return KalshiWrite(persisted=1)

    def insert_rejection(self, rejection: MatchRejection, *, observed_at: datetime) -> None:
        self._guard()
        self.rejections.append(
            {
                "contract_ticker": rejection.ticker,
                "event_ticker": rejection.event_ticker,
                "reason": rejection.reason,
                "observed_at": ensure_utc(observed_at).isoformat(),
                "detail": {"detail": rejection.detail},
            }
        )

    def _guard(self) -> None:
        if self.broken:
            raise PersistenceUnavailable("Kalshi storage is unavailable. Nothing was written.")


def _contract_row(match: ContractMatch, discovered_at: datetime) -> dict[str, object]:
    return {
        "ticker": match.ticker,
        "event_ticker": match.event_ticker,
        "series_ticker": match.series_ticker,
        "sports_event_id": match.sports_event_id,
        "yes_team_id": match.yes_team_id,
        "no_team_id": match.no_team_id,
        "game_date": match.game_date.isoformat(),
        "status": match.status,
        "rules_primary": match.rules_primary,
        "rules_secondary": match.rules_secondary,
        "close_time": None if match.close_time is None else ensure_utc(match.close_time).isoformat(),
        "discovered_at": ensure_utc(discovered_at).isoformat(),
    }


def _money(value: Decimal) -> str:
    return format(value, "f")


def _book_row(book: OrderBookSnapshot, ingested_at: datetime) -> dict[str, object]:
    return {
        "id": book.snapshot_key()[:32],
        "snapshot_key": book.snapshot_key(),
        "contract_ticker": book.ticker,
        "captured_at": ensure_utc(book.captured_at).isoformat(),
        "ingested_at": ensure_utc(ingested_at).isoformat(),
        "yes_bid_dollars": _money(book.yes_bid_dollars),
        "yes_ask_dollars": _money(book.yes_ask_dollars),
        "no_bid_dollars": _money(book.no_bid_dollars),
        "no_ask_dollars": _money(book.no_ask_dollars),
        "yes_bid_size": _money(book.yes_bid_size),
        "yes_ask_size": _money(book.yes_ask_size),
        "depth": {
            "yes_dollars": [[_money(level.price_dollars), _money(level.count_fp)] for level in book.yes_bids],
            "no_dollars": [[_money(level.price_dollars), _money(level.count_fp)] for level in book.no_bids],
        },
        "source": "kalshi_orderbook_fp",
    }


def _trade_row(trade: TradePrint, ingested_at: datetime) -> dict[str, object]:
    return {
        "trade_id": trade.trade_id,
        "contract_ticker": trade.ticker,
        "traded_at": ensure_utc(trade.traded_at).isoformat(),
        "ingested_at": ensure_utc(ingested_at).isoformat(),
        "yes_price_dollars": _money(trade.yes_price_dollars),
        "count_fp": _money(trade.count_fp),
        "taker_side": trade.taker_side,
    }


def probe_message(exc: Exception) -> str:
    return (
        "Kalshi tables are missing or incompatible with migration 005. "
        "Apply db/migrations/005_kalshi_markets.sql in the Supabase SQL editor. "
        f"Nothing was written. Detail: {safe_db_error(exc)}"
    )
