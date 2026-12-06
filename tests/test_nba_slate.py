"""The slate comes from the schedule. Market rows do not create or remove games."""

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.nba.game_view import GameNotFound, ScheduleGame, build_game_view
from services.nba.prospective import ProspectiveObservation
from services.nba.slate import build_slate, parse_schedule_document

ROOT = Path(__file__).resolve().parents[1]
TIP = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)


def test_filters_and_games_without_markets() -> None:
    schedule = parse_schedule_document(
        _document(
            [
                _card("0022601202", 1, "12/04/2026", "2026-12-05T00:00:00Z", "ATL", 1610612737, "BOS", 1610612738),
                _card("0022600340", 3, "12/03/2026", "2026-12-04T03:00:00Z", "POR", 1610612757, "UTA", 1610612762, 118, 109),
            ]
        )
    )
    slate = build_slate(schedule, [], None, status="upcoming")
    assert [game.official_game_id for game in slate.games] == ["0022601202"]
    assert slate.games[0].market.freshness == "unavailable"
    assert slate.games[0].home_score is None
    assert slate.games[0].away.wins is None
    completed = build_slate(schedule, [], None, status="completed")
    assert [game.official_game_id for game in completed.games] == ["0022600340"]
    assert completed.games[0].home_score == 118
    assert completed.games[0].away_score == 109


def test_in_window_consensus_and_outside_window_prices() -> None:
    schedule = parse_schedule_document(
        _document(
            [
                _card("0022600340", 3, "12/03/2026", "2026-12-04T03:00:00Z", "POR", 1610612757, "UTA", 1610612762, 118, 109),
                _card("0022600337", 3, "12/03/2026", "2026-12-04T00:30:00Z", "MIA", 1610612748, "WAS", 1610612764, 125, 121),
            ]
        )
    )
    observations = [
        _quote("inside", "0022600340", "2026-12-03", "por", "uta", TIP, window="inside", home_no_vig="0.77617368", away_no_vig="0.22382632"),
        _consensus_row("0022600340"),
        _kalshi("0022600340", "por", "0.7900"),
        _quote("outside", "0022600337", "2026-12-03", "mia", "was", TIP, window="before_window", home_no_vig="0.78775940", away_no_vig="0.21224060"),
    ]
    slate = build_slate(schedule, observations, [])
    priced = next(game for game in slate.games if game.official_game_id == "0022600340")
    outside = next(game for game in slate.games if game.official_game_id == "0022600337")
    assert priced.market.freshness == "in_window"
    assert priced.market.consensus_home == "0.77617368"
    assert priced.market.book_count == 1
    assert priced.market.kalshi_home_ask == "0.7900"
    assert outside.market.freshness == "outside_window"
    assert outside.market.consensus_home is None
    assert outside.market.observed_at is not None


def test_duplicate_schedule_rows_collapse() -> None:
    card = _card("0022601202", 1, "12/04/2026", "2026-12-05T00:00:00Z", "ATL", 1610612737, "BOS", 1610612738)
    loaded = parse_schedule_document(_document([card, dict(card)]))
    assert [game.official_game_id for game in loaded.games] == ["0022601202"]
    assert loaded.coverage.omission_reasons["duplicate_game"] == 1


def test_schedule_game_without_observations_has_matchup_and_empty_markets() -> None:
    schedule = ScheduleGame(
        official_game_id="0022601202",
        league_date="2026-12-04",
        tipoff=TIP,
        home_id="atl",
        away_id="bos",
        status="scheduled",
    )
    view = build_game_view("0022601202", [], [], schedule=schedule, now=datetime(2026, 12, 4, 12, tzinfo=timezone.utc))
    assert view.game.home_name == "Atlanta Hawks"
    assert view.game.status == "scheduled"
    assert view.game.home_score is None
    assert view.markets.consensus.available is False
    assert view.markets.spreads.available is False
    assert view.markets.moneylines == []
    assert view.kalshi == []
    assert view.teams["home"].form_available is True
    assert view.teams["home"].games_counted == 0


def test_missing_results_are_not_zero() -> None:
    schedule = ScheduleGame(
        official_game_id="0022601202",
        league_date="2026-12-04",
        tipoff=TIP,
        home_id="atl",
        away_id="bos",
        status="scheduled",
    )
    view = build_game_view("0022601202", [], None, schedule=schedule)
    assert view.teams["home"].form_available is False
    assert view.teams["home"].record is None
    assert view.teams["home"].games_counted is None


def test_unknown_id_is_still_absent() -> None:
    with pytest.raises(GameNotFound):
        build_game_view("0022600000", [], [])


