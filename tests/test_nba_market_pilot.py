"""Pilot selection and snapshot parsing. No network."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from services.nba.identity import load_official_schedule, map_identities
from services.nba.market_pilot import evaluate_pilot, parse_snapshot, select_pilot
from services.nba.market_pilot import PilotRow
from services.nba.results import CompletedGame, load_result_file

ROOT = Path(__file__).resolve().parents[1]
TIP = datetime(2025, 11, 18, 0, 0, tzinfo=timezone.utc)


def test_sample_is_fixed_and_ignores_the_locked_season() -> None:
    games = load_result_file(ROOT / "data" / "nba" / "bref_completed_games.json").games
    links = map_identities(games, load_official_schedule(ROOT / "data" / "nba" / "official_schedule_2025_26.json")).links
    plan = select_pilot(games, links)
    assert 30 <= plan.sample_size <= 50
    assert plan.expected_credits == 10 * plan.expected_requests
    assert plan.expected_requests <= plan.sample_size
    assert all(game.official_game_id.startswith("00225") for game in plan.games)
    assert {game.role for game in plan.games} == {"home_favorite", "home_underdog"}
    assert {game.rating_band for game in plan.games} == {"large", "small"}
    assert len({game.league_date[:7] for game in plan.games}) >= 4


def test_snapshot_after_the_cutoff_is_rejected() -> None:
    game = CompletedGame(
        source_key="202511170DET",
        identity_source="bref_boxscore",
        canonical_key="bref:202511170DET",
        season_start_year=2025,
        league_date=TIP.date(),
        start_time=TIP,
        home_id="det",
        away_id="ind",
        home_name="Detroit Pistons",
        away_name="Indiana Pacers",
        home_score=100,
        away_score=90,
    )
    late = {
        "timestamp": (TIP + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": [],
    }
    quotes, rejection = parse_snapshot(late, game, "0022500242", TIP - timedelta(seconds=1))
    assert quotes == []
    assert rejection is not None and rejection.reason == "snapshot_after_cutoff"
    one_sided = {
        "timestamp": "2025-11-17T23:55:00Z",
        "data": [
            {
                "id": "event-1",
                "commence_time": "2025-11-18T00:00:00Z",
                "home_team": "Detroit Pistons",
                "away_team": "Indiana Pacers",
                "bookmakers": [
                    {
                        "key": "draftkings",
                        "last_update": "2025-11-17T23:40:00Z",
                        "markets": [{"key": "h2h", "outcomes": [{"name": "Detroit Pistons", "price": -150}]}],
                    }
                ],
            }
        ],
    }
    quotes, rejection = parse_snapshot(one_sided, game, "0022500242", TIP - timedelta(seconds=1))
    assert quotes == []
    assert rejection is not None and rejection.reason == "incomplete_market"


def test_blend_weight_is_chosen_on_the_earlier_games() -> None:
    early = [_row(index, elo="0.80", market="0.55", won=False) for index in range(6)]
    late = [_row(index + 10, elo="0.70", market="0.40", won=True) for index in range(4)]
    report = evaluate_pilot(early + late)
    assert report.status == "measured"
    assert report.early.blend_weight == "0"
    assert report.late.games == 4


def _row(index: int, *, elo: str, market: str, won: bool) -> PilotRow:
    moment = datetime(2025, 12, 1, tzinfo=timezone.utc) + timedelta(days=index)
    home = Decimal(elo)
    consensus = Decimal(market)
    return PilotRow(
        official_game_id=f"002250{index:04d}",
        league_date=moment.date().isoformat(),
        home_id="bos",
        away_id="nyk",
        home_won=won,
        model_version="nba-elo-v1",
        predicted_at=moment,
        home_elo_probability=home,
        away_elo_probability=Decimal(1) - home,
        quote_timestamp=moment - timedelta(hours=1),
        books=["draftkings"],
        raw_odds=[],
        consensus_home_probability=consensus,
        elo_minus_consensus=home - consensus,
        prediction_minus_quote_seconds=3600,
        status="comparable",
    )
