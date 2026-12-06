"""Reliability rules for prospective NBA observations. No network."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from domain.sports import EventStatus
from services.nba.elo import ELO_VERSION
from services.nba.features import FEATURE_VERSION
from services.nba.games_page import schedule_document
from services.nba.predictions import issued_prediction
from services.nba.prospective import AppendLog, CollectionRun, build_observations, current_odds_url
from services.nba.reliability import alerts, consume_attempt, decide_collection, exclusive_lock, reconcile
from services.nba.results import CompletedGame
from services.nba.schedule import parse_nba_schedule

TIP = datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc)
INSIDE = datetime(2026, 12, 4, 0, 15, tzinfo=timezone.utc)


def test_a_second_tick_does_not_collect(tmp_path) -> None:
    path = tmp_path / "collector.lock"
    first = exclusive_lock(path)
    assert first is not None
    assert exclusive_lock(path) is None
    first.close()
    assert "/v4/historical/" not in Path("scripts/nba_collection_tick.py").read_text()
    assert "/v4/historical/" not in Path("ops/com.researchagent.nba-collection.plist").read_text()


def test_stale_incomplete_and_invalid_quotes_are_kept() -> None:
    event = _event()
    prediction = _prediction(INSIDE)
    stale = _odds("2026-12-03T23:50:00Z")
    stale_rows = build_observations([event], stale, {"0022600001": prediction}, {}, {}, {}, INSIDE)
    assert any(row.status == "stale_for_window" for row in stale_rows)
    one_side = _odds("2026-12-04T00:12:00Z")
    one_side[0]["bookmakers"][0]["markets"][0]["outcomes"] = [{"name": "Boston Celtics", "price": -150}]
    incomplete = build_observations([event], one_side, {"0022600001": prediction}, {}, {}, {}, INSIDE)
    assert any(row.status == "incomplete_market" for row in incomplete)
    invalid = _odds("2026-12-04T00:12:00Z")
    invalid[0]["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] = "PK"
    rejected = build_observations([event], invalid, {"0022600001": prediction}, {}, {}, {}, INSIDE)
    assert any(row.status == "invalid_odds" for row in rejected)
    assert all(row.comparable is False for row in rejected if row.kind == "sportsbook")


def test_empty_kalshi_side_is_not_an_executable_price() -> None:
    event = _event()
    rows = build_observations(
        [event],
        [],
        {"0022600001": _prediction(INSIDE)},
        {"0022600001": _contract()},
        {"KXNBAGAME-26DEC03NYKBOS-BOS": {"orderbook_fp": {"yes_dollars": [], "no_dollars": [["0.5200", "4.00"]]}}},
        {"KXNBAGAME-26DEC03NYKBOS-BOS": {"trades": [{"trade_id": "t1", "yes_price_dollars": "0.6100", "count_fp": "1.00", "created_time": "2026-12-04T00:10:00Z"}]}},
        INSIDE,
    )
    kalshi = next(row for row in rows if row.kind == "kalshi")
    assert kalshi.status == "incomplete_order_book"
    assert kalshi.yes_ask is None
    assert kalshi.last_trade_yes is None
    failed = build_observations(
        [event],
        [],
        {},
        {"0022600001": _contract()},
        {"KXNBAGAME-26DEC03NYKBOS-BOS": {"error": "request_failed"}},
        {},
        INSIDE,
    )
    assert any(row.status == "model_missing" for row in failed)
    assert any(row.status == "kalshi_request_failed" for row in failed)


def test_duplicate_window_and_quota_do_not_request() -> None:
    event = _event()
    captured = build_observations([event], _odds("2026-12-04T00:12:00Z"), {"0022600001": _prediction(INSIDE)}, {}, {}, {}, INSIDE)
    decision = decide_collection([event], INSIDE, captured, [], quota_remaining=100)
    assert decision.request_odds is False
    assert decision.skip_reason == "already_collected"
    blocked = decide_collection([event], INSIDE, [], [], quota_remaining=0)
    assert blocked.skip_reason == "quota"
    idle = decide_collection([], INSIDE, [], [], quota_remaining=100)
    assert idle.skip_reason == "no_eligible_games"
    assert idle.request_odds is False


def test_provider_failures_retry_until_the_budget_is_spent() -> None:
    event = _event()
    assert consume_attempt(200, 2) == ("store", 2)
    assert consume_attempt(401, 2) == ("stop", 2)
    action, left = consume_attempt(503, 2)
    assert action == "retry" and left == 1
    runs = [
        _run(INSIDE, 503),
        _run(INSIDE + timedelta(seconds=1), 503),
        _run(INSIDE + timedelta(seconds=2), 503),
    ]
    limited = decide_collection([event], INSIDE, [], runs, quota_remaining=100)
    assert limited.skip_reason == "retry_limit"
    rejected = decide_collection([event], INSIDE, [], [_run(INSIDE, 401)], quota_remaining=100)
    assert rejected.skip_reason == "provider_rejected"
    assert "historical" not in current_odds_url()


def test_reconciliation_is_repeatable_and_leaves_pregame_rows_alone(tmp_path) -> None:
    event = _event()
    pregame = build_observations([event], _odds("2026-12-04T00:12:00Z"), {"0022600001": _prediction(INSIDE)}, {}, {}, {}, INSIDE)
    before = [row.model_dump(mode="json") for row in pregame]
    final = CompletedGame(
        source_key="0022600001",
        identity_source="nba_game_id",
        canonical_key="nba:0022600001",
        season_start_year=2026,
        league_date=event.game_date,
        start_time=event.start_time,
        home_id="bos",
        away_id="nyk",
        home_name="Boston Celtics",
        away_name="New York Knicks",
        home_score=110,
        away_score=101,
    )
    later = TIP + timedelta(hours=6)
    first = reconcile([event], pregame, [final], later)
    second = reconcile([event], pregame + first, [final], later + timedelta(minutes=5))
    assert first[0].status == "final"
    assert first[0].home_score == 110
    assert [row.observation_id for row in second] == [row.observation_id for row in first]
    assert [row.model_dump(mode="json") for row in pregame] == before
    log = AppendLog(tmp_path / "observations.jsonl")
    assert log.append(pregame[0]) == "persisted"
    assert log.append(first[0]) == "persisted"
    assert log.append(first[0]) == "duplicate"
    assert log.observations()[0].home_probability == pregame[0].home_probability
    postponed = event.model_copy(update={"status": EventStatus.POSTPONED})
    canceled = event.model_copy(update={"status": EventStatus.CANCELED, "id": "evt_nba_0022600002", "provider_ids": {"nba": "0022600002"}, "canonical_key": "nba:0022600002"})
    suspended = event.model_copy(update={"status": EventStatus.SUSPENDED, "id": "evt_nba_0022600003", "provider_ids": {"nba": "0022600003"}, "canonical_key": "nba:0022600003"})
    labeled = reconcile([postponed, canceled, suspended], [], [], later)
    assert {row.status for row in labeled} == {"postponed", "canceled", "suspended"}
    conflict = reconcile([postponed], [], [final], later)
    assert conflict[0].status == "conflicting_result"
    assert conflict[0].home_score is None
    found = alerts([event], [], [_run(INSIDE, 500)], later)
    assert any(item.startswith("missed_window") for item in found)
    assert any(item.startswith("missing_final") for item in found)
    assert any(item.startswith("odds_request_failed") for item in found)


def _event():
    return parse_nba_schedule(schedule_document({
        "selectedDate": "2026-12-03",
        "gameCardFeed": {"modules": [{"cards": [{"cardData": {
            "gameId": "0022600001",
            "gameStatus": 1,
            "gameStatusText": "7:30 pm ET",
            "gameTimeUtc": "2026-12-04T00:30:00Z",
            "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
            "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK"},
        }}]}]},
    })).events[0]


def _prediction(moment: datetime):
    return issued_prediction(
        canonical_game_id="nba:0022600001",
        predicted_at=moment,
        model_id="elo",
        model_version=ELO_VERSION,
        feature_version=FEATURE_VERSION,
        data_cutoff=moment - timedelta(days=1),
        home_win_probability=Decimal("0.64000000"),
        uncertainty="elo_closed_form",
        limitations=[],
        feature_snapshot={"market_inputs": []},
    )


def _odds(updated: str) -> list[dict]:
    return [{
        "id": "odds-nba-1",
        "sport_key": "basketball_nba",
        "commence_time": "2026-12-04T00:40:00Z",
        "home_team": "Boston Celtics",
        "away_team": "New York Knicks",
        "bookmakers": [{
            "key": "draftkings",
            "last_update": updated,
            "markets": [{"key": "h2h", "last_update": updated, "outcomes": [
                {"name": "Boston Celtics", "price": -150},
                {"name": "New York Knicks", "price": 130},
            ]}],
        }],
    }]


def _contract():
    from services.kalshi.match import ContractMatch

    return ContractMatch(
        ticker="KXNBAGAME-26DEC03NYKBOS-BOS",
        event_ticker="KXNBAGAME-26DEC03NYKBOS",
        series_ticker="KXNBAGAME",
        sports_event_id="evt_nba_0022600001",
        yes_team_id="bos",
        no_team_id="nyk",
        game_date=datetime(2026, 12, 3).date(),
        status="open",
        rules_primary="If the Boston Celtics win, the market resolves to Yes.",
        rules_secondary="",
        close_time=None,
    )


def _run(moment: datetime, status: int) -> CollectionRun:
    return CollectionRun(
        run_id=f"run-{moment.timestamp()}-{status}",
        observed_at=moment,
        endpoint=current_odds_url(),
        requests_made=1,
        http_status=status,
        mode="window",
    )
