"""Deterministic paper trader. No live orders and no network I/O of its own."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger("radar")

TAKER = "TAKER"
MAKER = "MAKER"
PENDING_ENTRY = "PENDING_ENTRY"
OPEN = "OPEN"
CLOSED_TP = "CLOSED_TP"
CLOSED_SL = "CLOSED_SL"
CLOSED_SETTLED = "CLOSED_SETTLED"
EXPIRED = "EXPIRED"
ENTRY_WINDOW = timedelta(minutes=5)
MIN_SPREAD = 1
MAX_SPREAD = 5
TP_CAP = 99

# strategy_id, tp_cents, sl_cents, modes
ALERT_STRATEGIES: dict[str, tuple[tuple[str, int | None, int | None, tuple[str, ...]], ...]] = {
    "TIER_1": (
        ("T1_HOLD", None, None, (TAKER, MAKER)),
        ("T1_TP10", 10, None, (TAKER, MAKER)),
        ("T1_TP15", 15, None, (TAKER, MAKER)),
        ("T1_TP20", 20, None, (TAKER, MAKER)),
        ("T1_TP20_SL35", 20, 35, (TAKER,)),
    ),
    "SUB_60": (
        ("SUB60_HOLD", None, None, (TAKER, MAKER)),
        ("SUB60_TP15", 15, None, (TAKER, MAKER)),
    ),
}
STOP_CENTS = {
    "T1_TP20_SL35": 35,
    "T1_Q2_BENCH": 30,
    "T1_3PT_FADE": 25,
}
ASYMMETRIC = (
    ("T1_Q2_BENCH", 20, 30),
    ("T1_3PT_FADE", 20, 25),
    ("DOG_SCALP_20C", 15, None),
)


def taker_fee_c(price_cents: int) -> float:
    """Per-contract taker fee in cents, rounded to two decimals."""

    price = price_cents / 100.0
    return round(7.0 * price * (1.0 - price), 2)


def maker_fee_c(price_cents: int) -> float:
    """Maker fills pay no fee in this paper book."""

    del price_cents
    return 0.0


def settlement_fee_c() -> float:
    """Settlement pays no fee."""

    return 0.0


def process_paper_trades(tick_snapshots: list[dict[str, Any]], active_alerts: list[dict[str, Any]], db: Any) -> None:
    """Open new paper rows from this tick's alerts, then update pending and open rows."""

    now = datetime.now(timezone.utc)
    books = _books(tick_snapshots)
    _open_signals(active_alerts, books, db, now)
    _open_asymmetric(books, db, now)
    for row in _live_rows(db):
        book = books.get(str(row.get("game_id") or ""))
        if book is None:
            continue
        quote = _team_quote(book, str(row.get("team") or ""))
        status = str(row.get("status") or "")
        if status == PENDING_ENTRY:
            filled = _update_pending(row, quote, book, db, now)
            if filled is not None and filled.get("status") == OPEN:
                _update_open(filled, quote, db, now)
        elif status == OPEN:
            _update_open(row, quote, db, now)


def settle_paper_trades(game_id: str, winning_team: str, db: Any) -> None:
    """Close remaining open rows at 100 or 0, and expire unfilled maker rows."""

    now = datetime.now(timezone.utc)
    for row in _game_rows(db, game_id):
        status = str(row.get("status") or "")
        if status == PENDING_ENTRY:
            _update(db, row["id"], {"status": EXPIRED})
            continue
        if status != OPEN:
            continue
        fill = _optional_int(row.get("fill_entry_price"))
        if fill is None:
            logger.warning("paper settle skipped id=%s missing fill", row.get("id"))
            continue
        won = str(row.get("team") or "") == winning_team and bool(winning_team)
        exit_price = 100 if won else 0
        entry_fee = _fee(row.get("entry_fee_c"))
        exit_fee = settlement_fee_c()
        _update(
            db,
            row["id"],
            {
                "status": CLOSED_SETTLED,
                "outcome": "WON" if won else "LOST",
                "exit_price": exit_price,
                "exited_at": now.isoformat(),
                "exit_fee_c": exit_fee,
                "net_pnl_c": round(exit_price - fill - entry_fee - exit_fee, 2),
            },
        )


