"""CORS origins and the research gate on the public API. The research pipeline is stubbed in every test."""

from __future__ import annotations

import pytest
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

import api
from services.api_security import (
    DEFAULT_ALLOWED_ORIGINS,
    OriginConfigError,
    allowed_origins,
    parse_allowed_origins,
)

VERCEL = "https://research-agent-swart.vercel.app"
LOCAL = "http://localhost:3000"


# --- allowed origins ---------------------------------------------------------------------------------


def test_defaults_are_the_vercel_app_and_localhost() -> None:
    assert DEFAULT_ALLOWED_ORIGINS == (VERCEL, LOCAL)
    assert parse_allowed_origins(None) == [VERCEL, LOCAL]
    assert parse_allowed_origins("") == [VERCEL, LOCAL]
    assert parse_allowed_origins("  , ,") == [VERCEL, LOCAL]


def test_allowed_origins_reads_the_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    assert allowed_origins() == [VERCEL, LOCAL]
    assert allowed_origins({"ALLOWED_ORIGINS": "https://a.example, https://b.example/"}) == [
        "https://a.example",
        "https://b.example",
    ]


def test_duplicates_collapse_and_order_is_kept() -> None:
    assert parse_allowed_origins("https://b.example,https://a.example,https://b.example") == [
        "https://b.example",
        "https://a.example",
    ]


@pytest.mark.parametrize("raw", ["*", "https://ok.example,*", "https://*.example", "ftp://x.example", "localhost:3000"])
def test_wildcards_and_non_http_origins_fail_loudly(raw: str) -> None:
    with pytest.raises(OriginConfigError):
        parse_allowed_origins(raw)


def test_the_app_registers_cors_with_the_configured_origins_and_no_wildcard() -> None:
    cors = [item for item in api.app.user_middleware if item.cls is CORSMiddleware]
    assert len(cors) == 1
    origins = cors[0].kwargs["allow_origins"]
    assert origins == allowed_origins()
    assert "*" not in origins


def test_preflight_from_an_allowed_origin_succeeds_and_from_another_origin_does_not() -> None:
    client = TestClient(api.app)
    allowed = allowed_origins()[0]
    ok = client.options(
        "/nba/screener",
        headers={"Origin": allowed, "Access-Control-Request-Method": "GET"},
    )
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == allowed

    denied = client.options(
        "/nba/screener",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers

    simple = client.get("/health", headers={"Origin": "https://evil.example"})
    assert simple.status_code == 200
    assert "access-control-allow-origin" not in simple.headers


# --- POST /research gate -----------------------------------------------------------------------------


@pytest.fixture
def pipeline_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the paid pipeline with a stub that records its queries."""

    calls: list[str] = []

    async def stub(query: str):
        calls.append(query)
        yield '{"type": "stub"}\n'

    monkeypatch.setattr(api, "event_generator", stub)
    return calls


def test_research_is_disabled_when_no_key_is_configured(monkeypatch: pytest.MonkeyPatch, pipeline_calls: list[str]) -> None:
    monkeypatch.delenv("RESEARCH_API_KEY", raising=False)
    client = TestClient(api.app)

    assert client.post("/research", json={"query": "q"}).status_code == 403
    # A header cannot unlock a disabled endpoint, including an empty or guessed one.
    assert client.post("/research", json={"query": "q"}, headers={"X-Research-Key": ""}).status_code == 403
    assert client.post("/research", json={"query": "q"}, headers={"X-Research-Key": "anything"}).status_code == 403
    assert pipeline_calls == []


def test_research_is_disabled_when_the_key_is_blank(monkeypatch: pytest.MonkeyPatch, pipeline_calls: list[str]) -> None:
    monkeypatch.setenv("RESEARCH_API_KEY", "")
    response = TestClient(api.app).post("/research", json={"query": "q"}, headers={"X-Research-Key": ""})

    assert response.status_code == 403
    assert pipeline_calls == []


def test_research_rejects_a_missing_or_wrong_key(monkeypatch: pytest.MonkeyPatch, pipeline_calls: list[str]) -> None:
    monkeypatch.setenv("RESEARCH_API_KEY", "s3cret-value")
    client = TestClient(api.app)

    assert client.post("/research", json={"query": "q"}).status_code == 403
    assert client.post("/research", json={"query": "q"}, headers={"X-Research-Key": "wrong"}).status_code == 403
    assert client.post("/research", json={"query": "q"}, headers={"X-Research-Key": "s3cret-value "}).status_code == 403
    assert pipeline_calls == []


def test_research_runs_with_the_correct_key(monkeypatch: pytest.MonkeyPatch, pipeline_calls: list[str]) -> None:
    monkeypatch.setenv("RESEARCH_API_KEY", "s3cret-value")
    response = TestClient(api.app).post("/research", json={"query": "hello"}, headers={"X-Research-Key": "s3cret-value"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert pipeline_calls == ["hello"]


def test_the_gate_answers_before_the_body_is_validated(monkeypatch: pytest.MonkeyPatch, pipeline_calls: list[str]) -> None:
    monkeypatch.delenv("RESEARCH_API_KEY", raising=False)
    response = TestClient(api.app).post("/research", json={"not_a_query": 1})

    assert response.status_code == 403  # not 422: callers learn nothing about the schema without the key
    assert pipeline_calls == []


def test_read_only_nba_routes_stay_open_without_a_research_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RESEARCH_API_KEY", raising=False)
    client = TestClient(api.app)

    assert client.get("/health").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert "/nba/screener" in paths
    assert "/api/radar" in paths
    assert "/nba/games" not in paths