def test_stored_schedule_lists_a_game_with_no_market_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = ROOT / "data" / "nba" / "nba_com_games_schedule.json"
    if not snapshot.is_file():
        pytest.skip("schedule snapshot is not present")
    frozen = ROOT / "tests" / "fixtures" / "nba" / "observations_snapshot.jsonl"
    monkeypatch.setattr("services.nba.slate.OBSERVATION_PATH", frozen)
    monkeypatch.setattr("services.nba.game_view.OBSERVATION_PATH", frozen)
    from api import app

    client = TestClient(app)
    listed = client.get("/nba/games", params={"date": "2026-12-05", "status": "upcoming"})
    assert listed.status_code == 200
    body = listed.json()
    assert body["schedule"]["retrieved_at"]
    assert body["games"]
    game_id = body["games"][0]["official_game_id"]
    assert body["games"][0]["market"]["freshness"] == "unavailable"
    detail = client.get(f"/nba/games/{game_id}")
    assert detail.status_code == 200
    game = detail.json()
    assert game["game"]["official_game_id"] == game_id
    assert game["markets"]["consensus"]["available"] is False
    assert game["markets"]["spreads"]["available"] is False
    assert game["teams"]["home"]["name"]
    portland = client.get("/nba/games/0022600340")
    assert portland.status_code == 200
    assert portland.json()["markets"]["consensus"]["home_probability"] == "0.77617368"
    missing = client.get("/nba/games/0022600000")
    assert missing.status_code == 404


def _document(games: list[dict]) -> dict:
    return {
        "source": "https://www.nba.com/games?date={league_date}",
        "retrieved_at": "2026-12-04T21:21:54Z",
        "coverage": {"dates_failed": []},
        "leagueSchedule": {"seasonYear": "2026-27", "gameDates": [{"gameDate": "12/04/2026", "games": games}]},
    }


def _card(
    game_id: str,
    status: int,
    league_date: str,
    tipoff: str,
    home: str,
    home_team_id: int,
    away: str,
    away_team_id: int,
    home_score: int | None = None,
    away_score: int | None = None,
) -> dict:
    home_team: dict = {"teamId": home_team_id, "teamTricode": home}
    away_team: dict = {"teamId": away_team_id, "teamTricode": away}
    if home_score is not None:
        home_team["score"] = home_score
        away_team["score"] = away_score
    return {
        "gameId": game_id,
        "gameStatus": status,
        "gameStatusText": "Final" if status == 3 else "7:00 pm ET",
        "gameDate": league_date,
        "gameDateTimeUTC": tipoff,
        "seasonType": "Regular Season",
        "homeTeam": home_team,
        "awayTeam": away_team,
    }


def _quote(identity: str, game_id: str, league_date: str, home: str, away: str, tipoff: datetime, **fields: object) -> ProspectiveObservation:
    payload: dict[str, object] = {
        "observation_id": identity,
        "official_game_id": game_id,
        "league_date": league_date,
        "home_id": home,
        "away_id": away,
        "tipoff": tipoff,
        "kind": "sportsbook",
        "market_type": "h2h",
        "status": "valid",
        "window": "inside",
        "comparable": True,
        "observed_at": tipoff,
        "bookmaker": "fanduel",
        "home_american": -400,
        "away_american": 336,
    }
    payload.update(fields)
    return ProspectiveObservation.model_validate(payload)


def _kalshi(game_id: str, yes_team: str, yes_ask: str) -> ProspectiveObservation:
    return ProspectiveObservation.model_validate(
        {
            "observation_id": f"kalshi-{game_id}-{yes_team}",
            "official_game_id": game_id,
            "league_date": "2026-12-03",
            "home_id": "por",
            "away_id": "uta",
            "tipoff": TIP,
            "kind": "kalshi",
            "market_type": "kalshi",
            "status": "valid",
            "window": "inside",
            "comparable": False,
            "observed_at": TIP,
            "ticker": "KXNBAGAME-26DEC03UTAPOR-POR",
            "yes_team_id": yes_team,
            "yes_bid": "0.7800",
            "yes_ask": yes_ask,
            "no_bid": "0.2100",
            "no_ask": "0.2200",
        }
    )


def _consensus_row(game_id: str) -> ProspectiveObservation:
    return ProspectiveObservation.model_validate(
        {
            "observation_id": f"consensus-{game_id}",
            "official_game_id": game_id,
            "league_date": "2026-12-03",
            "home_id": "por",
            "away_id": "uta",
            "tipoff": TIP,
            "kind": "consensus",
            "market_type": "h2h",
            "status": "valid",
            "window": "inside",
            "comparable": True,
            "observed_at": TIP,
            "bookmaker": "consensus",
            "home_no_vig": "0.77617368",
            "away_no_vig": "0.22382632",
        }
    )