def _open_signals(
    active_alerts: list[dict[str, Any]],
    books: dict[str, dict[str, Any]],
    db: Any,
    now: datetime,
) -> None:
    for alert in active_alerts:
        tier = str(alert.get("tier") or "")
        strategies = ALERT_STRATEGIES.get(tier)
        if not strategies:
            continue
        ask = _optional_int(alert.get("entry_ask"))
        bid = _optional_int(alert.get("entry_bid"))
        if ask is None or bid is None or not _liquid(ask, bid):
            continue
        game_id = str(alert.get("game_id") or "")
        team = str(alert.get("team") or "")
        if not game_id or not team:
            continue
        maker_bid = _optional_int(alert.get("maker_bid"))
        target_maker = maker_bid if maker_bid is not None else bid
        period = _optional_int(alert.get("signal_period"))
        if period is None:
            book = books.get(game_id) or {}
            period = _optional_int(book.get("period")) or 0
        signal_at = _parse_time(alert.get("signal_at")) or now
        existing = _keys_for_game(db, game_id)
        for strategy_id, tp_cents, _sl_cents, modes in strategies:
            for mode in modes:
                key = (strategy_id, game_id, team, mode)
                if key in existing:
                    continue
                _insert(
                    db,
                    _new_row(
                        strategy_id=strategy_id,
                        game_id=game_id,
                        team=team,
                        tier=tier,
                        window_type=alert.get("window_type"),
                        entry_mode=mode,
                        signal_at=signal_at,
                        signal_period=period,
                        ask=ask,
                        target_maker=target_maker,
                        tp_cents=tp_cents,
                        now=now,
                    ),
                )
                existing.add(key)


def _open_asymmetric(books: dict[str, dict[str, Any]], db: Any, now: datetime) -> None:
    for game_id, book in books.items():
        period = _optional_int(book.get("period"))
        if period is None:
            continue
        existing = _keys_for_game(db, game_id)
        for side, team, opponent in _sides(book):
            quote = _team_quote(book, team)
            ask = quote.get("ask")
            bid = quote.get("bid")
            if ask is None or bid is None or not _liquid(ask, bid):
                continue
            open_ask = _optional_int(book.get(f"kalshi_open_{side}_ask"))
            if open_ask is None:
                continue
            for strategy_id, tp_cents, _sl_cents in ASYMMETRIC:
                if not _asymmetric_trigger(strategy_id, book, side, team, opponent, period, open_ask, ask):
                    continue
                key = (strategy_id, game_id, team, TAKER)
                if key in existing:
                    continue
                _insert(
                    db,
                    _new_row(
                        strategy_id=strategy_id,
                        game_id=game_id,
                        team=team,
                        tier="TIER_1" if strategy_id != "DOG_SCALP_20C" else "DOG",
                        window_type=None,
                        entry_mode=TAKER,
                        signal_at=now,
                        signal_period=period,
                        ask=ask,
                        target_maker=ask,
                        tp_cents=tp_cents,
                        now=now,
                    ),
                )
                existing.add(key)


def _asymmetric_trigger(
    strategy_id: str,
    book: dict[str, Any],
    side: str,
    team: str,
    opponent: str,
    period: int,
    open_ask: int,
    live_ask: int,
) -> bool:
    del team
    if strategy_id == "T1_Q2_BENCH":
        starters = _optional_int(book.get(f"{side}_starters_on_court"))
        if starters is None:
            return False
        return open_ask >= 70 and period == 2 and (open_ask - live_ask) >= 10 and starters <= 2
    if strategy_id == "T1_3PT_FADE":
        favorite = _three_line(book.get(f"{side}_3pt"))
        other_side = "home" if side == "away" else "away"
        dog = _three_line(book.get(f"{other_side}_3pt"))
        if favorite is None or dog is None:
            return False
        fav_made, fav_att = favorite
        dog_made, dog_att = dog
        if fav_att <= 0 or dog_att <= 0:
            return False
        fav_pct = 100.0 * fav_made / fav_att
        dog_pct = 100.0 * dog_made / dog_att
        return (
            open_ask >= 70
            and period <= 3
            and (open_ask - live_ask) >= 10
            and fav_att >= 10
            and fav_pct <= 25.0
            and dog_att >= 8
            and dog_pct >= 45.0
        )
    if strategy_id == "DOG_SCALP_20C":
        return 30 <= open_ask <= 49 and period <= 2 and 18 <= live_ask <= 28
    del opponent
    return False


