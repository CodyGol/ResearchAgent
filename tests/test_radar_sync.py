"""ATS sync routes and the radar dead-man's switch. No live feeds."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

import api
from services.nba.ats_log import _CACHE
from services.nba.radar import (
    AtsSyncResult,
    RadarFeedError,
    _refresh_nba_ats_if_final,
    freshness_report,
    just_turned_final,
    radar_freshness,
    run_tick,
    sync_ats,
)


def test_freshness_is_ok_through_five_minutes_and_stale_after() -> None:
    now = datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)
    fresh = freshness_report(now - timedelta(minutes=5), now)
    assert fresh["status"] == "ok"
    assert fresh["age_seconds"] == 300
    stale = freshness_report(now - timedelta(minutes=5, seconds=1), now)
    assert stale["status"] == "stale"
    assert stale["age_seconds"] == 301
    missing = freshness_report(None, now)
    assert missing == {"status": "stale", "last_tick_at": None, "age_seconds": None}


def test_only_a_live_to_final_transition_counts() -> None:
    slate = [{"gameId": "1", "gameStatus": 3}, {"gameId": "2", "gameStatus": 3}]
    assert just_turned_final(slate, {"1": {"game_status": 2}, "2": {"game_status": 3}}) is True
    assert just_turned_final(slate, {"1": {"game_status": 3}}) is False
    assert just_turned_final([{"gameId": "1", "gameStatus": 2}], {"1": {"game_status": 2}}) is False


def test_a_failed_final_sync_does_not_raise(monkeypatch) -> None:
    def boom(league: str, now: datetime | None = None) -> AtsSyncResult:
        raise RuntimeError("feed down")

    monkeypatch.setattr("services.nba.radar.sync_ats", boom)
    _refresh_nba_ats_if_final([{"gameId": "1", "gameStatus": 3}], {"1": {"game_status": 2}})


def test_sync_upserts_one_league_and_clears_only_that_log_cache(monkeypatch) -> None:
    written: dict[str, list[dict[str, str]]] = {}

    def fake_nba(now: datetime | None = None) -> list[dict[str, str]]:
        return [{"team_abbr": "BOS", "updated_at": "2026-12-15T23:00:00+00:00"}]

    def write(rows: list[dict[str, str]]) -> None:
        written["rows"] = rows

    monkeypatch.setattr("services.nba.radar.fetch_team_states", fake_nba)
    monkeypatch.setattr("services.nba.radar._write_team_state", write)
    _CACHE["nba:BOS:0"] = (0.0, [])
    _CACHE["nfl:SF:0"] = (0.0, [])
    try:
        result = sync_ats("nba")
        assert "nba:BOS:0" not in _CACHE
        assert "nfl:SF:0" in _CACHE
    finally:
        _CACHE.pop("nba:BOS:0", None)
        _CACHE.pop("nfl:SF:0", None)
    assert result.model_dump() == {
        "status": "ok",
        "league": "nba",
        "teams_updated": 1,
        "synced_at": "2026-12-15T23:00:00+00:00",
    }
    assert written["rows"][0]["team_abbr"] == "BOS"


def test_sync_routes_fail_closed_and_return_the_summary(monkeypatch) -> None:
    monkeypatch.setenv("RADAR_SECRET", "radar-secret")

    def fake(league: str, now: datetime | None = None) -> AtsSyncResult:
        count = 30 if league == "nba" else 32
        return AtsSyncResult(status="ok", league=league, teams_updated=count, synced_at="2026-12-15T23:00:00+00:00")

    monkeypatch.setattr(api, "sync_ats", fake)
    client = TestClient(api.app)
    assert client.post("/internal/sync/nba-ats").status_code == 401
    assert client.post("/internal/sync/nfl-ats", headers={"X-Radar-Secret": "wrong"}).status_code == 401
    nba = client.post("/internal/sync/nba-ats", headers={"X-Radar-Secret": "radar-secret"})
    nfl = client.post("/internal/sync/nfl-ats", headers={"X-Radar-Secret": "radar-secret"})
    assert nba.status_code == 200
    assert nba.json()["league"] == "nba"
    assert nba.json()["teams_updated"] == 30
    assert nfl.json() == {
        "status": "ok",
        "league": "nfl",
        "teams_updated": 32,
        "synced_at": "2026-12-15T23:00:00+00:00",
    }


def test_health_radar_is_public_idle_when_quiet_and_500_when_stale(monkeypatch) -> None:
    client = TestClient(api.app)
    monkeypatch.setattr(api, "radar_freshness", lambda now: {"status": "ok", "last_tick_at": "t", "age_seconds": 12})
    ok = client.get("/health/radar")
    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"

    last = "2026-12-16T02:00:00+00:00"
    monkeypatch.setattr(api, "radar_freshness", lambda now: {"status": "idle", "last_tick_at": last, "age_seconds": 21600})
    quiet = client.get("/health/radar")
    assert quiet.status_code == 200
    assert quiet.json() == {"status": "idle", "last_tick_at": last, "age_seconds": 21600}

    monkeypatch.setattr(api, "radar_freshness", lambda now: {"status": "stale", "last_tick_at": last, "age_seconds": 301})
    stale = client.get("/health/radar")
    assert stale.status_code == 500
    assert stale.json()["status"] == "stale"


def test_stale_tick_is_idle_only_when_no_game_is_active(monkeypatch) -> None:
    now = datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc)
    last = now - timedelta(hours=6)
    monkeypatch.setattr("services.nba.radar._latest_tick_at", lambda: last)
    monkeypatch.setattr("services.nba.radar._scoreboard", lambda: [{"espnState": "post", "tipoff": None}])
    quiet = radar_freshness(now)
    assert quiet["status"] == "idle"
    assert quiet["last_tick_at"] == last.isoformat()
    assert quiet["age_seconds"] == 21600

    monkeypatch.setattr("services.nba.radar._scoreboard", lambda: [{"espnState": "in", "tipoff": None}])
    live = radar_freshness(now)
    assert live["status"] == "stale"
    assert live["age_seconds"] == 21600

    monkeypatch.setattr(
        "services.nba.radar._scoreboard",
        lambda: [{"espnState": "pre", "tipoff": now + timedelta(minutes=20)}],
    )
    assert radar_freshness(now)["status"] == "stale"

    def down() -> list[dict]:
        raise RadarFeedError("scoreboard request failed")

    monkeypatch.setattr("services.nba.radar._scoreboard", down)
    assert radar_freshness(now)["status"] == "stale"

    fresh_at = now - timedelta(seconds=30)
    called = {"scoreboard": 0}

    def unused() -> list[dict]:
        called["scoreboard"] += 1
        return [{"espnState": "in", "tipoff": None}]

    monkeypatch.setattr("services.nba.radar._latest_tick_at", lambda: fresh_at)
    monkeypatch.setattr("services.nba.radar._scoreboard", unused)
    assert radar_freshness(now)["status"] == "ok"
    assert called["scoreboard"] == 0


def test_second_tick_claims_once_and_does_not_resend(monkeypatch) -> None:
    now = datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc)
    sent: list[str] = []
    claimed: list[dict[str, object]] = []
    seen: set[str] = set()
    slate = [
        {
            "gameId": "g1",
            "espnState": "in",
            "gameStatus": 2,
            "period": 2,
            "gameClock": "0:00",
            "clockSeconds": 0.0,
            "statusName": "STATUS_HALFTIME",
            "completed": False,
            "lastPlay": "",
            "gameDate": "2026-12-17",
            "tipoff": now,
            "awayTeam": {"teamTricode": "BOS", "score": 48},
            "homeTeam": {"teamTricode": "NYK", "score": 55},
        }
    ]

    def claim(**kwargs: object) -> bool:
        key = str(kwargs["alert_key"])
        if key in seen:
            return False
        seen.add(key)
        claimed.append(kwargs)
        return True

    monkeypatch.setattr("services.nba.radar._scoreboard", lambda: slate)
    monkeypatch.setattr("services.nba.radar.fetch_nba_books", lambda: {})
    monkeypatch.setattr("services.nba.radar._load_baselines", lambda game_ids: {
        "g1": {"close": {"kalshi_away_ask": 70, "kalshi_home_ask": 50}, "latest": {"period": 2, "clock": "12:00"}}
    })
    monkeypatch.setattr("services.nba.radar._saved_lines", lambda: {})
    monkeypatch.setattr("services.nba.radar._insert_snapshots", lambda rows: len(rows))
    monkeypatch.setattr("services.nba.radar._write_games", lambda rows, keep_ids: None)
    monkeypatch.setattr("services.nba.radar._refresh_nba_ats_if_final", lambda board, saved: None)
    monkeypatch.setattr("services.nba.radar._sent_marks", lambda game_ids: [])
    monkeypatch.setattr("services.nba.radar._alert_summaries", lambda ready: {})
    monkeypatch.setattr("services.nba.radar.get_kalshi_orderbook", lambda ticker: None)
    monkeypatch.setattr("services.nba.radar._send_telegram", lambda text: sent.append(text) or True)
    monkeypatch.setattr("services.nba.radar._record_sent", claim)
    monkeypatch.setattr(
        "services.nba.radar.quote_for",
        lambda books, away, home, game_date: {
            "kalshi_away_bid": 38,
            "kalshi_away_ask": 40,
            "kalshi_away_ticker": "KX-BOS",
            "kalshi_home_bid": 33,
            "kalshi_home_ask": 35,
            "kalshi_home_ticker": "KX-NYK",
            "kalshi_open_interest": 10000,
        },
    )

    run_tick(now)
    run_tick(now)

    assert len(sent) == 1
    assert sum(1 for row in claimed if row["tier"] == "SUB_60") == 1
    assert sum(1 for row in claimed if row["tier"] == "TIER_1") == 1
