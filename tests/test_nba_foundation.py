"""Recorded NBA schedule, sportsbook, and Kalshi payloads. No network and no credentials."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from domain.sports import Sport
from services.kalshi.client import parse_orderbook
from services.kalshi.match import ContractMatch, MatchRejection, match_contract
from services.kalshi.store import MemoryKalshiStore
from services.nba.foundation import connect_recorded_game, upsert_canonical_events
from services.nba.schedule import parse_nba_schedule
from services.sports.odds_api import (
    NBA_SPORT_KEY,
    SPORT_KEY,
    assess_nba_moneylines,
    odds_api_nba_moneyline_url,
    odds_api_request_url,
)
from services.sports.store import MemoryQuoteStore, PersistenceUnavailable

NOW = datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc)
MAX_AGE = timedelta(seconds=1800)
TICKER = "KXNBAGAME-26DEC03NYKBOS-BOS"
RULES = "If the Boston Celtics win the NBA game against the New York Knicks, the market resolves to Yes."


def _schedule(**overrides: object) -> dict:
    game = {
        "gameId": "0022600001",
        "gameStatus": 1,
        "gameStatusText": "7:30 pm ET",
        "gameDate": "12/03/2026",
        "gameDateTimeUTC": "2026-12-04T00:30:00Z",
        "arenaName": "TD Garden",
        "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
        "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK"},
    }
    game.update(overrides)
    return {"leagueSchedule": {"seasonYear": "2026-27", "gameDates": [{"gameDate": "12/03/2026", "games": [game]}]}}


def _odds(**market_overrides: object) -> list[dict]:
    market = {"key": "h2h", "last_update": "2026-12-03T17:50:00Z", "outcomes": [{"name": "Boston Celtics", "price": -150}, {"name": "New York Knicks", "price": 130}]}
    market.update(market_overrides)
    return [
        {
            "id": "odds-nba-1",
            "sport_key": "basketball_nba",
            "commence_time": "2026-12-04T00:30:00Z",
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "bookmakers": [{"key": "draftkings", "markets": [market]}],
        }
    ]


def _market(**overrides: object) -> dict:
    market = {
        "ticker": TICKER,
        "event_ticker": "KXNBAGAME-26DEC03NYKBOS",
        "market_type": "binary",
        "yes_sub_title": "Boston Celtics",
        "status": "active",
        "rules_primary": RULES,
        "rules_secondary": "The game must be completed.",
        "close_time": "2026-12-04T03:00:00Z",
    }
    market.update(overrides)
    return market


def _book() -> dict:
    return {
        "orderbook_fp": {
            "yes_dollars": [["0.4000", "10.00"], ["0.4500", "5.00"]],
            "no_dollars": [["0.4800", "8.00"], ["0.5200", "4.00"]],
        }
    }


def _trades() -> dict:
    return {
        "trades": [
            {
                "trade_id": "trade-1",
                "yes_price_dollars": "0.6100",
                "count_fp": "3.00",
                "created_time": "2026-12-03T17:40:00Z",
                "taker_side": "yes",
            }
        ]
    }


def test_schedule_uses_the_official_game_id_and_league_date():
    parsed = parse_nba_schedule(_schedule())
    assert parsed.rejections == []
    event = parsed.events[0]
    assert event.id == "evt_nba_0022600001"
    assert event.canonical_key == "nba:0022600001"
    assert event.sport is Sport.NBA
    assert event.home.id == "bos"
    assert event.away.id == "nyk"
    assert event.game_date.isoformat() == "2026-12-03"
    assert event.start_time.isoformat() == "2026-12-04T00:30:00+00:00"
    assert event.provider_ids == {"nba": "0022600001"}


def test_duplicate_and_unknown_games_are_rejected():
    document = _schedule()
    document["leagueSchedule"]["gameDates"][0]["games"].append(document["leagueSchedule"]["gameDates"][0]["games"][0])
    parsed = parse_nba_schedule(document)
    assert [item.reason for item in parsed.rejections] == ["duplicate_game"]
    assert len(parsed.events) == 1

    nickname = _schedule()
    nickname["leagueSchedule"]["gameDates"][0]["games"][0]["homeTeam"]["teamTricode"] = "CELTICS"
    rejected = parse_nba_schedule(nickname)
    assert rejected.events == []
    assert rejected.rejections[0].reason == "unknown_team"


def test_reschedule_updates_the_same_game_id():
    store = MemoryQuoteStore()
    first = parse_nba_schedule(_schedule())
    upsert_canonical_events(store, first.events)
    moved = _schedule(gameDateTimeUTC="2026-12-04T02:00:00Z", gameStatusText="Postponed")
    second = parse_nba_schedule(moved)
    rejections = upsert_canonical_events(store, second.events)
    assert rejections == []
    saved = store.load().events
    assert len(saved) == 1
    assert saved[0].id == "evt_nba_0022600001"
    assert saved[0].status.value == "postponed"
    assert saved[0].start_time.isoformat() == "2026-12-04T02:00:00+00:00"


def test_nba_moneylines_join_on_official_names_and_tip_time():
    event = parse_nba_schedule(_schedule()).events[0]
    prepared = assess_nba_moneylines(_odds(), [event], now=NOW, max_age=MAX_AGE)
    assert prepared.rejections == []
    assert prepared.matched_event_ids == [event.id]
    assert {quote.side.value for quote in prepared.quotes} == {"home", "away"}
    assert {quote.bookmaker for quote in prepared.quotes} == {"draftkings"}
    assert all(quote.provider == "the_odds_api" for quote in prepared.quotes)
    assert all(quote.event_id == event.id for quote in prepared.quotes)


def test_stale_and_partial_nba_books_are_rejected():
    event = parse_nba_schedule(_schedule()).events[0]
    stale = assess_nba_moneylines(
        _odds(last_update="2026-12-03T16:00:00Z"),
        [event],
        now=NOW,
        max_age=MAX_AGE,
    )
    assert stale.quotes == []
    assert stale.rejections[0].reason == "stale_quote"
    partial = assess_nba_moneylines(
        _odds(outcomes=[{"name": "Boston Celtics", "price": -150}]),
        [event],
        now=NOW,
        max_age=MAX_AGE,
    )
    assert partial.quotes == []
    assert partial.rejections[0].reason == "incomplete_market"


def test_nfl_request_is_unchanged():
    nfl = odds_api_request_url("test-key")
    nba = odds_api_nba_moneyline_url("test-key")
    assert SPORT_KEY == "americanfootball_nfl"
    assert "/sports/americanfootball_nfl/odds?" in nfl
    assert "markets=h2h%2Cspreads%2Ctotals" in nfl
    assert NBA_SPORT_KEY == "basketball_nba"
    assert "/sports/basketball_nba/odds?" in nba
    assert "markets=h2h&" in nba or nba.endswith("markets=h2h") or "markets=h2h&" in nba
    assert "spreads" not in nba


def test_kalshi_match_requires_rules_teams_and_one_schedule_event():
    event = parse_nba_schedule(_schedule()).events[0]
    matched = match_contract(_market(), [event], expected_series="KXNBAGAME")
    assert isinstance(matched, ContractMatch)
    assert matched.sports_event_id == event.id
    assert matched.yes_team_id == "bos"
    assert matched.no_team_id == "nyk"
    assert event.home.id == "bos"
    assert event.away.id == "nyk"

    vague = match_contract(_market(rules_primary="The market resolves to Yes."), [event], expected_series="KXNBAGAME")
    assert isinstance(vague, MatchRejection)
    assert vague.reason == "unclear_settlement"


def test_ambiguous_contract_is_rejected():
    event = parse_nba_schedule(_schedule()).events[0]
    other = event.model_copy(update={"id": "evt_nba_0022600099", "canonical_key": "nba:0022600099"})
    result = match_contract(_market(), [event, other], expected_series="KXNBAGAME")
    assert isinstance(result, MatchRejection)
    assert result.reason == "ambiguous_contract"


def test_order_book_ask_is_not_the_last_trade_and_snapshots_do_not_update():
    empty = parse_orderbook(TICKER, {"orderbook_fp": {"yes_dollars": [], "no_dollars": [["0.5200", "4.00"]]}}, captured_at=NOW)
    assert empty.reason == "incomplete_order_book"
    book = parse_orderbook(TICKER, _book(), captured_at=NOW)
    assert book.yes_ask_dollars == Decimal("0.48")
    assert book.yes_bid_dollars == Decimal("0.45")
    store = MemoryKalshiStore()
    event = parse_nba_schedule(_schedule()).events[0]
    report = connect_recorded_game(
        schedule_document=_schedule(),
        odds_payload=_odds(),
        market=_market(),
        orderbook=_book(),
        trades=_trades(),
        quote_store=MemoryQuoteStore(),
        kalshi_store=store,
        now=NOW,
        max_age=MAX_AGE,
    )
    assert report.events == [event.id]
    assert report.contract_tickers == [TICKER]
    assert report.executable_yes_ask[TICKER] == "0.4800"
    assert report.last_trade_yes[TICKER] == "0.6100"
    assert report.quote_ids
    assert store.contracts[TICKER]["sports_event_id"] == event.id
    original_depth = store.books[book.snapshot_key()]["depth"]
    again = store.insert_book(book, ingested_at=NOW)
    assert again.duplicates == 1
    assert store.books[book.snapshot_key()]["depth"] == original_depth
    from services.kalshi.client import TradePrint

    rewritten = store.insert_trade(
        TradePrint(
            trade_id="trade-1",
            ticker=TICKER,
            traded_at=NOW,
            yes_price_dollars=Decimal("0.10"),
            count_fp=Decimal("1"),
        ),
        ingested_at=NOW,
    )
    assert rewritten.duplicates == 1
    assert store.trades["trade-1"]["yes_price_dollars"] == "0.6100"


def test_stale_book_and_persistence_failure_write_nothing_new():
    stale = connect_recorded_game(
        schedule_document=_schedule(),
        odds_payload=_odds(),
        market=_market(),
        orderbook=_book(),
        trades=_trades(),
        now=NOW,
        max_age=MAX_AGE,
        captured_at=NOW - timedelta(hours=2),
    )
    assert stale.contract_tickers == []
    assert stale.book_rejections[0].reason == "stale_book"

    class Broken(MemoryQuoteStore):
        def upsert_events(self, events):
            raise PersistenceUnavailable("database rejected the write. Nothing was written.")

    failed = connect_recorded_game(
        schedule_document=_schedule(),
        odds_payload=_odds(),
        market=_market(),
        orderbook=_book(),
        trades=_trades(),
        quote_store=Broken(),
        now=NOW,
        max_age=MAX_AGE,
    )
    assert failed.persistence_error is not None
    assert failed.quote_ids == []
    assert failed.contract_tickers == []
