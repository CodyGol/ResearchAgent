"""Dead-ball windows, entry gates, and the overnight tick."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from services.nba import radar
from services.nba.deadball import (
    SUB_60,
    TIER_1,
    EntrySignal,
    SentMark,
    SideLine,
    alert_tier,
    clock_seconds,
    deadball_window,
    format_entry,
    format_final,
    maker_savings,
    near_tip,
    needs_final_grade,
    next_entry_key,
    qualify_side,
    queue_depth,
    settlement,
)
from services.nba.kalshi_fees import kalshi_fee
from services.nba.radar import key_is_service_role

NOW = datetime(2026, 12, 16, 2, 0, tzinfo=timezone.utc)


def _jwt(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"header.{body}.sig"


def test_service_role_claim() -> None:
    assert key_is_service_role(_jwt({"role": "service_role"}))
    assert not key_is_service_role(_jwt({"role": "anon"}))
    assert not key_is_service_role("not-a-jwt")


def test_clock_and_near_tip() -> None:
    assert clock_seconds("7:51") == 471
    assert clock_seconds("0:00") == 0
    assert clock_seconds("") is None
    assert clock_seconds("nope") is None
    assert near_tip("pre", NOW + timedelta(minutes=30), NOW)
    assert not near_tip("pre", NOW + timedelta(hours=2), NOW)
    assert not near_tip("in", NOW, NOW)
    assert not near_tip("pre", None, NOW)


def test_windows_prefer_final_then_period_end_over_timeout() -> None:
    common = dict(
        espn_state="in",
        completed=False,
        last_play="Official timeout",
        previous_period=1,
        previous_clock="0:00",
        clock_text="0:00",
    )
    assert deadball_window(status_name="STATUS_FINAL", period=4, clock_seconds_value=0, **common) == "FINAL"
    assert deadball_window(status_name="STATUS_HALFTIME", period=2, clock_seconds_value=0, **common) == "HALFTIME"
    assert deadball_window(status_name="STATUS_END_PERIOD", period=3, clock_seconds_value=0, **common) == "END_Q3"
    assert deadball_window(status_name="STATUS_END_PERIOD", period=1, clock_seconds_value=0, **common) == "END_Q1"
    assert (
        deadball_window(
            status_name="STATUS_IN_PROGRESS",
            period=2,
            clock_seconds_value=400,
            espn_state="in",
            completed=False,
            last_play="Official timeout",
            previous_period=2,
            previous_clock="6:40",
            clock_text="6:40",
        )
        == "TIMEOUT"
    )
    assert (
        deadball_window(
            status_name="STATUS_IN_PROGRESS",
            period=4,
            clock_seconds_value=30,
            espn_state="in",
            completed=False,
            last_play="Official timeout",
            previous_period=4,
            previous_clock="0:30",
            clock_text="0:30",
        )
        is None
    )


def test_blank_clock_does_not_end_the_quarter() -> None:
    common = dict(
        espn_state="in",
        completed=False,
        last_play="",
        previous_period=None,
        previous_clock=None,
        clock_text="",
    )
    assert deadball_window(status_name="STATUS_IN_PROGRESS", period=1, clock_seconds_value=None, **common) is None
    assert deadball_window(status_name="STATUS_IN_PROGRESS", period=3, clock_seconds_value=None, **common) is None
    assert deadball_window(status_name="STATUS_IN_PROGRESS", period=1, clock_seconds_value=0, **common) is None
    assert deadball_window(status_name="STATUS_IN_PROGRESS", period=3, clock_seconds_value=0, **common) is None
    assert deadball_window(status_name="STATUS_END_PERIOD", period=1, clock_seconds_value=None, **common) == "END_Q1"
    assert deadball_window(status_name="STATUS_END_PERIOD", period=3, clock_seconds_value=None, **common) == "END_Q3"
    assert qualify_side(close_ask=70, entry_ask=55, entry_bid=53, open_interest=5000) == (54, 2, 15, 5000)
    assert qualify_side(close_ask=70, entry_ask=54, entry_bid=52, open_interest=5000) == (53, 2, 16, 5000)
    assert qualify_side(close_ask=70, entry_ask=24, entry_bid=22, open_interest=9000) is None
    assert qualify_side(close_ask=70, entry_ask=56, entry_bid=54, open_interest=9000) is None
    assert qualify_side(close_ask=68, entry_ask=54, entry_bid=52, open_interest=9000) is None
    assert qualify_side(close_ask=70, entry_ask=54, entry_bid=50, open_interest=9000) is None
    assert qualify_side(close_ask=70, entry_ask=54, entry_bid=52, open_interest=4999) is None
    assert qualify_side(close_ask=None, entry_ask=54, entry_bid=52, open_interest=9000) is None

    sent: list[SentMark] = []
    assert next_entry_key(sent, "g", "BOS", 40) == "g:BOS:1"
    sent.append(SentMark("g:BOS:1", "g", "BOS", 48, "TIMEOUT"))
    assert next_entry_key(sent, "g", "BOS", 41) is None
    assert next_entry_key(sent, "g", "BOS", 40) == "g:BOS:2"
    sent.append(SentMark("g:NYK:1", "g", "NYK", 50, "END_Q1"))
    assert next_entry_key(sent, "g", "BOS", 30) is None
    assert needs_final_grade(sent, "g")
    sent.append(SentMark("g:FINAL", "g", "FINAL", None, "FINAL"))
    assert not needs_final_grade(sent, "g")
    assert not needs_final_grade([], "g")


def test_messages_stay_factual() -> None:
    signal = EntrySignal("BOS", 70, 40, 38, 39, 2, 30, 12500)
    text = format_entry(
        window="HALFTIME",
        away="BOS",
        away_score=48,
        home="NYK",
        home_score=55,
        team="BOS",
        opponent="NYK",
        signal=signal,
        team_line=None,
        opp_line=None,
    )
    assert "3PT:" not in text
    assert "FTA:" not in text
    assert "surging" not in text.lower()
    assert "paper" not in text.lower()
    assert "Close 70¢ → Live 40¢" in text
    assert "OI $12.5k" in text
    assert "Book: N/A" in text
    assert "Save $" in text
    with_stats = format_entry(
        window="END_Q1",
        away="BOS",
        away_score=20,
        home="NYK",
        home_score=22,
        team="BOS",
        opponent="NYK",
        signal=signal,
        team_line=SideLine(4, 10, 40, 3, 2, 6, ("Tatum 3",)),
        opp_line=SideLine(2, 8, 25, 1, 1, 4, ()),
    )
    assert "3PT:" in with_stats
    assert "FTA:" not in with_stats
    assert "Fouls: Tatum 3" in with_stats
    grade = format_final(away="BOS", away_score=110, home="NYK", home_score=102, grades=[("BOS", 40, 61, settlement("BOS", "BOS", 110, "NYK", 102))])
    assert grade.startswith("FINAL GRADE")
    assert "WON" in grade


def _game(game_id: str, state: str, tipoff: datetime | None = None) -> dict:
    return {
        "gameId": game_id,
        "espnState": state,
        "gameStatus": {"pre": 1, "in": 2, "post": 3}[state],
        "period": 2,
        "gameClock": "6:40",
        "clockSeconds": 400,
        "statusName": "STATUS_IN_PROGRESS",
        "completed": False,
        "lastPlay": "",
        "gameDate": "2026-12-16",
        "tipoff": tipoff,
        "awayTeam": {"teamTricode": "BOS", "score": 48},
        "homeTeam": {"teamTricode": "NYK", "score": 55},
    }


def test_overnight_post_slate_stays_idle(monkeypatch) -> None:
    calls = {"kalshi": 0, "snapshots": 0, "pending": 0}
    monkeypatch.setattr(radar, "_scoreboard", lambda: [_game("post-1", "post")])
    monkeypatch.setattr(radar, "fetch_nba_books", lambda: calls.__setitem__("kalshi", calls["kalshi"] + 1) or {})
    monkeypatch.setattr(radar, "_insert_snapshots", lambda rows: calls.__setitem__("snapshots", len(rows)) or 0)
    monkeypatch.setattr(radar, "_finals_pending", lambda ids: calls.__setitem__("pending", 1) or [])

    body = radar.run_tick(NOW)

    assert body == {
        "status": "idle",
        "games": 0,
        "live_games": 0,
        "games_processed": 0,
        "snapshots_written": 0,
        "alerts_sent": 0,
        "alerts_created": 0,
        "errors": 0,
    }
    assert calls == {"kalshi": 0, "snapshots": 0, "pending": 1}


def test_far_pregame_slate_does_not_touch_dedupe(monkeypatch) -> None:
    calls = {"pending": 0}
    monkeypatch.setattr(radar, "_scoreboard", lambda: [_game("pre-1", "pre", NOW + timedelta(hours=5))])
    monkeypatch.setattr(radar, "_finals_pending", lambda ids: calls.__setitem__("pending", 1) or [])

    body = radar.run_tick(NOW)

    assert body["status"] == "idle"
    assert body["games"] == 0
    assert calls["pending"] == 0


def test_live_tick_skips_post_snapshots(monkeypatch) -> None:
    written: list[dict] = []
    monkeypatch.setattr(radar, "_scoreboard", lambda: [_game("live-1", "in"), _game("post-1", "post")])
    monkeypatch.setattr(radar, "fetch_nba_books", lambda: {})
    monkeypatch.setattr(radar, "_load_baselines", lambda game_ids: {})
    monkeypatch.setattr(radar, "_saved_lines", lambda: {})
    monkeypatch.setattr(radar, "_write_games", lambda rows, keep_ids: None)
    monkeypatch.setattr(radar, "_refresh_nba_ats_if_final", lambda slate, saved: None)
    monkeypatch.setattr(radar, "_send_entries", lambda taped, baselines, moment: 0)
    monkeypatch.setattr(radar, "_finals_pending", lambda ids: [])
    monkeypatch.setattr(radar, "_insert_snapshots", lambda rows: written.extend(rows) or len(rows))

    body = radar.run_tick(NOW)

    assert [row["game_id"] for row in written] == ["live-1"]
    assert written[0]["espn_state"] == "in"
    assert body["snapshots_written"] == 1
    assert body["games"] == 1


def _signal(close_ask: int) -> EntrySignal:
    return EntrySignal("BOS", close_ask, 40, 38, 39, 2, close_ask - 40, 12500)


def test_tier_splits_at_60_and_wave_two_tags_the_card() -> None:
    assert alert_tier(60) == TIER_1
    assert alert_tier(59) == SUB_60
    assert queue_depth([(38, 100), (39, 1240)], 39) == (39, 1240)
    assert queue_depth([(38, 800)], 39) == (38, 800)
    spread, fee, total = maker_savings(40, 39)
    taker = kalshi_fee(Decimal("0.40"), 100)
    maker = kalshi_fee(Decimal("0.39"), 100, Decimal("0.25"))
    assert spread == Decimal(1)
    assert fee == taker - maker
    assert total == spread + fee
    card = format_entry(
        window="HALFTIME",
        away="BOS",
        away_score=48,
        home="NYK",
        home_score=55,
        team="BOS",
        opponent="NYK",
        signal=_signal(70),
        team_line=SideLine(4, 10, 40, 3, 2, 6, ()),
        opp_line=SideLine(2, 8, 25, 1, 1, 4, ()),
        depth=(39, 1240),
        wave=2,
    )
    assert card.startswith("🔥 WAVE-2 PRIORITY")
    assert "Book: 1,240 @ 39¢" in card
    assert "FTA:" not in card


def test_sub_60_is_logged_without_telegram_and_tier_1_wave_2_is_sent(monkeypatch) -> None:
    recorded: list[dict] = []
    sent: list[str] = []
    books = {"calls": 0}

    def record(**kwargs: object) -> bool:
        recorded.append(kwargs)
        return True

    def telegram(text: str) -> bool:
        sent.append(text)
        return True

    def book(ticker: str) -> list[tuple[int, int]]:
        books["calls"] += 1
        return [(39, 1240)]

    monkeypatch.setattr(radar, "_record_sent", record)
    monkeypatch.setattr(radar, "_send_telegram", telegram)
    monkeypatch.setattr(radar, "get_kalshi_orderbook", book)
    row = {
        "game_id": "g1",
        "away_team": "BOS",
        "home_team": "NYK",
        "away_score": 48,
        "home_score": 55,
        "kalshi_away_ticker": "KXNBAGAME-26DEC17BOSNYK-BOS",
    }
    quiet = radar._dispatch_entry(row, "HALFTIME", _signal(59), "g1:BOS:2", "BOS", "NYK", None, NOW)
    assert quiet == "logged"
    assert recorded[0]["tier"] == SUB_60
    assert books["calls"] == 0
    loud = radar._dispatch_entry(row, "HALFTIME", _signal(70), "g1:BOS:2", "BOS", "NYK", None, NOW)
    assert loud == "sent"
    assert recorded[1]["tier"] == TIER_1
    assert sent[0].startswith("🔥 WAVE-2 PRIORITY")
    assert len(sent) == 1


def test_final_grader_writes_outcomes_once(monkeypatch) -> None:
    updates: list[tuple[object, dict]] = []
    finals: list[str] = []
    telegrams: list[str] = []

    class Query:
        def __init__(self) -> None:
            self.payload: dict | None = None
            self.key: object = None

        def update(self, payload: dict) -> "Query":
            self.payload = payload
            return self

        def eq(self, column: str, value: str) -> "Query":
            self.key = (column, value)
            return self

        def execute(self) -> object:
            updates.append((self.key, self.payload or {}))
            return type("Response", (), {"data": []})()

    class Client:
        def table(self, name: str) -> Query:
            return Query()

    monkeypatch.setattr(radar, "_client", lambda: Client())
    monkeypatch.setattr(radar, "_max_bid_after", lambda game_id, team, away, sent_at: 61 if team == "BOS" else 44)
    monkeypatch.setattr(radar, "_send_telegram", lambda text: telegrams.append(text) or True)
    monkeypatch.setattr(radar, "_load_baselines", lambda game_ids: {})

    def record(*args: object, **kwargs: object) -> bool:
        finals.append(str(args[1] if len(args) > 1 else kwargs.get("alert_key")))
        return True

    monkeypatch.setattr(radar, "_record_sent", record)
    entry = SentMark("g:BOS:2", "g", "BOS", 40, "HALFTIME", 70, NOW)
    silent = SentMark("g:NYK:1", "g", "NYK", 48, "END_Q1", 55, NOW)
    game = {
        "gameId": "g",
        "awayTeam": {"teamTricode": "BOS", "score": 110},
        "homeTeam": {"teamTricode": "NYK", "score": 102},
    }
    monkeypatch.setattr(radar, "_sent_marks", lambda game_ids: [entry, silent])
    sent, errors = radar._grade_finals(["g"], {"g": game})
    assert errors == 0
    assert sent == 1
    assert len(telegrams) == 1
    assert finals == ["g:FINAL"]
    assert {key: payload["outcome"] for key, payload in updates} == {("alert_key", "g:BOS:2"): "WON", ("alert_key", "g:NYK:1"): "LOST"}
    assert updates[0][1]["max_bid_after"] == 61

    monkeypatch.setattr(radar, "_sent_marks", lambda game_ids: [entry, SentMark("g:FINAL", "g", "FINAL", None, "FINAL")])
    sent_again, errors_again = radar._grade_finals(["g"], {"g": game})
    assert (sent_again, errors_again) == (0, 0)
    assert len(telegrams) == 1
    assert len(updates) == 2


def test_a_malformed_event_is_not_deleted_from_radar_games(monkeypatch) -> None:
    events = [
        {
            "id": "live-1",
            "date": "2026-12-17T02:00:00Z",
            "status": {"period": 2, "displayClock": "6:40", "type": {"state": "in", "name": "STATUS_IN_PROGRESS", "completed": False}},
            "competitions": [{
                "date": "2026-12-17T02:00:00Z",
                "competitors": [
                    {"homeAway": "away", "score": "48", "team": {"abbreviation": "BOS"}},
                    {"homeAway": "home", "score": "55", "team": {"abbreviation": "NYK"}},
                ],
            }],
        },
        {"id": "bad-1", "status": {"type": {"state": "delayed", "name": "STATUS_DELAYED"}}},
    ]

    class Response:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"events": events}

    class Client:
        def __init__(self, *args: object, **kwargs: object) -> None:
            return None

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def get(self, *args: object, **kwargs: object) -> Response:
            return Response()

    monkeypatch.setattr(radar.httpx, "Client", Client)
    kept: dict[str, list[str]] = {}

    def write(rows: list[dict], keep_ids: list[str]) -> None:
        kept["rows"] = [row["game_id"] for row in rows]
        kept["ids"] = list(keep_ids)

    monkeypatch.setattr(radar, "_saved_lines", lambda: {"bad-1": {"game_id": "bad-1"}, "gone-1": {"game_id": "gone-1"}})
    monkeypatch.setattr(radar, "_write_games", write)
    monkeypatch.setattr(radar, "_insert_snapshots", lambda rows: len(rows))
    monkeypatch.setattr(radar, "_load_baselines", lambda game_ids: {})
    monkeypatch.setattr(radar, "fetch_nba_books", lambda: {})
    monkeypatch.setattr(radar, "_send_entries", lambda taped, baselines, moment: 0)
    monkeypatch.setattr(radar, "_finals_pending", lambda ids: [])
    monkeypatch.setattr(radar, "_refresh_nba_ats_if_final", lambda slate, saved: None)

    radar.run_tick(NOW)

    assert kept["rows"] == ["live-1"]
    assert "bad-1" in kept["ids"]
    assert "gone-1" not in kept["ids"]
