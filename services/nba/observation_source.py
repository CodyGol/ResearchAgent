"""Where NBA observations are read from: the local journal or Supabase (read-only).

``NBA_READ_SOURCE=journal`` (default) reads the append-only JSONL. ``supabase`` reads
``nba_collection_observations`` through PostgREST. The ``payload`` column is the original
JSONL object, so both sources validate into the same ``ProspectiveObservation`` and pass
through the same canonical ordering. A read that cannot be completed raises
``ObservationSourceError``. It never returns an empty list in place of missing data.
"""

from __future__ import annotations

import hmac
import os
import re
from pathlib import Path

import httpx
from pydantic import ValidationError

from services.nba.prospective import AppendLog, ProspectiveObservation

SOURCE_ENV = "NBA_READ_SOURCE"
REFRESH_TOKEN_ENV = "NBA_REFRESH_TOKEN"
TABLE = "nba_collection_observations"
PAGE_SIZE = 1000
MAX_PAGES = 500
TIMEOUT_SECONDS = 15.0
_OFFICIAL_ID = re.compile(r"^\d{10}$")
_KIND_RANK = {"model": 0, "sportsbook": 1, "consensus": 2, "kalshi": 3, "outcome": 4}


class ObservationSourceError(RuntimeError):
    """The configured source could not be read. ``status_code`` is the HTTP status to return."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def read_source() -> str:
    return (os.environ.get(SOURCE_ENV) or "journal").strip().lower()


def read_only_mode() -> bool:
    """True for every source except the local journal, so an unknown value stays restrictive."""

    return read_source() != "journal"


def refresh_token() -> str:
    """The token that explicitly enables refresh. The ingest token is not a fallback here."""

    return (os.environ.get(REFRESH_TOKEN_ENV) or "").strip()


def refresh_enabled() -> bool:
    return not read_only_mode() or bool(refresh_token())


def token_matches(provided: str | None, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest((provided or "").strip().encode(), expected.encode())


def canonical_order(rows: list[ProspectiveObservation]) -> list[ProspectiveObservation]:
    """One deterministic order for every source. Storage order is not preserved by Supabase."""

    return sorted(
        rows,
        key=lambda row: (
            row.observed_at,
            _KIND_RANK.get(row.kind, len(_KIND_RANK)),
            row.bookmaker or row.ticker or "",
            row.observation_id,
        ),
    )


def load_observations(journal_path: Path, *, official_id: str | None = None) -> list[ProspectiveObservation]:
    """Observations from the configured source in canonical order.

    With ``official_id`` the Supabase path reads that game's rows plus every final outcome row,
    because a game's pregame form uses earlier finals from other games.
    """

    source = read_source()
    if source == "journal":
        rows = AppendLog(journal_path).observations() if journal_path.is_file() else []
        return canonical_order(rows)
    if source != "supabase":
        raise ObservationSourceError(503, f"{SOURCE_ENV} must be journal or supabase")
    return canonical_order(_read_supabase(official_id))


def _client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_SECONDS)


def _credentials() -> tuple[str, str]:
    from config import settings

    url = (os.environ.get("SUPABASE_URL") or settings.supabase_url or "").strip()
    key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or settings.supabase_key or "").strip()
    if not url or not key:
        raise ObservationSourceError(503, "supabase credentials are not configured for NBA reads")
    return url.rstrip("/"), key


def _read_supabase(official_id: str | None) -> list[ProspectiveObservation]:
    if official_id is not None and _OFFICIAL_ID.fullmatch(official_id) is None:
        raise ObservationSourceError(400, "official game id must be 10 digits")
    url, key = _credentials()
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json", "Prefer": "count=exact"}
    queries: list[dict[str, str]] = [{}]
    if official_id is not None:
        queries = [{"official_game_id": f"eq.{official_id}"}, {"kind": "eq.outcome", "status": "eq.final"}]
    found: dict[str, ProspectiveObservation] = {}
    with _client() as client:
        for filters in queries:
            for payload in _pages(client, f"{url}/rest/v1/{TABLE}", headers, filters):
                row = _observation(payload)
                found[row.observation_id] = row
    return list(found.values())


def _pages(client: httpx.Client, endpoint: str, headers: dict[str, str], filters: dict[str, str]) -> list[object]:
    items: list[object] = []
    offset = 0
    total: int | None = None
    for _ in range(MAX_PAGES):
        params = {
            **filters,
            "select": "payload",
            "order": "observed_at.asc,observation_id.asc",
            "limit": str(PAGE_SIZE),
            "offset": str(offset),
        }
        try:
            response = client.get(endpoint, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise ObservationSourceError(502, f"supabase read failed: {type(exc).__name__}") from exc
        if response.status_code not in {200, 206}:
            raise ObservationSourceError(502, f"supabase read failed: http {response.status_code}")
        try:
            page = response.json()
        except ValueError as exc:
            raise ObservationSourceError(502, "supabase read returned a non-JSON body") from exc
        if not isinstance(page, list):
            raise ObservationSourceError(502, "supabase read returned an unexpected body")
        items.extend(page)
        offset += len(page)
        total = _total(response.headers.get("content-range"), total)
        if not page or (total is not None and offset >= total):
            break
    else:
        raise ObservationSourceError(502, "supabase read exceeded the page bound")
    if total is not None and offset < total:
        raise ObservationSourceError(502, "supabase read ended before the reported row count")
    return items


def _total(header: str | None, previous: int | None) -> int | None:
    if not header or "/" not in header:
        return previous
    tail = header.rsplit("/", 1)[1].strip()
    return int(tail) if tail.isdigit() else previous


def _observation(item: object) -> ProspectiveObservation:
    payload = item.get("payload") if isinstance(item, dict) else None
    if not isinstance(payload, dict):
        raise ObservationSourceError(502, "supabase row is missing its payload")
    try:
        return ProspectiveObservation.model_validate(payload)
    except ValidationError as exc:
        raise ObservationSourceError(502, "a stored observation did not validate") from exc