def _new_row(
    *,
    strategy_id: str,
    game_id: str,
    team: str,
    tier: str,
    window_type: Any,
    entry_mode: str,
    signal_at: datetime,
    signal_period: int,
    ask: int,
    target_maker: int,
    tp_cents: int | None,
    now: datetime,
) -> dict[str, Any]:
    if entry_mode == TAKER:
        fill = ask
        return {
            "strategy_id": strategy_id,
            "game_id": game_id,
            "team": team,
            "tier": tier,
            "window_type": window_type,
            "entry_mode": TAKER,
            "status": OPEN,
            "signal_at": signal_at.isoformat(),
            "signal_period": signal_period,
            "target_entry_price": ask,
            "fill_entry_price": fill,
            "filled_at": now.isoformat(),
            "tp_cents": tp_cents,
            "tp_price": _tp_price(fill, tp_cents),
            "max_bid_after": None,
            "min_ask_5m": ask,
            "entry_fee_c": taker_fee_c(fill),
            "exit_fee_c": 0.0,
        }
    return {
        "strategy_id": strategy_id,
        "game_id": game_id,
        "team": team,
        "tier": tier,
        "window_type": window_type,
        "entry_mode": MAKER,
        "status": PENDING_ENTRY,
        "signal_at": signal_at.isoformat(),
        "signal_period": signal_period,
        "target_entry_price": target_maker,
        "fill_entry_price": None,
        "filled_at": None,
        "tp_cents": tp_cents,
        "tp_price": None,
        "max_bid_after": None,
        "min_ask_5m": ask,
        "entry_fee_c": 0.0,
        "exit_fee_c": 0.0,
    }


def _update_pending(
    row: dict[str, Any],
    quote: dict[str, int | None],
    book: dict[str, Any],
    db: Any,
    now: datetime,
) -> dict[str, Any] | None:
    signal_at = _parse_time(row.get("signal_at"))
    if signal_at is None:
        return None
    age = now - signal_at
    ask = quote.get("ask")
    period = _optional_int(book.get("period"))
    signal_period = _optional_int(row.get("signal_period"))
    expired = age > ENTRY_WINDOW or (period is not None and signal_period is not None and period != signal_period)
    payload: dict[str, Any] = {}
    if expired:
        payload["status"] = EXPIRED
        _update(db, row["id"], payload)
        updated = dict(row)
        updated.update(payload)
        return updated
    if ask is not None and age <= ENTRY_WINDOW:
        previous = _optional_int(row.get("min_ask_5m"))
        payload["min_ask_5m"] = ask if previous is None else min(previous, ask)
    target = _optional_int(row.get("target_entry_price"))
    if ask is not None and target is not None and ask <= target:
        tp_cents = _optional_int(row.get("tp_cents"))
        payload.update(
            {
                "status": OPEN,
                "fill_entry_price": target,
                "filled_at": now.isoformat(),
                "entry_fee_c": maker_fee_c(target),
                "tp_price": _tp_price(target, tp_cents),
            }
        )
        _update(db, row["id"], payload)
        updated = dict(row)
        updated.update(payload)
        return updated
    if payload:
        _update(db, row["id"], payload)
        updated = dict(row)
        updated.update(payload)
        return updated
    return None


