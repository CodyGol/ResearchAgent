"""Independent NBA probabilities. Historical rows come from the recorded extract. Short sequences are calculation fixtures."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from services.nba.availability import PlayerAvailability
from services.nba.elo import ELO_MEAN, EloState, begin_season, home_win_probability, rating_of, update_ratings
from services.nba.evaluate import evaluate_models, predict_upcoming, walk_forward
from services.nba.features import FEATURE_NAMES, feature_row, record_result
from services.nba.predictions import MemoryPredictionStore
from services.nba.results import CompletedGame, finals_from_league_schedule, load_result_file, parse_bref_schedule_html

ROOT = Path(__file__).resolve().parents[1]
EXTRACT = ROOT / "data" / "nba" / "bref_completed_games.json"
OPENING = (
    '<tr><th data-stat="date_game" csk="202510210OKC">'
    '<a href="/boxscores/index.fcgi?month=10&amp;day=21&amp;year=2025">Tue, Oct 21, 2025</a></th>'
    '<td data-stat="game_start_time">7:30p</td>'
    '<td data-stat="visitor_team_name"><a href="/teams/HOU/2026.html">Houston Rockets</a></td>'
    '<td data-stat="visitor_pts">124</td>'
    '<td data-stat="home_team_name"><a href="/teams/OKC/2026.html">Oklahoma City Thunder</a></td>'
    '<td data-stat="home_pts">125</td>'
    '<td data-stat="box_score_text"><a href="/boxscores/202510210OKC.html">Box Score</a></td>'
    '<td data-stat="arena_name">Paycom Center</td></tr>'
)


def _game(index: int, *, season: int = 2024, home_won: bool = True) -> CompletedGame:
    start = datetime(2024, 10, 22, 23, 0, tzinfo=timezone.utc) + timedelta(days=index * 2)
    return CompletedGame(
        source_key=f"calc{index:04d}",
        identity_source="calculation_fixture",
        canonical_key=f"calc:{index:04d}",
        season_start_year=season,
        league_date=start.date(),
        start_time=start,
        home_id="bos",
        away_id="nyk",
        home_name="Boston Celtics",
        away_name="New York Knicks",
        home_score=110 if home_won else 100,
        away_score=100 if home_won else 110,
    )


def test_bref_opening_game_uses_the_boxscore_key() -> None:
    parsed = parse_bref_schedule_html(OPENING + '<tr><th data-stat="date_game" csk="202510220BOS">'
        '<td data-stat="game_start_time">7:00p</td>'
        '<td data-stat="visitor_team_name"><a>New York Knicks</a></td>'
        '<td data-stat="visitor_pts"></td>'
        '<td data-stat="home_team_name"><a>Boston Celtics</a></td>'
        '<td data-stat="home_pts"></td>'
        '<td data-stat="arena_name">TD Garden</td></tr>')
    assert len(parsed.games) == 1
    game = parsed.games[0]
    assert game.source_key == "202510210OKC"
    assert game.canonical_key == "bref:202510210OKC"
    assert game.identity_source == "bref_boxscore"
    assert game.league_date.isoformat() == "2025-10-21"
    assert game.away_id == "hou" and game.away_score == 124
    assert game.home_id == "okc" and game.home_score == 125
    assert game.arena == "Paycom Center"


def test_bref_rejects_unknown_names_and_ties() -> None:
    html = (
        '<tr><th data-stat="date_game" csk="202510210BOS">'
        '<td data-stat="game_start_time">7:00p</td>'
        '<td data-stat="visitor_team_name"><a>Seattle SuperSonics</a></td>'
        '<td data-stat="visitor_pts">100</td>'
        '<td data-stat="home_team_name"><a>Boston Celtics</a></td>'
        '<td data-stat="home_pts">100</td>'
        '<td data-stat="arena_name">TD Garden</td></tr>'
    )
    parsed = parse_bref_schedule_html(html)
    assert parsed.games == []
    assert parsed.rejections[0].reason == "unknown_team"


def test_league_final_keeps_the_official_game_id() -> None:
    document = {
        "leagueSchedule": {
            "gameDates": [
                {
                    "games": [
                        {
                            "gameId": "0022500001",
                            "gameStatus": 3,
                            "gameDate": "10/21/2025",
                            "gameDateTimeUTC": "2025-10-22T02:30:00Z",
                            "arenaName": "Paycom Center",
                            "homeTeam": {"teamId": 1610612760, "teamTricode": "OKC", "score": 125},
                            "awayTeam": {"teamId": 1610612745, "teamTricode": "HOU", "score": 124},
                        }
                    ]
                }
            ]
        }
    }
    parsed = finals_from_league_schedule(document)
    assert parsed.rejections == []
    assert parsed.games[0].canonical_key == "nba:0022500001"
    assert parsed.games[0].identity_source == "nba_game_id"
    assert parsed.games[0].home_won is True


def test_elo_is_reproducible_and_does_not_use_the_game_itself() -> None:
    games = [_game(index, home_won=index % 2 == 0) for index in range(6)]
    first = walk_forward(games, block_size=1, fit_steps=10)
    second = walk_forward(games, block_size=1, fit_steps=10)
    assert [item.model_dump(mode="json") for item in first.predictions] == [
        item.model_dump(mode="json") for item in second.predictions
    ]
    opening = next(item for item in first.predictions if item.canonical_game_id == "calc:0000" and item.model_id == "elo")
    assert opening.status == "abstained"
    state = begin_season(EloState(), 2024)
    before = home_win_probability(state, "bos", "nyk")
    update_ratings(state, "bos", "nyk", home_won=True)
    assert home_win_probability(state, "bos", "nyk") == before


def test_a_later_game_does_not_change_an_earlier_prediction() -> None:
    games = [_game(index, home_won=index % 3 != 0) for index in range(18)]
    early = walk_forward(games[:12], block_size=1, fit_steps=15)
    late = walk_forward(games, block_size=1, fit_steps=15)
    early_rows = {item.id: item.model_dump(mode="json") for item in early.predictions}
    for item in late.predictions:
        if item.id in early_rows:
            assert item.model_dump(mode="json") == early_rows[item.id]
    issued = [item for item in late.predictions if item.status == "issued"]
    assert issued
    assert all(item.predicted_at < next(game.start_time for game in games if game.canonical_key == item.canonical_game_id) for item in issued)
    assert all(item.feature_snapshot["market_inputs"] == [] for item in issued)


def test_predictions_are_immutable() -> None:
    games = [_game(index) for index in range(4)]
    store = MemoryPredictionStore()
    walked = walk_forward(games, store=store, block_size=1, fit_steps=5)
    original = walked.predictions[0]
    repeat = store.insert(original)
    changed = original.model_copy(update={"uncertainty": "replaced"})
    conflict = store.insert(changed)
    assert repeat.duplicates == 1
    assert conflict.conflicts == 1
    assert store.predictions[original.id].uncertainty == original.uncertainty


def test_season_regression_moves_toward_the_mean() -> None:
    state = begin_season(EloState(), 2024)
    state = update_ratings(state, "bos", "nyk", home_won=True)
    stronger = rating_of(state, "bos")
    regressed = begin_season(state, 2025)
    assert stronger > ELO_MEAN
    assert ELO_MEAN < rating_of(regressed, "bos") < stronger


def test_feature_columns_exclude_market_prices() -> None:
    row = feature_row(
        "bos",
        "nyk",
        datetime(2024, 11, 1, tzinfo=timezone.utc).date(),
        EloState(),
        {},
        data_cutoff=None,
    )
    payload = row.model_dump()
    payload["moneyline"] = -150
    with pytest.raises(ValidationError):
        type(row).model_validate(payload)
    assert "odds" not in " ".join(FEATURE_NAMES)
    assert "kalshi" not in " ".join(FEATURE_NAMES)


def test_upcoming_game_abstains_until_history_exists_and_ignores_availability_values() -> None:
    tip = datetime(2024, 12, 20, 0, 0, tzinfo=timezone.utc)
    empty = predict_upcoming(
        [],
        canonical_game_id="nba:upcoming",
        home_id="bos",
        away_id="nyk",
        league_date=tip.date(),
        start_time=tip,
        predicted_at=tip - timedelta(hours=2),
    )
    assert all(item.status == "abstained" and "availability_missing" in item.limitations for item in empty)
    history = [_game(index, home_won=index % 2 == 0) for index in range(16)]
    missing = predict_upcoming(
        history,
        canonical_game_id="nba:upcoming",
        home_id="bos",
        away_id="nyk",
        league_date=tip.date(),
        start_time=tip,
        predicted_at=tip - timedelta(hours=2),
        availability=PlayerAvailability(game_key="nba:upcoming", status="missing"),
    )
    validated = predict_upcoming(
        history,
        canonical_game_id="nba:upcoming",
        home_id="bos",
        away_id="nyk",
        league_date=tip.date(),
        start_time=tip,
        predicted_at=tip - timedelta(hours=2),
        availability=PlayerAvailability(game_key="nba:upcoming", status="validated", validated_at=tip - timedelta(hours=3)),
    )
    assert missing[0].status == "issued"
    assert missing[0].home_win_probability == validated[0].home_win_probability
    assert "availability_missing" in missing[0].limitations
    assert "availability_missing" not in validated[0].limitations
    with pytest.raises(ValueError):
        predict_upcoming(
            history,
            canonical_game_id="nba:late",
            home_id="bos",
            away_id="nyk",
            league_date=history[0].league_date,
            start_time=history[-1].start_time,
            predicted_at=history[0].start_time,
        )


def test_recorded_extract_and_out_of_sample_report() -> None:
    parsed = load_result_file(EXTRACT)
    assert parsed.rejections == []
    assert len(parsed.games) >= 1200
    assert parsed.games[0].source_key == "202510210OKC"
    assert parsed.games[0].away_score == 124 and parsed.games[0].home_score == 125
    assert all(left.start_time <= right.start_time for left, right in zip(parsed.games, parsed.games[1:]))
    report = evaluate_models(parsed.games)
    assert report.status == "evaluated"
    assert report.held_out_games >= 200
    assert report.preferred_model == "elo"
    by_id = {score.model_id: score for score in report.scores}
    assert by_id["elo"].brier < by_id["logistic"].brier
    assert by_id["elo"].log_loss < by_id["logistic"].log_loss
    assert by_id["elo"].brier < by_id["constant_home_rate"].brier
    assert any("0.10" in item for item in report.limitations)
    assert any("box scores" in gap for gap in report.data_gaps)
    assert any("availability" in gap for gap in report.data_gaps)
    reliability = [item for item in report.slices if item.slice_name.startswith("home_probability")]
    assert reliability
    assert all(item.mean_predicted is not None and item.observed_rate is not None for item in reliability)
    histories: dict = {}
    row = feature_row("bos", "nyk", parsed.games[0].league_date, EloState(), histories, data_cutoff=None)
    record_result(histories, parsed.games[0])
    again = feature_row("bos", "nyk", parsed.games[0].league_date, EloState(), {}, data_cutoff=None)
    assert row == again
