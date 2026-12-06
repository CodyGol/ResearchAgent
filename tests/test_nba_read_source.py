"""NBA_READ_SOURCE=supabase reads through a mocked PostgREST and matches the journal path."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.nba import game_router, game_view, observation_source, refresh as refresh_module, slate
from services.nba.prospective import AppendLog, ProspectiveObservation

ROOT = Path(__file__).resolve().parents[1]
KEY = "service-role-test-key"
URL = "https://example.supabase.co"
TIP = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
COLLECTED = datetime(2026, 12, 4, 2, 44, 50, tzinfo=timezone.utc)
OUTSIDE = datetime(2026, 12, 3, 19, 52, 55, tzinfo=timezone.utc)
GAME = "0022600340"

needs_snapshot = pytest.mark.skipif(
    not (ROOT / "data" / "nba" / "nba_com_games_schedule.json").is_file(),
    reason="schedule snapshot is not present",
)


def _row(identity: str, **fields: object) -> ProspectiveObservation:
    payload: dict[str, object] = {
        "observation_id": identity,
        "official_game_id": GAME,
        "league_date": "2026-12-03",
        "home_id": "por",
        "away_id": "uta",
        "tipoff": TIP,
        "kind": "sportsbook",
        "market_type": "h2h",
        "status": "valid",
        "window": "inside",
        "comparable": True,
        "observed_at": COLLECTED,
        "bookmaker": "fanduel",
        "home_american": -400,
        "away_american": 336,
        "home_no_vig": "0.7700",
        "away_no_vig": "0.2300",
    }
    payload.update(fields)
    return ProspectiveObservation.model_validate(payload)


def _observations() -> list[ProspectiveObservation]:
    books = [
        _row(f"book-{name}", bookmaker=name, home_american=home, away_american=away)
        for name, home, away in [("fanduel", -400, 336), ("draftkings", -380, 300), ("betmgm", -450, 360)]
    ]
    return [
        _row(
            "model",
            kind="model",
            market_type="elo",
            bookmaker=None,
            home_american=None,
            away_american=None,
            home_no_vig=None,
            away_no_vig=None,
            model_version="nba-elo-v1",
            home_probability="0.88358307",
            away_probability="0.11641693",
            predicted_at=COLLECTED,
        ),
        *books,
        _row(
            "consensus",
            kind="consensus",
            bookmaker="consensus",
            home_american=None,
            away_american=None,
            home_no_vig="0.77617368",
            away_no_vig="0.22382632",
        ),
        _row(
            "kalshi-por",
            kind="kalshi",
            market_type="kalshi",
            bookmaker=None,
            home_american=None,
            away_american=None,
            home_no_vig=None,
            away_no_vig=None,
            comparable=False,
            ticker="KXNBAGAME-26DEC03UTAPOR-POR",
            yes_team_id="por",
            yes_bid="0.7800",
            yes_ask="0.7900",
            no_bid="0.2100",
            no_ask="0.2200",
        ),
        _row(
            "outcome",
            kind="outcome",
            market_type="result",
            bookmaker=None,
            home_american=None,
            away_american=None,
            home_no_vig=None,
            away_no_vig=None,
            status="final",
            window="after_window",
            comparable=False,
            observed_at=TIP,
            home_score=118,
            away_score=109,
        ),
        _row(
            "outside-book",
            official_game_id="0022600337",
            home_id="mia",
            away_id="was",
            tipoff=datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc),
            window="before_window",
            status="outside_window",
            comparable=False,
            observed_at=OUTSIDE,
            bookmaker="fanduel",
            home_american=-460,
            away_american=360,
            home_no_vig="0.7877594",
            away_no_vig="0.2122406",
        ),
        # Another game's final that precedes tipoff and counts toward Portland's form.
        _row(
            "earlier-final",
            official_game_id="0022600999",
            league_date="2026-12-03",
            home_id="den",
            away_id="por",
            tipoff=datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc),
            kind="outcome",
            market_type="result",
            bookmaker=None,
            home_american=None,
            away_american=None,
            home_no_vig=None,
            away_no_vig=None,
            status="final",
            window="after_window",
            comparable=False,
            observed_at=datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc),
            home_score=100,
            away_score=110,
        ),
    ]


class FakePostgrest:
    """The subset of PostgREST the reader uses: eq filters, order, limit, offset, count=exact."""

    def __init__(self, rows: list[ProspectiveObservation], max_rows: int | None = None, count: bool = True) -> None:
        self.rows = [json.loads(row.model_dump_json()) for row in rows]
        self.max_rows = max_rows
        self.count = count
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["apikey"] == KEY and request.headers["authorization"] == f"Bearer {KEY}"
        assert request.url.path == "/rest/v1/nba_collection_observations"
        params = dict(request.url.params)
        data = [row for row in self.rows if self._matches(row, params)]
        data.sort(key=lambda row: (row["observed_at"], row["observation_id"]))
        offset, limit = int(params["offset"]), int(params["limit"])
        if self.max_rows is not None:
            limit = min(limit, self.max_rows)
        page = data[offset : offset + limit]
        headers: dict[str, str] = {}
        if self.count:
            span = f"{offset}-{offset + len(page) - 1}" if page else "*"
            headers["content-range"] = f"{span}/{len(data)}"
        status = 206 if offset + len(page) < len(data) else 200
        return httpx.Response(status, json=[{"payload": row} for row in page], headers=headers)

    @staticmethod
    def _matches(row: dict, params: dict[str, str]) -> bool:
        for column in ("official_game_id", "kind", "status"):
            if column in params:
                assert params[column].startswith("eq.")
                if row[column] != params[column][3:]:
                    return False
        return True


def _first_page(items: list, request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=items if request.url.params["offset"] == "0" else [])


def _use(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    monkeypatch.setattr(observation_source, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))


def _supabase_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NBA_READ_SOURCE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", URL)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", KEY)
    monkeypatch.delenv("NBA_REFRESH_TOKEN", raising=False)
    monkeypatch.delenv("SPORTS_INGEST_TOKEN", raising=False)


@pytest.fixture
def journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "observations.jsonl"
    log = AppendLog(path)
    for row in reversed(_observations()):  # storage order is not canonical order
        log.append(row)
    monkeypatch.setattr(slate, "OBSERVATION_PATH", path)
    monkeypatch.setattr(game_view, "OBSERVATION_PATH", path)
    monkeypatch.delenv("NBA_READ_SOURCE", raising=False)
    return path


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(game_router.router)
    return TestClient(app)


@needs_snapshot
def test_supabase_matches_journal_for_slate_and_detail(journal: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    local_slate = client.get("/nba/games").json()
    local_detail = client.get(f"/nba/games/{GAME}").json()
    assert local_slate["refresh_enabled"] is True
    assert local_detail["markets"]["consensus"]["home_probability"] == "0.77617368"

    fake = FakePostgrest(_observations())
    _supabase_env(monkeypatch)
    _use(monkeypatch, fake)
    cloud_slate = client.get("/nba/games").json()
    cloud_detail = client.get(f"/nba/games/{GAME}").json()

    assert cloud_slate.pop("refresh_enabled") is False
    local_slate.pop("refresh_enabled")
    assert cloud_slate == local_slate
    assert cloud_detail == local_detail
    # The single-game read filters by game and adds the final-outcome rows used for form.
    detail_queries = [dict(request.url.params) for request in fake.requests[-2:]]
    assert detail_queries[0]["official_game_id"] == f"eq.{GAME}"
    assert detail_queries[1]["kind"] == "eq.outcome" and detail_queries[1]["status"] == "eq.final"
    assert cloud_detail["teams"]["home"]["games_counted"] == local_detail["teams"]["home"]["games_counted"]


@needs_snapshot
def test_journal_remains_the_default_source(journal: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(request: httpx.Request) -> httpx.Response:
        raise AssertionError("journal mode must not call Supabase")

    _use(monkeypatch, forbidden)
    response = _client().get(f"/nba/games/{GAME}")
    assert response.status_code == 200
    assert observation_source.read_source() == "journal"


def test_pagination_reads_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _observations()
    _supabase_env(monkeypatch)
    monkeypatch.setattr(observation_source, "PAGE_SIZE", 3)
    fake = FakePostgrest(rows)
    _use(monkeypatch, fake)
    loaded = observation_source.load_observations(Path("unused"))
    assert len(loaded) == len(rows) and len({row.observation_id for row in loaded}) == len(rows)
    assert len(fake.requests) == 3
    assert [request.url.params["offset"] for request in fake.requests] == ["0", "3", "6"]


def test_pagination_follows_a_server_row_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _observations()
    _supabase_env(monkeypatch)
    _use(monkeypatch, FakePostgrest(rows, max_rows=2))
    assert len(observation_source.load_observations(Path("unused"))) == len(rows)


def test_pagination_without_a_count_header_stops_on_an_empty_page(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _observations()
    _supabase_env(monkeypatch)
    monkeypatch.setattr(observation_source, "PAGE_SIZE", 4)
    _use(monkeypatch, FakePostgrest(rows, count=False))
    assert len(observation_source.load_observations(Path("unused"))) == len(rows)


def test_canonical_order_ignores_storage_order(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _observations()
    assert [r.observation_id for r in observation_source.canonical_order(rows)] == [
        r.observation_id for r in observation_source.canonical_order(list(reversed(rows)))
    ]


def test_missing_credentials_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from config import settings

    _supabase_env(monkeypatch)
    monkeypatch.delenv("SUPABASE_URL")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY")
    monkeypatch.setattr(settings, "supabase_url", None)
    monkeypatch.setattr(settings, "supabase_key", None)
    _use(monkeypatch, lambda request: pytest.fail("no request without credentials"))
    client = _client()
    for path in ("/nba/games", f"/nba/games/{GAME}"):
        response = client.get(path)
        assert response.status_code == 503
        assert "credentials" in response.json()["detail"]


@pytest.mark.parametrize(
    ("handler", "detail"),
    [
        (lambda request: httpx.Response(500, text="boom"), "http 500"),
        (lambda request: httpx.Response(401, json={"message": "bad key"}), "http 401"),
        (lambda request: (_ for _ in ()).throw(httpx.ConnectError("down")), "ConnectError"),
        (lambda request: httpx.Response(200, text="<html>"), "non-JSON"),
        (lambda request: httpx.Response(200, json={"message": "not a list"}), "unexpected body"),
        (lambda request: _first_page([{"payload": {"observation_id": "x"}}], request), "did not validate"),
        (lambda request: _first_page([{"nothing": 1}], request), "missing its payload"),
    ],
)
def test_read_failures_fail_closed_without_empty_markets(monkeypatch: pytest.MonkeyPatch, handler, detail: str) -> None:
    _supabase_env(monkeypatch)
    _use(monkeypatch, handler)
    client = _client()
    for path in ("/nba/games", f"/nba/games/{GAME}"):
        response = client.get(path)
        assert response.status_code == 502
        assert detail in response.json()["detail"]
        assert KEY not in response.text


def test_truncated_read_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    _supabase_env(monkeypatch)

    def short(request: httpx.Request) -> httpx.Response:
        if request.url.params["offset"] == "0":
            return httpx.Response(206, json=[], headers={"content-range": "*/5"})
        return httpx.Response(200, json=[])

    _use(monkeypatch, short)
    with pytest.raises(observation_source.ObservationSourceError) as caught:
        observation_source.load_observations(Path("unused"))
    assert caught.value.status_code == 502


def test_unknown_source_value_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NBA_READ_SOURCE", "postgres")
    assert _client().get("/nba/games").status_code == 503


def test_read_only_mode_disables_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    _supabase_env(monkeypatch)
    _use(monkeypatch, FakePostgrest(_observations()))
    called: list[int] = []
    monkeypatch.setattr(game_router, "refresh_slate", lambda: called.append(1))
    client = _client()
    assert client.post("/nba/refresh").status_code == 403
    assert client.post("/nba/refresh", headers={"x-nba-refresh-token": "anything"}).status_code == 403
    # The sports ingest token is not a fallback for NBA refresh on the live URL.
    monkeypatch.setenv("SPORTS_INGEST_TOKEN", "ingest")
    assert client.post("/nba/refresh", headers={"x-nba-refresh-token": "ingest"}).status_code == 403
    assert called == []
    if (ROOT / "data" / "nba" / "nba_com_games_schedule.json").is_file():
        assert client.get("/nba/games").json()["refresh_enabled"] is False


def test_explicit_token_enables_refresh_in_read_only_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    _supabase_env(monkeypatch)
    monkeypatch.setenv("NBA_REFRESH_TOKEN", "secret")
    monkeypatch.setattr(
        game_router,
        "refresh_slate",
        lambda: refresh_module.RefreshSummary(ok=True, odds_credits_used=1),
    )
    client = _client()
    assert client.post("/nba/refresh", headers={"x-nba-refresh-token": "wrong"}).status_code == 403
    assert client.post("/nba/refresh").status_code == 403
    assert client.post("/nba/refresh", headers={"x-nba-refresh-token": "secret"}).status_code == 200
    assert observation_source.refresh_enabled() is True


def test_local_mode_keeps_refresh_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NBA_READ_SOURCE", raising=False)
    monkeypatch.delenv("NBA_REFRESH_TOKEN", raising=False)
    assert observation_source.refresh_enabled() is True
    assert refresh_module.refresh_authorized("127.0.0.1", None) == (True, 403)
