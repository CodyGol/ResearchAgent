"""Paper-trader rules: dedupe, liquidity, fills, expiry, take-profit, and settlement."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from services.nba.paper_trader import (
    maker_fee_c,
    process_paper_trades,
    settle_paper_trades,
    taker_fee_c,
)

NOW = datetime.now(timezone.utc)


class FakePaperDB:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.next_id = 0

    def table(self, name: str) -> "_Query":
        assert name == "paper_trades"
        return _Query(self)


class _Query:
    def __init__(self, store: FakePaperDB) -> None:
        self.store = store
        self.filters: list[tuple[str, Any]] = []
        self.in_filter: tuple[str, set[Any]] | None = None
        self.op = "select"
        self.payload: dict[str, Any] | None = None

    def select(self, *_columns: str) -> "_Query":
        self.op = "select"
        return self

    def insert(self, row: dict[str, Any]) -> "_Query":
        self.op = "insert"
        self.payload = dict(row)
        return self

    def update(self, payload: dict[str, Any]) -> "_Query":
        self.op = "update"
        self.payload = dict(payload)
        return self

    def eq(self, key: str, value: Any) -> "_Query":
        self.filters.append((key, value))
        return self

    def in_(self, key: str, values: list[Any]) -> "_Query":
        self.in_filter = (key, set(values))
        return self

    def execute(self) -> SimpleNamespace:
        if self.op == "insert":
            assert self.payload is not None
            key = (
                self.payload["strategy_id"],
                self.payload["game_id"],
                self.payload["team"],
                self.payload["entry_mode"],
            )
            if any(
                (row["strategy_id"], row["game_id"], row["team"], row["entry_mode"]) == key
                for row in self.store.rows
            ):
                raise RuntimeError("duplicate key value violates unique constraint")
            self.store.next_id += 1
            row = dict(self.payload)
            row["id"] = self.store.next_id
            self.store.rows.append(row)
            return SimpleNamespace(data=[dict(row)])
        matched = [row for row in self.store.rows if self._matches(row)]
        if self.op == "update":
            assert self.payload is not None
            for row in matched:
                row.update(self.payload)
            return SimpleNamespace(data=[dict(row) for row in matched])
        return SimpleNamespace(data=[dict(row) for row in matched])

    def _matches(self, row: dict[str, Any]) -> bool:
        if any(row.get(key) != value for key, value in self.filters):
            return False
        if self.in_filter and row.get(self.in_filter[0]) not in self.in_filter[1]:
            return False
        return True


def _alert(**overrides: Any) -> dict[str, Any]:
    alert = {
        "game_id": "g1",
        "team": "BOS",
        "tier": "TIER_1",
        "window_type": "HALFTIME",
        "entry_ask": 40,
        "entry_bid": 38,
        "maker_bid": 39,
        "signal_period": 2,
        "signal_at": NOW.isoformat(),
    }
    alert.update(overrides)
    return alert


def _snapshot(**overrides: Any) -> dict[str, Any]:
    snapshot = {
        "game_id": "g1",
        "period": 2,
        "away_team": "BOS",
        "home_team": "NYK",
        "kalshi_away_bid": 38,
        "kalshi_away_ask": 40,
        "kalshi_home_bid": 58,
        "kalshi_home_ask": 60,
    }
    snapshot.update(overrides)
    return snapshot


def _by_mode(db: FakePaperDB, strategy_id: str, mode: str) -> dict[str, Any]:
    found = [row for row in db.rows if row["strategy_id"] == strategy_id and row["entry_mode"] == mode]
    assert len(found) == 1
    return found[0]


def test_fee_helpers_match_the_frozen_cent_math() -> None:
    assert taker_fee_c(50) == 1.75
    assert taker_fee_c(40) == 1.68
    assert maker_fee_c(40) == 0.0


def test_duplicate_signal_does_not_open_a_second_row() -> None:
    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert()], db)
    process_paper_trades([_snapshot()], [_alert()], db)
    assert len(db.rows) == 8
    assert {(row["strategy_id"], row["entry_mode"]) for row in db.rows} == {
        ("T1_HOLD", "TAKER"),
        ("T1_HOLD", "MAKER"),
        ("T1_TP10", "TAKER"),
        ("T1_TP10", "MAKER"),
        ("T1_TP15", "TAKER"),
        ("T1_TP15", "MAKER"),
        ("T1_TP20", "TAKER"),
        ("T1_TP20", "MAKER"),
    }


def test_wide_or_locked_book_is_skipped() -> None:
    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert(entry_ask=40, entry_bid=40)], db)
    process_paper_trades([_snapshot()], [_alert(entry_ask=46, entry_bid=40)], db)
    assert db.rows == []


def test_taker_fills_immediately_and_maker_waits_for_the_ask() -> None:
    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert()], db)
    taker = _by_mode(db, "T1_TP15", "TAKER")
    maker = _by_mode(db, "T1_TP15", "MAKER")
    assert taker["status"] == "OPEN"
    assert taker["fill_entry_price"] == 40
    assert taker["entry_fee_c"] == taker_fee_c(40)
    assert taker["tp_price"] == 55
    assert maker["status"] == "PENDING_ENTRY"
    assert maker["target_entry_price"] == 39
    assert maker["fill_entry_price"] is None

    process_paper_trades([_snapshot(kalshi_away_ask=39, kalshi_away_bid=37)], [], db)
    maker = _by_mode(db, "T1_TP15", "MAKER")
    assert maker["status"] == "OPEN"
    assert maker["fill_entry_price"] == 39
    assert maker["entry_fee_c"] == 0.0
    assert maker["tp_price"] == 54


def test_maker_expires_after_five_minutes_or_a_period_change() -> None:
    db = FakePaperDB()
    stale = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()
    process_paper_trades([_snapshot()], [_alert(signal_at=stale)], db)
    process_paper_trades([_snapshot()], [], db)
    assert _by_mode(db, "T1_HOLD", "MAKER")["status"] == "EXPIRED"
    assert _by_mode(db, "T1_HOLD", "TAKER")["status"] == "OPEN"

    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert()], db)
    process_paper_trades([_snapshot(period=3)], [], db)
    assert _by_mode(db, "T1_HOLD", "MAKER")["status"] == "EXPIRED"


def test_take_profit_closes_before_settlement() -> None:
    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert()], db)
    process_paper_trades([_snapshot(kalshi_away_bid=55, kalshi_away_ask=56)], [], db)
    taker = _by_mode(db, "T1_TP15", "TAKER")
    hold = _by_mode(db, "T1_HOLD", "TAKER")
    assert taker["status"] == "CLOSED_TP"
    assert taker["exit_price"] == 55
    assert taker["exit_fee_c"] == 0.0
    assert float(taker["net_pnl_c"]) == round(55 - 40 - taker_fee_c(40), 2)
    assert hold["status"] == "OPEN"
    settle_paper_trades("g1", "BOS", db)
    assert _by_mode(db, "T1_TP15", "TAKER")["status"] == "CLOSED_TP"
    assert _by_mode(db, "T1_HOLD", "TAKER")["status"] == "CLOSED_SETTLED"
    assert _by_mode(db, "T1_HOLD", "TAKER")["outcome"] == "WON"


def test_settlement_pnl_and_unfilled_maker_expiry() -> None:
    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert()], db)
    settle_paper_trades("g1", "NYK", db)
    taker = _by_mode(db, "T1_HOLD", "TAKER")
    maker = _by_mode(db, "T1_HOLD", "MAKER")
    assert taker["status"] == "CLOSED_SETTLED"
    assert taker["outcome"] == "LOST"
    assert taker["exit_price"] == 0
    assert float(taker["net_pnl_c"]) == round(0 - 40 - taker_fee_c(40), 2)
    assert maker["status"] == "EXPIRED"
    assert maker["fill_entry_price"] is None

    db = FakePaperDB()
    process_paper_trades([_snapshot()], [_alert(tier="SUB_60")], db)
    assert {row["strategy_id"] for row in db.rows} == {"SUB60_HOLD", "SUB60_TP15"}
    settle_paper_trades("g1", "BOS", db)
    won = _by_mode(db, "SUB60_HOLD", "TAKER")
    assert won["outcome"] == "WON"
    assert won["exit_price"] == 100
    assert float(won["net_pnl_c"]) == round(100 - 40 - taker_fee_c(40), 2)
