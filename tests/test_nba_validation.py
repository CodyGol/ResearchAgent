"""Identity crosswalk and chronological Elo checks. No network and no odds provider."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from services.nba.benchmark import compare_to_market
from services.nba.diagnostics import build_validation_report, period_map, replay_elo
from services.nba.elo import ELO_HOME, ELO_K, ELO_REGRESSION, ELO_VERSION
from services.nba.identity import load_official_schedule, map_identities, parse_official_schedule
from services.nba.results import CompletedGame, load_result_file
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTRACT = ROOT / "data" / "nba" / "bref_completed_games.json"
OFFICIAL = ROOT / "data" / "nba" / "official_schedule_2025_26.json"
SOURCE = "https://data.nba.com/data/10s/v2015/json/mobile_teams/nba/2025/league/00_full_schedule.json"


def _official(**overrides: object) -> dict[str, object]:
    row = {
        "game_id": "0022500001",
        "game_code": "20251021/HOUOKC",
        "league_date": "2025-10-21",
        "utc_date": "2025-10-22",
        "home_tricode": "OKC",
        "away_tricode": "HOU",
        "home_team_id": 1610612760,
        "away_team_id": 1610612745,
        "status_code": "3",
        "status_text": "Final",
        "postponed_status": "I",
        "arena": "Paycom Center",
    }
    row.update(overrides)
    return {"source": SOURCE, "retrieved_at": "2026-12-03T18:45:00+00:00", "games": [row]}


def _completed(**overrides: object) -> CompletedGame:
    values: dict[str, object] = {
        "source_key": "202510210OKC",
        "identity_source": "bref_boxscore",
        "canonical_key": "bref:202510210OKC",
        "season_start_year": 2025,
        "league_date": date(2025, 10, 21),
        "start_time": datetime(2025, 10, 21, 23, 30, tzinfo=timezone.utc),
        "home_id": "okc",
        "away_id": "hou",
        "home_name": "Oklahoma City Thunder",
        "away_name": "Houston Rockets",
        "home_score": 125,
        "away_score": 124,
    }
    values.update(overrides)
    return CompletedGame.model_validate(values)


def test_mapping_requires_team_ids_and_league_date() -> None:
    parsed = parse_official_schedule(_official())
    mapped = map_identities([_completed()], parsed)
    assert mapped.mapped == 1
    assert mapped.links[0].official_game_id == "0022500001"
    assert mapped.links[0].evidence == ["home_team", "away_team", "league_date", "game_code"]
    assert mapped.utc_date_differs == 1
    assert mapped.utc_join_would_differ == 1
    swapped = _completed(home_id="hou", away_id="okc", home_name="Houston Rockets", away_name="Oklahoma City Thunder")
    assert map_identities([swapped], parsed).mapped == 0
    next_day = _completed(league_date=date(2025, 10, 22), source_key="202510220OKC", canonical_key="bref:202510220OKC")
    assert map_identities([next_day], parsed).unmapped == 1


def test_ambiguous_and_postponed_games_are_not_joined() -> None:
    first = _official()["games"][0]
    second = dict(first)
    second["game_id"] = "0022500099"
    postponed = dict(first)
    postponed["game_id"] = "0022500100"
    postponed["league_date"] = "2025-11-01"
    postponed["game_code"] = "20251101/HOUBOS"
    postponed["home_tricode"] = "BOS"
    postponed["home_team_id"] = 1610612738
    postponed["status_text"] = "Postponed"
    postponed["postponed_status"] = "P"
    document = {"source": SOURCE, "games": [first, second, postponed]}
    parsed = parse_official_schedule(document)
    report = map_identities(
        [
            _completed(),
            _completed(
                source_key="202511050BOS",
                canonical_key="bref:202511050BOS",
                league_date=date(2025, 11, 5),
                start_time=datetime(2025, 11, 6, 0, 30, tzinfo=timezone.utc),
                home_id="bos",
                away_id="hou",
                home_name="Boston Celtics",
            ),
        ],
        parsed,
    )
    assert report.ambiguous == 1
    assert report.mapped == 0
    assert report.official_postponed_excluded == 1
    assert report.unmapped == 1


def test_official_team_id_mismatch_is_rejected() -> None:
    parsed = parse_official_schedule(_official(home_team_id=1610612738))
    assert parsed.games == []
    assert parsed.rejections[0].reason == "team_id_mismatch"
    assert map_identities([_completed()], parsed).mapped == 0


def test_recorded_extract_maps_opening_night_and_leaves_2026_unmapped() -> None:
    historical = load_result_file(EXTRACT).games
    parsed = load_official_schedule(OFFICIAL)
    report = map_identities(historical, parsed)
    assert report.mapped + report.unmapped + report.ambiguous == report.historical_games
    assert report.ambiguous == 0
    assert report.field_agreement == report.mapped
    opening = next(link for link in report.links if link.source_key == "202510210OKC")
    assert opening.official_game_id == "0022500001"
    assert opening.league_date == date(2025, 10, 21)
    assert opening.home_id == "okc" and opening.away_id == "hou"
    later = [game for game in historical if game.season_start_year == 2026]
    linked = {link.source_key for link in report.links}
    assert later and all(game.source_key not in linked for game in later)
    assert report.mapped_nonfinal > 0


def test_periods_keep_the_2026_season_out_of_training() -> None:
    games = load_result_file(EXTRACT).games
    periods, validation_starts, test_starts = period_map(games)
    assert test_starts is not None and test_starts >= date(2026, 10, 1)
    assert validation_starts is not None and validation_starts < test_starts
    assert all(periods[game.canonical_key] == "test" for game in games if game.season_start_year == 2026)
    assert "test" not in {periods[game.canonical_key] for game in games if game.season_start_year == 2025}


def test_a_later_result_does_not_change_an_earlier_elo_row() -> None:
    games = []
    for index in range(14):
        start = datetime(2025, 10, 22, 23, tzinfo=timezone.utc) + timedelta(days=index)
        games.append(
            CompletedGame(
                source_key=f"calc{index:04d}",
                identity_source="calculation_fixture",
                canonical_key=f"calc:{index:04d}",
                season_start_year=2025,
                league_date=start.date(),
                start_time=start,
                home_id="bos",
                away_id="nyk",
                home_name="Boston Celtics",
                away_name="New York Knicks",
                home_score=110 if index % 2 == 0 else 100,
                away_score=100 if index % 2 == 0 else 110,
            )
        )
    periods = {game.canonical_key: "train" for game in games}
    early, _starts = replay_elo(games[:12], periods, min_games=1)
    late, _starts = replay_elo(games, periods, min_games=1)
    late_by_key = {row.canonical_key: row.probability for row in late}
    assert early
    assert all(late_by_key[row.canonical_key] == row.probability for row in early)


def test_champion_rule_and_market_isolation() -> None:
    assert (ELO_K, ELO_HOME, ELO_REGRESSION) == (Decimal("20"), Decimal("100"), Decimal("0.75"))
    report = build_validation_report(load_result_file(EXTRACT).games)
    assert report.market_inputs == []
    assert report.champion.production_model == ELO_VERSION
    assert all(item.sent_to_test is False for item in report.variants)
    sent = [item for item in report.calibration if item.sent_to_test]
    if report.champion.survived_untouched_test:
        assert report.champion.model_id == f"{ELO_VERSION}+{report.champion.calibration_selected_on_validation}"
        assert len(sent) == 1
    else:
        assert report.champion.model_id == ELO_VERSION
        assert len(sent) <= 1
    assert report.test_games > 200
    assert report.validation_games > 200
    home = next(item for item in report.baseline if item.period == "test")
    assert home.observed_low is not None and home.observed_high is not None
    bucket = next(item for item in report.buckets if item.period == "test" and item.bucket == "0.4-0.5")
    assert bucket.games > 0
    assert bucket.calibration_error is not None
    comparison = compare_to_market(
        canonical_game_id="0022500001",
        identity="official",
        model_id="elo",
        model_version=ELO_VERSION,
        home_model_probability=Decimal("0.64"),
        tipoff=datetime(2025, 10, 21, 23, 30, tzinfo=timezone.utc),
        quote=None,
    )
    assert comparison.comparable is False
    assert comparison.reason == "no_historical_quote"
    assert comparison.home_model_probability == Decimal("0.64")
    assert comparison.home_no_vig_probability is None