def _update_open(row: dict[str, Any], quote: dict[str, int | None], db: Any, now: datetime) -> None:
    bid = quote.get("bid")
    if bid is None:
        return
    previous = _optional_int(row.get("max_bid_after"))
    payload: dict[str, Any] = {"max_bid_after": bid if previous is None else max(previous, bid)}
    tp_price = _optional_int(row.get("tp_price"))
    fill = _optional_int(row.get("fill_entry_price"))
    sl_cents = STOP_CENTS.get(str(row.get("strategy_id") or ""))
    if tp_price is not None and fill is not None and bid >= tp_price:
        entry_fee = _fee(row.get("entry_fee_c"))
        exit_fee = 0.0
        payload.update(
            {
                "status": CLOSED_TP,
                "outcome": "WON",
                "exit_price": tp_price,
                "exited_at": now.isoformat(),
                "exit_fee_c": exit_fee,
                "net_pnl_c": round(tp_price - fill - entry_fee - exit_fee, 2),
            }
        )
    elif sl_cents is not None and fill is not None and bid <= fill - sl_cents:
        entry_fee = _fee(row.get("entry_fee_c"))
        exit_fee = taker_fee_c(bid)
        payload.update(
            {
                "status": CLOSED_SL,
                "outcome": "LOST",
                "exit_price": bid,
                "exited_at": now.isoformat(),
                "exit_fee_c": exit_fee,
                "net_pnl_c": round(bid - fill - entry_fee - exit_fee, 2),
            }
        )
    _update(db, row["id"], payload)


def _tp_price(fill: int, tp_cents: int | None) -> int | None:
    if tp_cents is None:
        return None
    return min(fill + tp_cents, TP_CAP)


def _liquid(ask: int, bid: int) -> bool:
    spread = ask - bid
    return MIN_SPREAD <= spread <= MAX_SPREAD


def _books(tick_snapshots: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    books: dict[str, dict[str, Any]] = {}
    for snapshot in tick_snapshots:
        game_id = str(snapshot.get("game_id") or "")
        if game_id:
            books[game_id] = snapshot
    return books


def _sides(book: dict[str, Any]) -> list[tuple[str, str, str]]:
    away = str(book.get("away_team") or "")
    home = str(book.get("home_team") or "")
    sides: list[tuple[str, str, str]] = []
    if away:
        sides.append(("away", away, home))
    if home:
        sides.append(("home", home, away))
    return sides


def _team_quote(book: dict[str, Any], team: str) -> dict[str, int | None]:
    away = str(book.get("away_team") or "")
    home = str(book.get("home_team") or "")
    if team == away:
        side = "away"
    elif team == home:
        side = "home"
    else:
        return {"bid": None, "ask": None}
    return {
        "bid": _optional_int(book.get(f"kalshi_{side}_bid")),
        "ask": _optional_int(book.get(f"kalshi_{side}_ask")),
    }


def _three_line(value: Any) -> tuple[int, int] | None:
    text = str(value or "").strip()
    if not text:
        return None
    if "-" in text and "/" not in text:
        made_text, attempted_text = text.split("-", 1)
    elif "/" in text:
        made_text, rest = text.split("/", 1)
        attempted_text = rest.split("(", 1)[0]
    else:
        return None
    try:
        made = int(made_text.strip())
        attempted = int(attempted_text.strip())
    except ValueError:
        return None
    if made < 0 or attempted < 0:
        return None
    return made, attempted


def _live_rows(db: Any) -> list[dict[str, Any]]:
    response = db.table("paper_trades").select("*").in_("status", [PENDING_ENTRY, OPEN]).execute()
    return _data(response)


def _game_rows(db: Any, game_id: str) -> list[dict[str, Any]]:
    response = (
        db.table("paper_trades")
        .select("*")
        .eq("game_id", game_id)
        .in_("status", [PENDING_ENTRY, OPEN])
        .execute()
    )
    return _data(response)


def _keys_for_game(db: Any, game_id: str) -> set[tuple[str, str, str, str]]:
    response = db.table("paper_trades").select("strategy_id,game_id,team,entry_mode").eq("game_id", game_id).execute()
    keys: set[tuple[str, str, str, str]] = set()
    for row in _data(response):
        keys.add(
            (
                str(row.get("strategy_id") or ""),
                str(row.get("game_id") or ""),
                str(row.get("team") or ""),
                str(row.get("entry_mode") or ""),
            )
        )
    return keys


def _insert(db: Any, row: dict[str, Any]) -> None:
    try:
        db.table("paper_trades").insert(row).execute()
    except Exception as exc:
        text = str(exc).lower()
        if "duplicate" in text or "23505" in text or "unique" in text:
            return
        raise


def _update(db: Any, row_id: Any, payload: dict[str, Any]) -> None:
    db.table("paper_trades").update(payload).eq("id", row_id).execute()


def _data(response: Any) -> list[dict[str, Any]]:
    data = getattr(response, "data", None)
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _fee(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value)


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
