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


# ---- Kalshi names the two Los Angeles teams "Los Angeles L" and "Los Angeles C" ----

LAL = ("1610612747", "LAL")
LAC = ("1610612746", "LAC")
OKC = ("1610612760", "OKC")
LA_RULES_TAIL = "professional basketball game originally scheduled for Dec 3, 2026, then the market resolves to Yes."


def _la_event(home: tuple[str, str], away: tuple[str, str]):
    teams = {
        "homeTeam": {"teamId": int(home[0]), "teamTricode": home[1]},
        "awayTeam": {"teamId": int(away[0]), "teamTricode": away[1]},
    }
    return parse_nba_schedule(_schedule(**teams)).events[0]


def _la_market(yes_tri: str, yes_title: str, rules: str, *, left: str, right: str) -> dict:
    ticker = f"KXNBAGAME-26DEC03{left}{right}-{yes_tri}"
    return _market(ticker=ticker, event_ticker=ticker.rsplit("-", 1)[0], yes_sub_title=yes_title, rules_primary=rules)


def test_kalshi_aliases_are_explicit_and_exact():
    from domain.nba_teams import team_by_kalshi_name, team_by_official_name

    assert team_by_kalshi_name("Los Angeles L").team_id == "lal"
    assert team_by_kalshi_name("Los Angeles C").team_id == "lac"
    assert team_by_kalshi_name("  los  ANGELES   l ").team_id == "lal"
    assert team_by_kalshi_name("LA Lakers").team_id == "lal"
    assert team_by_kalshi_name("LA Clippers").team_id == "lac"
    assert team_by_kalshi_name("Los Angeles Lakers").team_id == "lal"
    assert team_by_kalshi_name("Los Angeles Clippers").team_id == "lac"
    for ambiguous in ("Los Angeles", "Los Angeles X", "LA", "Lakers", "Clippers", "Los Angeles Lak", ""):
        assert team_by_kalshi_name(ambiguous) is None
    # The strict official-name lookup used for sportsbook names is unchanged.
    assert team_by_official_name("Los Angeles L") is None and team_by_official_name("LA Lakers") is None


def test_rules_text_names_the_right_la_team_without_ambiguity():
    from domain.nba_teams import team_by_tricode, team_named_in

    lal, lac = team_by_tricode("LAL"), team_by_tricode("LAC")
    lakers = "if los angeles l wins the los angeles l vs oklahoma city game"
    clippers = "if los angeles c wins the los angeles c vs oklahoma city game"
    both = "if los angeles l wins the los angeles c vs los angeles l game"
    assert team_named_in(lakers, lal) and not team_named_in(lakers, lac)
    assert team_named_in(clippers, lac) and not team_named_in(clippers, lal)
    assert team_named_in(both, lal) and team_named_in(both, lac)
    assert team_named_in("los angeles lakers win", lal) and not team_named_in("los angeles lakers win", lac)
    assert not team_named_in("if los angeles wins", lal) and not team_named_in("if los angeles wins", lac)
    assert not team_named_in("los angeles lx", lal)  # an alias must stand alone


def test_strict_matcher_accepts_los_angeles_l_and_c_titles():
    for team, other, tricode, title, rules_name in (
        (LAL, OKC, "LAL", "Los Angeles L", "Los Angeles L"),
        (LAC, OKC, "LAC", "Los Angeles C", "Los Angeles C"),
    ):
        event = _la_event(team, other)
        rules = f"If {rules_name} wins the {rules_name} vs Oklahoma City Thunder {LA_RULES_TAIL}"
        market = _la_market(tricode, title, rules, left="OKC", right=tricode)
        matched = match_contract(market, [event], expected_series="KXNBAGAME")
        assert isinstance(matched, ContractMatch), matched
        assert matched.yes_team_id == tricode.lower() and matched.no_team_id == "okc"
        assert matched.sports_event_id == event.id


def test_la_contracts_resolve_from_the_rules_text_kalshi_actually_prints():
    from services.nba.prospective import resolve_contract

    for team, tricode, name in ((LAL, "LAL", "Los Angeles L"), (LAC, "LAC", "Los Angeles C")):
        event = _la_event(team, OKC)
        rules = f"If {name} wins the {name} vs Oklahoma City {LA_RULES_TAIL}"
        yes_la = resolve_contract(
            _la_market(tricode, name, rules, left="OKC", right=tricode), [event], expected_series="KXNBAGAME"
        )
        assert isinstance(yes_la, ContractMatch), yes_la
        assert (yes_la.yes_team_id, yes_la.no_team_id) == (tricode.lower(), "okc")
        opponent_rules = f"If Oklahoma City wins the {name} vs Oklahoma City {LA_RULES_TAIL}"
        yes_okc = resolve_contract(
            _la_market("OKC", "Oklahoma City", opponent_rules, left="OKC", right=tricode), [event], expected_series="KXNBAGAME"
        )
        assert isinstance(yes_okc, ContractMatch), yes_okc
        assert (yes_okc.yes_team_id, yes_okc.no_team_id) == ("okc", tricode.lower())


def test_a_lakers_clippers_game_resolves_each_side_to_its_own_team():
    from services.nba.prospective import resolve_contract

    event = _la_event(LAL, LAC)
    rules = f"If {{yes}} wins the Los Angeles C vs Los Angeles L {LA_RULES_TAIL}"
    for tricode, title, other in (("LAL", "Los Angeles L", "lac"), ("LAC", "Los Angeles C", "lal")):
        market = _la_market(tricode, title, rules.format(yes=title), left="LAC", right="LAL")
        for resolver in (match_contract, resolve_contract):
            result = resolver(market, [event], expected_series="KXNBAGAME")
            assert isinstance(result, ContractMatch), (resolver.__name__, result)
            assert (result.yes_team_id, result.no_team_id) == (tricode.lower(), other)


def test_la_teams_are_never_crossed_or_guessed():
    from services.nba.prospective import resolve_contract

    lakers_game = _la_event(LAL, OKC)
    # A Clippers rules text on a Lakers ticker does not match, in either matcher.
    clippers_rules = f"If Los Angeles C wins the Los Angeles C vs Oklahoma City {LA_RULES_TAIL}"
    crossed = _la_market("LAL", "Los Angeles L", clippers_rules, left="OKC", right="LAL")
    # The ticker says Lakers but the YES title says Clippers.
    lakers_rules = f"If Los Angeles C wins the Los Angeles L vs Oklahoma City {LA_RULES_TAIL}"
    mislabeled = _la_market("LAL", "Los Angeles C", lakers_rules, left="OKC", right="LAL")
    # The bare city is ambiguous.
    bare = _la_market("LAL", "Los Angeles", lakers_rules, left="OKC", right="LAL")
    # A Lakers text that also names the Clippers is a conflict.
    extra = _la_market(
        "LAL", "Los Angeles L", f"If Los Angeles L wins the Los Angeles L vs Los Angeles C vs Oklahoma City {LA_RULES_TAIL}",
        left="OKC", right="LAL",
    )
    for market in (crossed, mislabeled, bare, extra):
        for resolver in (match_contract, resolve_contract):
            result = resolver(market, [lakers_game], expected_series="KXNBAGAME")
            assert isinstance(result, MatchRejection), (resolver.__name__, market["yes_sub_title"], result)
