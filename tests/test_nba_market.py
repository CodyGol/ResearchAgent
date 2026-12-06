"""Market comparison rules. Prices in this file are calculation fixtures, not historical NBA odds."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from services.nba.elo import ELO_HOME, ELO_VERSION
from services.nba.home_court import study_home_court
from services.nba.identity import load_official_schedule, map_identities
from services.nba.kalshi_economics import EntryInputs, entry_readiness
from services.nba.market_compare import (
    BLEND_VERSION,
    BookSide,
    build_comparison,
    disagreement_slices,
    evaluate_records,
    historical_odds_path,
    match_official_game,
    odds_gap,
)
from services.nba.results import load_result_file

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2025, 10, 21, 18, 0, tzinfo=timezone.utc)
TIP = datetime(2025, 10, 21, 23, 30, tzinfo=timezone.utc)


def _side(book: str, american: int, when: datetime, *, source: str = "the_odds_api") -> BookSide:
    return BookSide(
        bookmaker=book,
        american_odds=american,
        captured_at=when,
        source=source,
        source_event_id="odds-event-1",
    )


def test_prices_after_the_prediction_cutoff_are_rejected() -> None:
    late = build_comparison(
        official_game_id="0022500001",
        allowed_game_ids={"0022500001"},
        predicted_at=NOW,
        tipoff=TIP,
        home_model_probability=Decimal("0.60"),
        home_sides=[_side("draftkings", -110, NOW + timedelta(hours=1))],
        away_sides=[_side("draftkings", -110, NOW + timedelta(hours=1))],
        home_won=True,
    )
    after_tip = build_comparison(
        official_game_id="0022500001",
        allowed_game_ids={"0022500001"},
        predicted_at=NOW,
        tipoff=TIP,
        home_model_probability=Decimal("0.60"),
        home_sides=[_side("draftkings", -110, TIP + timedelta(minutes=5))],
        away_sides=[_side("draftkings", -110, TIP + timedelta(minutes=5))],
        home_won=True,
    )
    one_side = build_comparison(
        official_game_id="0022500001",
        allowed_game_ids={"0022500001"},
        predicted_at=NOW,
        tipoff=TIP,
        home_model_probability=Decimal("0.60"),
        home_sides=[_side("draftkings", -110, NOW - timedelta(hours=1))],
        away_sides=[],
        home_won=True,
    )
    assert late[0] is None and late[1] is not None and late[1].reason == "quote_after_prediction_cutoff"
    assert after_tip[1] is not None and after_tip[1].reason == "quote_after_tipoff"
    assert one_side[1] is not None and one_side[1].reason == "incomplete_book"


def test_consensus_stays_apart_from_the_elo_probability() -> None:
    record, rejection = build_comparison(
        official_game_id="0022500001",
        allowed_game_ids={"0022500001"},
        predicted_at=NOW,
        tipoff=TIP,
        home_model_probability=Decimal("0.60"),
        home_sides=[
            _side("draftkings", -110, NOW - timedelta(hours=2)),
            _side("fanduel", -130, NOW - timedelta(hours=2)),
        ],
        away_sides=[
            _side("draftkings", -110, NOW - timedelta(hours=2)),
            _side("fanduel", 110, NOW - timedelta(hours=2)),
        ],
        home_won=True,
    )
    assert rejection is None and record is not None
    assert record.model_version == ELO_VERSION
    assert record.home_model_probability == Decimal("0.60")
    assert record.blend_version == BLEND_VERSION
    assert record.consensus_home_probability != record.home_model_probability
    assert record.best_home_american == -110
    assert record.prediction_minus_observation_seconds == 7200
    evaluation = evaluate_records([record], calculation_fixture=True)
    assert evaluation.calculation_fixture is True
    assert evaluation.profitability is None
    assert disagreement_slices([record])[0].profitability is None


def test_real_comparison_set_is_empty_and_the_home_study_does_not_use_the_test() -> None:
    historical = load_result_file(ROOT / "data" / "nba" / "bref_completed_games.json").games
    parsed = load_official_schedule(ROOT / "data" / "nba" / "official_schedule_2025_26.json")
    mapping = map_identities(historical, parsed)
    linked = {link.source_key for link in mapping.links}
    mapped_games = [game for game in historical if game.source_key in linked]
    gap = odds_gap(mapped_games=mapped_games, unmapped_games=mapping.unmapped, stored_nba_moneylines=0)
    assert gap.provider_called is False
    assert gap.comparable_games == 0
    assert gap.mapped_games == 1191
    assert gap.estimated_credits_one_region_h2h == 10 * gap.distinct_tip_buckets
    assert "apiKey" not in historical_odds_path(NOW)
    empty = evaluate_records([], calculation_fixture=False)
    assert empty.status == "not_measured"
    assert empty.elo_improves_both_scores is False
    study = study_home_court(historical)
    assert study.locked_test_used is False
    assert study.promoted_version is None
    assert all(item.promoted is False for item in study.settings)
    assert any(item.version == ELO_VERSION and item.home_points == "100" for item in study.settings)
    assert ELO_HOME == Decimal("100")
    games_by_key = {game.source_key: game for game in historical}
    opening = next(game for game in historical if game.source_key == "202510210OKC")
    official_id, reason = match_official_game(
        home_name="Oklahoma City Thunder",
        away_name="Houston Rockets",
        commence_time=opening.start_time,
        games_by_key=games_by_key,
        links=mapping.links,
    )
    assert official_id == "0022500001" and reason is None
    missed, miss_reason = match_official_game(
        home_name="Oklahoma City Thunder",
        away_name="Houston Rockets",
        commence_time=opening.start_time + timedelta(days=1),
        games_by_key=games_by_key,
        links=mapping.links,
    )
    assert missed is None and miss_reason == "no_official_game"


def test_kalshi_entry_is_not_ready_without_fee_and_depth() -> None:
    readiness = entry_readiness(
        EntryInputs(
            official_game_id="0022500001",
            ticker="KXNBAGAME-26DEC03NYKBOS-BOS",
            captured_at=NOW,
            yes_ask_dollars=Decimal("0.48"),
        )
    )
    assert readiness.order is None
    assert readiness.ready_for_break_even is False
    assert "fee" in readiness.missing
    assert "order_book_depth" in readiness.missing
    assert "slippage" in readiness.missing
