"""Prospective collection rules. Payloads are recorded. No network."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from services.kalshi.match import ContractMatch
from services.nba.games_page import schedule_document
from services.nba.predictions import issued_prediction
from services.nba.prospective import (
    AppendLog,
    build_observations,
    comparable_rows,
    current_odds_url,
    needs_odds_request,
    select_games,
)
from services.nba.schedule import parse_nba_schedule
from services.nba.elo import ELO_VERSION
from services.nba.features import FEATURE_VERSION

TIP = datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc)
INSIDE = datetime(2026, 12, 4, 0, 15, tzinfo=timezone.utc)


def test_current_slate_url_is_not_historical() -> None:
    assert current_odds_url().endswith("/v4/sports/basketball_nba/odds")
    assert "historical" not in current_odds_url()


def test_window_observation_keeps_kalshi_out_of_consensus(tmp_path: Path) -> None:
    event = parse_nba_schedule(schedule_document(_page())).events[0]
    prediction = _prediction(INSIDE)
    rows = build_observations(
        [event],
        _odds("2026-12-04T00:12:00Z"),
        {event.provider_ids["nba"]: prediction},
        {event.provider_ids["nba"]: _contract(event.id)},
        {event.provider_ids["nba"]: _book()},
        {event.provider_ids["nba"]: _trades()},
        INSIDE,
    )
    consensus = next(row for row in rows if row.kind == "consensus")
    kalshi = next(row for row in rows if row.kind == "kalshi")
    assert consensus.comparable is True
    assert consensus.home_no_vig != Decimal("0.6100")
    assert kalshi.comparable is False
    assert kalshi.last_trade_yes == Decimal("0.6100")
    assert kalshi.yes_ask == Decimal("0.4800")
    log = AppendLog(tmp_path / "observations.jsonl")
    assert [log.append(row) for row in rows].count("persisted") == len(rows)
    assert log.append(rows[0]) == "duplicate"
    assert len(log.observations()) == len(rows)
    later = build_observations(
        [event],
        _odds("2026-12-04T00:12:00Z"),
        {event.provider_ids["nba"]: prediction},
        {},
        {},
        {},
        INSIDE + timedelta(minutes=1),
    )
    assert log.append(later[0]) == "persisted"
    assert len(log.observations()) == len(rows) + 1


def test_quote_after_the_model_cutoff_is_not_comparable() -> None:
    event = parse_nba_schedule(schedule_document(_page())).events[0]
    rows = build_observations(
        [event],
        _odds("2026-12-04T00:16:00Z"),
        {event.provider_ids["nba"]: _prediction(INSIDE)},
        {},
        {},
        {},
        INSIDE,
    )
    book = next(row for row in rows if row.kind == "sportsbook")
    assert book.status == "quote_after_cutoff"
    assert book.comparable is False
    assert comparable_rows(rows, {event.provider_ids["nba"]: True}) == []


def test_ten_minute_commence_offset_matches_one_game() -> None:
    event = parse_nba_schedule(schedule_document(_page())).events[0]
    payload = _odds("2026-12-04T00:12:00Z")
    payload[0]["commence_time"] = "2026-12-04T00:40:00Z"
    rows = build_observations([event], payload, {"0022600001": _prediction(INSIDE)}, {}, {}, {}, INSIDE)
    assert any(row.kind == "sportsbook" and row.bookmaker == "draftkings" for row in rows)
    payload.append(dict(payload[0]))
    missed = build_observations([event], payload, {"0022600001": _prediction(INSIDE)}, {}, {}, {}, INSIDE)
    assert any(row.status == "ambiguous_market" for row in missed)


def test_city_title_contract_stays_out_of_consensus() -> None:
    from services.nba.prospective import resolve_contract

    event = parse_nba_schedule(schedule_document(_page())).events[0]
    market = {
        "ticker": "KXNBAGAME-26DEC03NYKBOS-BOS",
        "event_ticker": "KXNBAGAME-26DEC03NYKBOS",
        "yes_sub_title": "Boston",
        "status": "open",
        "rules_primary": "If Boston wins the New York vs Boston Pro Basketball game, the market resolves to Yes.",
        "rules_secondary": "",
    }
    resolved = resolve_contract(market, [event], expected_series="KXNBAGAME")
    assert resolved.yes_team_id == "bos"
    ambiguous = dict(market, yes_sub_title="Los Angeles", ticker="KXNBAGAME-26DEC03NYKBOS-BOS")
    assert resolve_contract(ambiguous, [event], expected_series="KXNBAGAME").reason == "yes_side_unresolved"
    portland = parse_nba_schedule(schedule_document({
        "selectedDate": "2026-12-03",
        "gameCardFeed": {"modules": [{"cards": [{"cardData": {
            "gameId": "0022600340", "gameStatus": 1, "gameStatusText": "10:00 pm ET",
            "gameTimeUtc": "2026-12-04T03:00:00Z",
            "homeTeam": {"teamId": 1610612757, "teamTricode": "POR"},
            "awayTeam": {"teamId": 1610612762, "teamTricode": "UTA"},
        }}]}]},
    })).events[0]
    utah = {
        "ticker": "KXNBAGAME-26DEC03UTAPOR-UTA",
        "event_ticker": "KXNBAGAME-26DEC03UTAPOR",
        "yes_sub_title": "Utah",
        "status": "active",
        "rules_primary": "If Utah wins the Utah vs Portland Pro Basketball game originally scheduled for Dec 3, 2026, then the market resolves to Yes.",
        "rules_secondary": "",
    }
    assert resolve_contract(utah, [portland], expected_series="KXNBAGAME").yes_team_id == "uta"


def test_outside_the_window_does_not_request_twice() -> None:
    event = parse_nba_schedule(schedule_document(_page())).events[0]
    early = datetime(2026, 12, 3, 19, 33, tzinfo=timezone.utc)
    selected, mode = select_games([event], early, audit_when_empty=True)
    assert mode == "outside_window_audit"
    assert [item.provider_ids["nba"] for item in selected] == ["0022600001"]
    rows = build_observations(
        selected,
        _odds("2026-12-03T19:20:00Z"),
        {"0022600001": _prediction(early)},
        {},
        {},
        {},
        early,
    )
    assert all(row.window == "before_window" for row in rows)
    assert all(row.comparable is False for row in rows)
    assert needs_odds_request(mode, [], {"0022600001"}) is True
    assert needs_odds_request(mode, rows, {"0022600001"}) is False
    assert "/v4/historical/" not in Path("services/nba/prospective.py").read_text()
    assert "/v4/historical/" not in Path("scripts/collect_nba_prospective.py").read_text()


def _page() -> dict[str, object]:
    return {
        "selectedDate": "2026-12-03",
        "gameCardFeed": {
            "modules": [
                {
                    "cards": [
                        {
                            "cardData": {
                                "gameId": "0022600001",
                                "gameStatus": 1,
                                "gameStatusText": "7:30 pm ET",
                                "gameTimeUtc": "2026-12-04T00:30:00Z",
                                "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
                                "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK"},
                            }
                        }
                    ]
                }
            ]
        },
    }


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


def _odds(updated: str) -> list[dict[str, object]]:
    return [
        {
            "id": "odds-nba-1",
            "sport_key": "basketball_nba",
            "commence_time": "2026-12-04T00:30:00Z",
            "home_team": "Boston Celtics",
            "away_team": "New York Knicks",
            "bookmakers": [
                {
                    "key": "draftkings",
                    "last_update": updated,
                    "markets": [
                        {
                            "key": "h2h",
                            "last_update": updated,
                            "outcomes": [
                                {"name": "Boston Celtics", "price": -150},
                                {"name": "New York Knicks", "price": 130},
                            ],
                        }
                    ],
                }
            ],
        }
    ]


def _contract(event_id: str) -> ContractMatch:
    return ContractMatch(
        ticker="KXNBAGAME-26DEC03NYKBOS-BOS",
        event_ticker="KXNBAGAME-26DEC03NYKBOS",
        series_ticker="KXNBAGAME",
        sports_event_id=event_id,
        yes_team_id="bos",
        no_team_id="nyk",
        game_date=datetime(2026, 12, 3).date(),
        status="open",
        rules_primary="If the Boston Celtics win, the market resolves to Yes.",
        rules_secondary="",
        close_time=None,
    )


def _book() -> dict[str, object]:
    return {"orderbook_fp": {"yes_dollars": [["0.4700", "8.00"]], "no_dollars": [["0.5200", "5.00"]]}}


def _trades() -> dict[str, object]:
    return {
        "trades": [
            {
                "trade_id": "t1",
                "yes_price_dollars": "0.6100",
                "count_fp": "1.00",
                "created_time": "2026-12-04T00:10:00Z",
                "taker_side": "yes",
            }
        ]
    }
