"""Refresh workflow with injected HTTP. No test reaches a provider or touches the real journal."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.nba import game_router, refresh as refresh_module
from services.nba.game_view import ScheduleGame, build_game_view, market_snapshot
from services.nba.prospective import AppendLog
from services.nba.refresh import RefreshPageError, refresh_authorized, refresh_slate
from services.nba.results import CompletedGame, load_result_file
from services.nba.schedule import parse_nba_schedule

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
IDS = {"por": 1610612757, "uta": 1610612762, "bos": 1610612738, "atl": 1610612737}
TRI = {"por": "POR", "uta": "UTA", "bos": "BOS", "atl": "ATL"}
NAMES = {"bos": "Boston Celtics", "atl": "Atlanta Hawks"}


def _card(game_id: str, status: int, league_date: str, tip: datetime, home: str, away: str, scores=None) -> dict:
    home_team = {"teamId": IDS[home], "teamTricode": TRI[home]}
    away_team = {"teamId": IDS[away], "teamTricode": TRI[away]}
    if scores:
        home_team["score"], away_team["score"] = scores
    return {
        "gameId": game_id,
        "gameStatus": status,
        "gameStatusText": "Final" if status == 3 else "7:00 pm ET",
        "gameDate": league_date,
        "gameDateTimeUTC": tip.isoformat().replace("+00:00", "Z"),
        "seasonType": "Regular Season",
        "homeTeam": home_team,
        "awayTeam": away_team,
    }


def _document(*cards: dict) -> dict:
    return {"leagueSchedule": {"gameDates": [{"gameDate": "x", "games": list(cards)}]}}


def _bref(path: Path) -> None:
    games = []
    for index, (day, home, away) in enumerate([(1, "por", "uta"), (1, "bos", "atl")]):
        games.append(
            CompletedGame(
                source_key=f"bref{index}",
                identity_source="bref_boxscore",
                canonical_key=f"bref:{index}",
                season_start_year=2026,
                league_date=f"2026-12-0{day}",
                start_time=datetime(2026, 12, day + 1, 1, 0, tzinfo=timezone.utc),
                home_id=home,
                away_id=away,
                home_name=home,
                away_name=away,
                home_score=100,
                away_score=90,
            ).model_dump(mode="json")
        )
    path.write_text(json.dumps({"games": games}))


def _upcoming(tip: datetime):
    document = _document(_card("0022601300", 1, "12/04/2026", tip, "atl", "bos"))
    return parse_nba_schedule(document).events


def _payload(tip: datetime, updated: datetime) -> list[object]:
    stamp = updated.isoformat().replace("+00:00", "Z")
    return [
        {
            "sport_key": "basketball_nba",
            "home_team": NAMES["atl"],
            "away_team": NAMES["bos"],
            "commence_time": tip.isoformat().replace("+00:00", "Z"),
            "bookmakers": [
                {
                    "key": "fanduel",
                    "last_update": stamp,
                    "markets": [
                        {
                            "key": "h2h",
                            "last_update": stamp,
                            "outcomes": [
                                {"name": NAMES["atl"], "price": -150},
                                {"name": NAMES["bos"], "price": 130},
                            ],
                        }
                    ],
                }
            ],
        }
    ]


class Spy:
    def __init__(self, payload=None, status: int = 200, raises: Exception | None = None) -> None:
        self.calls = 0
        self.payload = payload
        self.status = status
        self.raises = raises

    def __call__(self):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        audit = {
            "requests_made": 1,
            "http_status": self.status,
            "credits_last": 1,
            "credits_used": 4,
            "credits_remaining": 496,
        }
        if self.status != 200:
            return None, audit
        return self.payload, audit


def _paths(tmp_path: Path) -> dict:
    bref = tmp_path / "bref.json"
    _bref(bref)
    return {
        "observation_path": tmp_path / "observations.jsonl",
        "run_path": tmp_path / "runs.jsonl",
        "cursor_path": tmp_path / "supabase.cursor",
        "lock_path": tmp_path / "collector.lock",
        "results_path": bref,
        "schedule_path": tmp_path / "unused.json",
    }


def _run(tmp_path: Path, spy: Spy, tip: datetime, now: datetime = NOW, pages=None, sender=None, **extra):
    seen: list[str] = []

    def games_page(day: str) -> dict:
        seen.append(day)
        if pages is not None:
            return pages(day)
        return _document()

    summary = refresh_slate(
        now=now,
        games_page=games_page,
        odds=spy,
        kalshi=lambda events: ({}, {}, {}, 0),
        sender=sender or (lambda function, body: "persisted"),
        upcoming=_upcoming(tip),
        predictions={},
        **_paths(tmp_path),
        **extra,
    )
    return summary, seen


def test_one_odds_request_and_outside_window_label(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    spy = Spy(_payload(tip, NOW - timedelta(minutes=2)))
    summary, _ = _run(tmp_path, spy, tip)
    assert spy.calls == 1
    assert summary.ok and summary.odds_credits_used == 1
    assert summary.credits_remaining == 496
    assert summary.games_priced == 1
    rows = AppendLog(tmp_path / "observations.jsonl").observations()
    books = [row for row in rows if row.kind == "sportsbook"]
    assert books and all(row.window == "before_window" for row in books)
    assert all(row.status == "outside_window" and row.comparable is False for row in books)
    assert not any(row.window == "inside" for row in rows)
    runs = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    assert runs[0]["mode"] == "manual_refresh" and runs[0]["requests_made"] == 1
    assert runs[0]["historical_endpoint_called"] is False
    snapshot = market_snapshot([row for row in rows if row.official_game_id == "0022601300"], "atl", "bos")
    assert snapshot.freshness == "outside_window"
    assert snapshot.consensus_home is None and snapshot.consensus_away is None
    assert snapshot.latest_home is not None and snapshot.latest_window == "before_window"
    assert snapshot.latest_book_count == 1


def test_in_window_only_when_collected_inside_window(tmp_path: Path) -> None:
    tip = NOW + timedelta(minutes=15)
    spy = Spy(_payload(tip, NOW - timedelta(minutes=1)))
    summary, _ = _run(tmp_path, spy, tip)
    assert spy.calls == 1 and summary.ok
    rows = AppendLog(tmp_path / "observations.jsonl").observations()
    books = [row for row in rows if row.kind == "sportsbook"]
    assert books and all(row.window == "inside" and row.status == "valid" for row in books)


def test_provider_error_fails_closed_without_retry_or_prices(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    spy = Spy(status=500)
    summary, _ = _run(tmp_path, spy, tip)
    assert spy.calls == 1
    assert not summary.ok and summary.errors
    assert summary.games_priced == 0
    rows = AppendLog(tmp_path / "observations.jsonl").observations()
    assert not any(row.kind in {"sportsbook", "consensus"} for row in rows)
    runs = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    assert runs[0]["http_status"] == 500 and runs[0]["requests_made"] == 1


def test_transport_error_fails_closed_and_is_not_retried(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    spy = Spy(raises=ConnectionError("down"))
    summary, _ = _run(tmp_path, spy, tip)
    assert spy.calls == 1
    assert not summary.ok and "odds request failed" in summary.errors
    assert summary.games_priced == 0


def test_games_page_failure_stops_before_odds(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    spy = Spy(_payload(tip, NOW))

    def broken(day: str) -> dict:
        raise RefreshPageError("games page request failed")

    summary, _ = _run(tmp_path, spy, tip, pages=broken)
    assert spy.calls == 0
    assert not summary.ok and summary.odds_credits_used == 0
    assert not (tmp_path / "runs.jsonl").exists()


def test_lock_busy_makes_no_requests(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    spy = Spy(_payload(tip, NOW))
    summary, seen = _run(tmp_path, spy, tip, acquire=lambda path: None)
    assert spy.calls == 0 and seen == []
    assert summary.blocked and not summary.ok


def test_historical_endpoint_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(refresh_module, "current_odds_url", lambda: "https://x/v4/historical/sports/basketball_nba/odds")
    tip = NOW + timedelta(hours=9)
    spy = Spy(_payload(tip, NOW))
    summary, _ = _run(tmp_path, spy, tip)
    assert spy.calls == 0
    assert not summary.ok and "refusing the historical odds endpoint" in summary.errors


def test_finals_update_pregame_record_and_back_to_back(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    final_tip = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)

    def pages(day: str) -> dict:
        if day == "2026-12-03":
            return _document(_card("0022600999", 3, "12/03/2026", final_tip, "por", "uta", scores=(118, 109)))
        return _document()

    spy = Spy(_payload(tip, NOW - timedelta(minutes=2)))
    summary, seen = _run(tmp_path, spy, tip, pages=pages)
    assert seen == ["2026-12-02", "2026-12-03"]
    assert summary.finals_added == 1 and spy.calls == 1
    rows = AppendLog(tmp_path / "observations.jsonl").observations()
    outcomes = [row for row in rows if row.kind == "outcome"]
    assert [row.official_game_id for row in outcomes] == ["0022600999"]
    assert outcomes[0].home_score == 118 and outcomes[0].away_score == 109

    results = load_result_file(tmp_path / "bref.json").games
    next_tip = datetime(2026, 12, 5, 1, 0, tzinfo=timezone.utc)
    schedule = ScheduleGame(
        official_game_id="0022601400",
        league_date="2026-12-04",
        tipoff=next_tip,
        home_id="por",
        away_id="bos",
        status="scheduled",
    )
    view = build_game_view("0022601400", rows, results, schedule=schedule, now=NOW)
    home = view.teams["home"]
    assert home.record is not None and home.record.wins == 2 and home.record.losses == 0
    assert home.rest_days == 1 and home.back_to_back is True
    assert home.games_counted == 2


def test_finals_are_not_added_twice(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    final_tip = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)

    def pages(day: str) -> dict:
        return _document(_card("0022600999", 3, "12/03/2026", final_tip, "por", "uta", scores=(118, 109)))

    first, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, pages=pages)
    second, seen = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, pages=pages)
    assert first.finals_added == 1
    assert seen == []
    assert second.finals_added == 0


def test_unfinished_games_are_not_marked_final(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)

    def pages(day: str) -> dict:
        return _document(_card("0022600998", 2, "12/03/2026", NOW - timedelta(hours=8), "por", "uta", scores=(50, 49)))

    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW)), tip, pages=pages)
    assert summary.finals_added == 0


def test_sync_failure_does_not_trigger_a_second_odds_call(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    spy = Spy(_payload(tip, NOW - timedelta(minutes=2)))
    summary, _ = _run(tmp_path, spy, tip, sender=lambda function, body: "conflict")
    assert spy.calls == 1
    assert not summary.ok and "journal sync failed" in summary.errors
    assert summary.games_priced == 1


def test_authorization_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NBA_REFRESH_TOKEN", raising=False)
    monkeypatch.delenv("SPORTS_INGEST_TOKEN", raising=False)
    assert refresh_authorized("127.0.0.1", None) == (True, 403)
    assert refresh_authorized("10.0.0.5", None) == (False, 403)
    monkeypatch.setenv("NBA_REFRESH_TOKEN", "secret")
    assert refresh_authorized("10.0.0.5", "secret") == (True, 401)
    assert refresh_authorized("127.0.0.1", "wrong") == (False, 401)
    assert refresh_authorized("127.0.0.1", None) == (False, 401)


def test_route_rejects_get_and_unauthorized_post(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NBA_REFRESH_TOKEN", "secret")
    called: list[int] = []
    monkeypatch.setattr(game_router, "refresh_slate", lambda: called.append(1))
    app = FastAPI()
    app.include_router(game_router.router)
    client = TestClient(app)
    assert client.get("/nba/refresh").status_code in {404, 405}
    assert client.post("/nba/refresh").status_code == 401
    assert client.post("/nba/refresh", headers={"x-nba-refresh-token": "bad"}).status_code == 401
    assert called == []


def test_route_returns_summary_when_authorized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NBA_REFRESH_TOKEN", "secret")
    monkeypatch.setattr(
        game_router,
        "refresh_slate",
        lambda: refresh_module.RefreshSummary(ok=True, finals_added=2, games_priced=3, odds_credits_used=1),
    )
    app = FastAPI()
    app.include_router(game_router.router)
    response = TestClient(app).post("/nba/refresh", headers={"x-nba-refresh-token": "secret"})
    assert response.status_code == 200
    assert response.json()["games_priced"] == 3 and response.json()["odds_credits_used"] == 1


def _ledger(tmp_path: Path, *, at: datetime, remaining: int | None, requests: int = 1) -> None:
    from services.nba.prospective import CollectionRun, current_odds_url

    AppendLog(tmp_path / "runs.jsonl").append(
        CollectionRun(
            run_id=f"prior-{at.isoformat()}",
            observed_at=at,
            endpoint=current_odds_url(),
            requests_made=requests,
            http_status=200,
            credits_last=1,
            credits_remaining=remaining,
            mode="window",
        )
    )


def test_the_credit_floor_blocks_a_manual_refresh(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    _ledger(tmp_path, at=NOW - timedelta(hours=3), remaining=25)
    spy = Spy(_payload(tip, NOW))
    summary, _ = _run(tmp_path, spy, tip, credit_floor=25, cooldown_seconds=600)
    assert spy.calls == 0
    assert summary.blocked and not summary.ok and summary.odds_credits_used == 0
    assert any("credit floor" in error for error in summary.errors)
    assert len((tmp_path / "runs.jsonl").read_text().splitlines()) == 1  # nothing new recorded


def test_one_credit_above_the_floor_is_allowed(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    _ledger(tmp_path, at=NOW - timedelta(hours=3), remaining=26)
    spy = Spy(_payload(tip, NOW - timedelta(minutes=2)))
    summary, _ = _run(tmp_path, spy, tip, credit_floor=25, cooldown_seconds=600)
    assert spy.calls == 1 and summary.ok and not summary.blocked


def test_the_cooldown_blocks_a_second_manual_refresh(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    _ledger(tmp_path, at=NOW - timedelta(seconds=100), remaining=300)
    spy = Spy(_payload(tip, NOW))
    summary, _ = _run(tmp_path, spy, tip, credit_floor=25, cooldown_seconds=600)
    assert spy.calls == 0
    assert summary.blocked and not summary.ok
    assert any("try again in 500 seconds" in error for error in summary.errors)


def test_the_cooldown_ends_and_zero_disables_it(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    _ledger(tmp_path, at=NOW - timedelta(seconds=601), remaining=300)
    assert _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, credit_floor=25, cooldown_seconds=600)[0].ok

    other = tmp_path / "second"
    other.mkdir()
    _ledger(other, at=NOW - timedelta(seconds=1), remaining=300)
    spy = Spy(_payload(tip, NOW - timedelta(minutes=2)))
    assert _run(other, spy, tip, credit_floor=25, cooldown_seconds=0)[0].ok and spy.calls == 1


def test_a_run_without_a_request_does_not_start_the_cooldown(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    _ledger(tmp_path, at=NOW - timedelta(seconds=10), remaining=300, requests=0)
    spy = Spy(_payload(tip, NOW - timedelta(minutes=2)))
    summary, _ = _run(tmp_path, spy, tip, credit_floor=25, cooldown_seconds=600)
    assert spy.calls == 1 and summary.ok


def test_an_unreadable_ledger_refuses_the_request(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    (tmp_path / "runs.jsonl").write_text('{"run_id": "x"}\n')
    spy = Spy(_payload(tip, NOW))
    summary, _ = _run(tmp_path, spy, tip, credit_floor=25, cooldown_seconds=600)
    assert spy.calls == 0
    assert summary.blocked and any("credit ledger is unreadable" in error for error in summary.errors)


def test_the_run_row_records_the_request_time_and_provider_credits(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, credit_floor=25, cooldown_seconds=600)
    assert summary.ok
    row = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[-1])
    assert row["requested_at"] is not None and row["attempt"] == 1
    assert row["credits_last"] == 1 and row["credits_remaining"] == 496 and row["credits_used"] == 4
    assert row["http_status"] == 200


def test_route_answers_409_when_the_budget_guard_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NBA_REFRESH_TOKEN", "secret")
    monkeypatch.setattr(
        game_router,
        "refresh_slate",
        lambda: refresh_module.RefreshSummary(ok=False, blocked=True, errors=["odds credit floor reached"]),
    )
    app = FastAPI()
    app.include_router(game_router.router)
    response = TestClient(app).post("/nba/refresh", headers={"x-nba-refresh-token": "secret"})
    assert response.status_code == 409


def test_a_corrupt_ledger_stops_before_any_request(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    (tmp_path / "runs.jsonl").write_text("{not json}\n")
    spy = Spy(_payload(tip, NOW))
    with pytest.raises(ValueError):
        _run(tmp_path, spy, tip, credit_floor=25, cooldown_seconds=600)
    assert spy.calls == 0
