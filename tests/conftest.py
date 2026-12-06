"""Hermetic defaults. No test reaches a provider or reads a developer's local snapshot store."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from services.nba import matchup_store, refresh as refresh_module
from services.nba.matchup_fetch import MatchupFetchResult


@pytest.fixture(autouse=True)
def _hermetic_matchup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the snapshot store at an empty temp path, refuse snapshot HTTP, and stub the live fetch."""

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "matchup snapshots are not mocked in this test"})

    monkeypatch.setattr(matchup_store, "MATCHUP_PATH", tmp_path / "matchup_snapshots.jsonl")
    monkeypatch.setattr(matchup_store, "_client", lambda: httpx.Client(transport=httpx.MockTransport(refuse)))
    monkeypatch.setattr(refresh_module, "live_matchup", lambda moment: MatchupFetchResult())
    matchup_store.clear_cache()
