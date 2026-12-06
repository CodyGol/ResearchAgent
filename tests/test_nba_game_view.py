"""Game detail is computed from stored rows. No provider is called."""

from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.nba.game_view import GameNotFound, build_game_view, load_game_view
from services.nba.prospective import ProspectiveObservation
from services.nba.results import CompletedGame

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tests" / "fixtures" / "nba" / "observations_snapshot.jsonl"
TIP = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)


def test_portland_consensus_books_kalshi_and_missing_spread() -> None:
    view = load_game_view("0022600340", observation_path=SNAPSHOT, now=NOW)
    included = [book for book in view.markets.moneylines if book.included_in_consensus]
    assert view.markets.consensus.available is True
    assert view.markets.consensus.home_probability == "0.77617368"
    assert view.markets.consensus.away_probability == "0.22382632"
    assert view.markets.consensus.book_count == 9
    assert len(included) == 9
    assert view.markets.best_home is not None and view.markets.best_home.american == -400
    assert view.markets.best_away is not None and view.markets.best_away.american == 336
    assert view.markets.spreads.available is False
    assert "spread" in view.markets.spreads.reason.lower()
    portland = next(row for row in view.kalshi if row.ticker == "KXNBAGAME-26DEC03UTAPOR-POR" and row.executable)
    utah = next(row for row in view.kalshi if row.ticker == "KXNBAGAME-26DEC03UTAPOR-UTA" and row.executable)
    assert portland.yes_ask == "0.7900"
    assert portland.no_ask == "0.2200"
    assert portland.yes_ask_size == "211181.31"
    assert portland.no_ask_size == "79523.31"
    assert portland.last_trade_yes == "0.7900"
    assert utah.yes_ask == "0.2200"
    assert utah.yes_ask_size == "494954.80"
    assert view.model.version == "nba-elo-v1"
    assert view.model.home_probability == "0.88358307"
    assert view.model.generated_at == "2026-12-04T02:44:50Z"
    assert view.game.home_score == 118
    assert view.game.away_score == 109
    assert view.teams["home"].games_counted == view.teams["home"].record.wins + view.teams["home"].record.losses
    assert all(game.start_time < view.game.tipoff for game in view.history.home_recent)
    assert all(game.start_time < view.game.tipoff for game in view.history.away_recent)
    assert all(game.start_time < view.game.tipoff for game in view.history.head_to_head)
    assert view.game.status == "final"
    assert all(point.classification != "opening" for point in _movement(view))
    assert any(point.classification == "outside_window" for point in _movement(view))
    assert any(point.classification == "in_window" for point in _movement(view))
    assert any(point.kind == "consensus" and point.home_no_vig == "0.77617368" for point in _movement(view))


def test_outside_window_quotes_do_not_enter_consensus() -> None:
    view = load_game_view("0022600337", observation_path=SNAPSHOT, now=NOW)
    assert view.markets.consensus.available is False
    assert view.markets.consensus.book_count == 0
    assert view.markets.best_home is None
    assert any(book.window == "before_window" and not book.included_in_consensus for book in view.markets.moneylines)
    assert view.markets.spreads.available is False
    assert view.game.status == "final"


def test_pregame_form_excludes_games_after_tipoff() -> None:
    later = _completed("2026-12-04T04:00:00Z", "2026-12-04", "por", "uta", 140, 80)
    earlier = _completed("2026-12-02T03:00:00Z", "2026-12-01", "uta", "por", 90, 110)
    other_season = _completed("2025-12-02T03:00:00Z", "2025-12-01", "por", "den", 130, 70)
    other_season.season_start_year = 2025
    earlier_final = _row(
        "outcome-earlier",
        official_game_id="0022600338",
        kind="outcome",
        market_type="result",
        status="final",
        home_id="por",
        away_id="den",
        league_date="2026-12-02",
        tipoff=datetime(2026, 12, 3, 1, tzinfo=timezone.utc),
        observed_at=datetime(2026, 12, 3, 4, tzinfo=timezone.utc),
        home_score=100,
        away_score=90,
    )
    own_final = _row(
        "outcome-self",
        kind="outcome",
        market_type="result",
        status="final",
        home_score=118,
        away_score=90,
    )
    view = build_game_view(
        "0022600999",
        [
            _row("model-1", kind="model", market_type="elo", home_probability="0.50000000"),
            earlier_final,
            own_final,
        ],
        [later, earlier, other_season],
        now=NOW,
    )
    assert view.teams["home"].record.wins == 2
    assert view.teams["home"].record.losses == 0
    assert view.teams["home"].record.points_scored == 210
    assert view.teams["home"].record.points_allowed == 180
    assert view.teams["home"].last_five == ["W", "W"]
    assert view.teams["home"].rest_days == 1
    assert view.teams["home"].back_to_back is True
    assert view.teams["away"].record.wins == 0
    assert view.teams["away"].record.losses == 1
    assert all(game.start_time < "2026-12-04T03:00:00Z" for game in view.history.home_recent)
    assert len(view.history.head_to_head) == 1
    assert view.markets.consensus.available is False
    assert view.markets.moneylines == []
    assert view.kalshi == []
    assert view.markets.spreads.available is False


def test_unknown_game_is_not_invented() -> None:
    with pytest.raises(GameNotFound):
        build_game_view("0022600000", [], [], now=NOW)


def test_route_returns_the_stored_game(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("services.nba.game_view.OBSERVATION_PATH", SNAPSHOT)
    from api import app

    response = TestClient(app).get("/nba/games/0022600340")
    assert response.status_code == 200
    body = response.json()
    assert body["game"]["official_game_id"] == "0022600340"
    assert body["markets"]["consensus"]["home_probability"] == "0.77617368"
    assert body["markets"]["spreads"]["available"] is False
    assert body["movement"]
    missing = TestClient(app).get("/nba/games/0022600000")
    assert missing.status_code == 404
    rejected = TestClient(app).get("/nba/games/not-an-id")
    assert rejected.status_code == 400


def _movement(view):
    from services.nba.game_view import movement_points

    return movement_points(view)


def _row(identity: str, **fields: object) -> ProspectiveObservation:
    payload: dict[str, object] = {
        "observation_id": identity,
        "official_game_id": "0022600999",
        "league_date": "2026-12-03",
        "home_id": "por",
        "away_id": "uta",
        "tipoff": TIP,
        "kind": "model",
        "market_type": "elo",
        "status": "valid",
        "window": "inside",
        "comparable": False,
        "observed_at": TIP,
    }
    payload.update(fields)
    return ProspectiveObservation.model_validate(payload)


def _completed(start: str, league_date: str, home: str, away: str, home_score: int, away_score: int) -> CompletedGame:
    return CompletedGame(
        source_key=f"bref-{start}",
        identity_source="bref_boxscore",
        canonical_key=f"bref:{start}",
        season_start_year=2026,
        league_date=date.fromisoformat(league_date),
        start_time=datetime.fromisoformat(start.replace("Z", "+00:00")),
        home_id=home,
        away_id=away,
        home_name=home,
        away_name=away,
        home_score=home_score,
        away_score=away_score,
    )
