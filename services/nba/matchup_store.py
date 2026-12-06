"""Where matchup snapshots live and how they are read.

Writes happen in ``refresh_nba_slate.py`` only. The API reads the latest snapshot of each kind and never
calls a provider. A snapshot that is missing, unreachable, or unreadable reads as ``None``, so a GET never fails
because of it. Observations keep their stricter fail-closed read in ``observation_source``.

Local store: append-only JSONL beside the observation journal. Cloud store: ``nba_matchup_snapshots`` in Supabase
(migration 008), read and written through PostgREST with the service key.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from services.nba.matchup_compute import MatchupInputs
from services.nba.matchup_models import InjuryPayload, TeamStatsPayload
from services.nba.observation_source import read_source

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
MATCHUP_PATH = ROOT / "data" / "nba" / "prospective" / "matchup_snapshots.jsonl"
TABLE = "nba_matchup_snapshots"
TEAM_STATS = "team_stats"
INJURIES = "injuries"
TIMEOUT_SECONDS = 10.0
CACHE_SECONDS = 60.0

SnapshotKind = Literal["team_stats", "injuries"]
SnapshotSender = Callable[["StoredSnapshot"], str]


class SnapshotError(RuntimeError):
    """A snapshot write was not accepted."""


class StoredSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    kind: SnapshotKind
    captured_at: str
    payload: dict[str, object]


def make_snapshot(kind: SnapshotKind, captured_at: datetime, payload: BaseModel) -> StoredSnapshot:
    """The id is a hash of kind, time, and content, so storing the same snapshot twice is a duplicate."""

    stamp = captured_at.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    body = payload.model_dump(mode="json")
    digest = hashlib.sha256(f"{kind}|{stamp}|{json.dumps(body, sort_keys=True)}".encode()).hexdigest()[:32]
    return StoredSnapshot(snapshot_id=digest, kind=kind, captured_at=stamp, payload=body)


# --- local store ---------------------------------------------------------------------------------


def _local_rows(path: Path) -> list[StoredSnapshot]:
    if not path.is_file():
        return []
    rows: list[StoredSnapshot] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(StoredSnapshot.model_validate_json(line))
        except ValidationError:
            logger.warning("matchup snapshot line %s in %s did not validate and was skipped", number, path.name)
    return rows


def append_local(snapshot: StoredSnapshot, path: Path | None = None) -> Literal["persisted", "duplicate"]:
    path = path or MATCHUP_PATH
    if any(row.snapshot_id == snapshot.snapshot_id for row in _local_rows(path)):
        return "duplicate"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(snapshot.model_dump_json() + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return "persisted"


def latest_local(kind: SnapshotKind, path: Path | None = None) -> StoredSnapshot | None:
    rows = [row for row in _local_rows(path or MATCHUP_PATH) if row.kind == kind]
    return max(rows, key=lambda row: (row.captured_at, row.snapshot_id)) if rows else None


# --- Supabase ------------------------------------------------------------------------------------


def _client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_SECONDS)


def _credentials() -> tuple[str, str]:
    from config import settings

    url = (os.environ.get("SUPABASE_URL") or settings.supabase_url or "").strip()
    key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or settings.supabase_key or "").strip()
    if not url or not key:
        raise SnapshotError("supabase credentials are not configured")
    return url.rstrip("/"), key


def _headers(key: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"}


def latest_remote(kind: SnapshotKind) -> StoredSnapshot | None:
    """Newest snapshot of this kind, or ``None`` when the table is absent, empty, or unreachable."""

    try:
        url, key = _credentials()
        params = {"kind": f"eq.{kind}", "order": "captured_at.desc,snapshot_id.desc", "limit": "1"}
        with _client() as client:
            response = client.get(f"{url}/rest/v1/{TABLE}", params=params, headers=_headers(key))
        if response.status_code != 200:
            logger.warning("matchup snapshot read for %s returned http %s", kind, response.status_code)
            return None
        rows = response.json()
        if not isinstance(rows, list) or not rows:
            return None
        return StoredSnapshot.model_validate(rows[0])
    except (httpx.HTTPError, SnapshotError, ValueError, ValidationError) as exc:
        logger.warning("matchup snapshot read for %s failed: %s", kind, type(exc).__name__)
        return None


def live_snapshot_sender() -> tuple[httpx.Client, SnapshotSender]:
    """A PostgREST insert that ignores a repeated ``snapshot_id``. The caller closes the client."""

    url, key = _credentials()
    client = _client()

    def send(snapshot: StoredSnapshot) -> str:
        headers = {**_headers(key), "Content-Type": "application/json", "Prefer": "resolution=ignore-duplicates,return=minimal"}
        try:
            response = client.post(f"{url}/rest/v1/{TABLE}", content=snapshot.model_dump_json(), headers=headers)
        except httpx.HTTPError as exc:
            raise SnapshotError(f"snapshot write failed: {type(exc).__name__}") from exc
        if response.status_code not in {200, 201, 204}:
            raise SnapshotError(f"snapshot write failed: http {response.status_code}")
        return "persisted"

    return client, send


# --- reading for the API --------------------------------------------------------------------------

_CACHE: dict[str, tuple[float, StoredSnapshot | None]] = {}


def clear_cache() -> None:
    _CACHE.clear()


def _latest(kind: SnapshotKind, path: Path | None) -> StoredSnapshot | None:
    if read_source() == "journal":
        return latest_local(kind, path)
    now = time.monotonic()
    cached = _CACHE.get(kind)
    if cached is not None and now - cached[0] < CACHE_SECONDS:
        return cached[1]
    found = latest_remote(kind)
    _CACHE[kind] = (now, found)
    return found


def load_matchup_inputs(path: Path | None = None) -> MatchupInputs:
    """Latest team-stat and injury snapshots, each ``None`` when unavailable or invalid."""

    stats_row = _latest(TEAM_STATS, path)
    injury_row = _latest(INJURIES, path)
    stats = _validated(TeamStatsPayload, stats_row)
    injuries = _validated(InjuryPayload, injury_row)
    return MatchupInputs(
        team_stats=stats,
        team_stats_at=stats_row.captured_at if stats is not None and stats_row is not None else None,
        injuries=injuries,
        injuries_at=injury_row.captured_at if injuries is not None and injury_row is not None else None,
    )


def _validated[T: BaseModel](model: type[T], row: StoredSnapshot | None) -> T | None:
    if row is None:
        return None
    try:
        return model.model_validate(row.payload)
    except ValidationError:
        logger.warning("matchup snapshot %s did not validate as %s", row.snapshot_id, model.__name__)
        return None
