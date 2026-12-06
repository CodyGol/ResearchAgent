"""Append-only quote snapshots.

A repeated observation with the same contract, book, and timestamp is a duplicate.
A different price at that same identity is a conflict and is not written.
Historical rows are never updated.
"""

from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime, timezone
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from domain.sports import OddsQuote, SportsEvent, ensure_utc
from services.sports.odds import line_magnitude_key
from services.sports.reports import IngestionRun, Rejection

class AppendResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persisted_ids: list[str]
    duplicate_ids: list[str]
    conflict_ids: list[str]


class QuoteStore(Protocol):
    def upsert_events(self, events: list[SportsEvent]) -> None: ...

    def append_quotes(
        self,
        quotes: list[OddsQuote],
        *,
        ingested_at: datetime | None = None,
    ) -> AppendResult: ...

    def record_run(self, run: IngestionRun) -> None: ...

    def load(self) -> StoredSnapshot: ...


class StoredSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[SportsEvent]
    quotes: list[OddsQuote]
    runs: list[IngestionRun]


def observation_key(quote: OddsQuote) -> str:
    """Identity of one price observation. The line magnitude separates −3.5 from −4.5."""

    captured = ensure_utc(quote.captured_at).isoformat().replace("+00:00", "Z")
    line = line_magnitude_key(quote.line) or ""
    raw = "|".join(
        (
            quote.provider,
            quote.bookmaker,
            quote.event_id,
            quote.market_type.value,
            quote.side.value,
            line,
            captured,
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def classify_observation(existing: OddsQuote | None, incoming: OddsQuote) -> str:
    if existing is None:
        return "insert"
    if existing.source_price == incoming.source_price and existing.decimal_odds == incoming.decimal_odds:
        return "duplicate"
    return "conflict"


class MemoryQuoteStore:
    """Process-local store used when Supabase is unset, and in tests."""

    def __init__(self) -> None:
        self._events: dict[str, SportsEvent] = {}
        self._quotes: dict[str, OddsQuote] = {}
        self._runs: list[IngestionRun] = []
        self._lock = threading.Lock()

    def upsert_events(self, events: list[SportsEvent]) -> None:
        with self._lock:
            for event in events:
                self._events[event.id] = event

    def append_quotes(
        self,
        quotes: list[OddsQuote],
        *,
        ingested_at: datetime | None = None,
    ) -> AppendResult:
        del ingested_at
        persisted: list[str] = []
        duplicates: list[str] = []
        conflicts: list[str] = []
        with self._lock:
            for quote in quotes:
                key = observation_key(quote)
                kind = classify_observation(self._quotes.get(key), quote)
                if kind == "insert":
                    self._quotes[key] = quote
                    persisted.append(quote.id)
                elif kind == "duplicate":
                    duplicates.append(quote.id)
                else:
                    conflicts.append(quote.id)
        return AppendResult(
            persisted_ids=persisted,
            duplicate_ids=duplicates,
            conflict_ids=conflicts,
        )

    def record_run(self, run: IngestionRun) -> None:
        with self._lock:
            self._runs.append(run)

    def load(self) -> StoredSnapshot:
        events = sorted(self._events.values(), key=lambda event: (event.start_time, event.id))
        quotes = sorted(self._quotes.values(), key=lambda quote: (quote.captured_at, quote.id))
        runs = list(reversed(self._runs))
        return StoredSnapshot(events=events, quotes=quotes, runs=runs)


class QuoteGateway(Protocol):
    def upsert_event_row(self, row: dict[str, object]) -> None: ...

    def insert_quote_row(self, row: dict[str, object]) -> None: ...

    def insert_run_row(self, row: dict[str, object]) -> None: ...

    def fetch_rows(self, table: str) -> list[dict[str, object]]: ...


class UniqueObservation(Exception):
    """The database already has this observation key."""


class PersistenceUnavailable(RuntimeError):
    """Durable snapshot storage cannot be used. No quote row was written by the probe."""


SPORTS_SCHEMA_PROBES = (
    (
        "sports_events",
        "id,season_year,season_type,week,site,neutral_site,start_time,status,canonical_key,game_date",
    ),
    (
        "sports_quote_observations",
        "id,observation_key,event_id,market_type,side,line,bookmaker,provider,"
        "source_price,decimal_odds,captured_at,ingested_at",
    ),
    (
        "sports_ingestion_runs",
        "id,provider,status,started_at,finished_at,fetched_count,accepted_count,"
        "rejected_count,persisted_count,duplicate_count,error,rejections",
    ),
)


class SupabaseQuoteStore:
    """Supabase adapter. Construct with a gateway in tests so no network is required."""

    def __init__(self, gateway: QuoteGateway | None = None) -> None:
        self._gateway = gateway

    def upsert_events(self, events: list[SportsEvent]) -> None:
        gateway = self._require()
        for event in events:
            gateway.upsert_event_row(event_row(event))

    def append_quotes(
        self,
        quotes: list[OddsQuote],
        *,
        ingested_at: datetime | None = None,
    ) -> AppendResult:
        gateway = self._require()
        written_at = ensure_utc(ingested_at or datetime.now(timezone.utc))
        existing = {observation_key(quote): quote for quote in self._load_quotes(gateway)}
        persisted: list[str] = []
        duplicates: list[str] = []
        conflicts: list[str] = []
        for quote in quotes:
            key = observation_key(quote)
            kind = classify_observation(existing.get(key), quote)
            if kind == "duplicate":
                duplicates.append(quote.id)
                continue
            if kind == "conflict":
                conflicts.append(quote.id)
                continue
            row = quote_row(quote, ingested_at=written_at)
            try:
                gateway.insert_quote_row(row)
            except UniqueObservation:
                current = self._quote_by_key(gateway, key)
                raced = classify_observation(current, quote)
                if raced == "duplicate":
                    duplicates.append(quote.id)
                else:
                    conflicts.append(quote.id)
                continue
            existing[key] = quote
            persisted.append(quote.id)
        return AppendResult(
            persisted_ids=persisted,
            duplicate_ids=duplicates,
            conflict_ids=conflicts,
        )

    def record_run(self, run: IngestionRun) -> None:
        self._require().insert_run_row(run_row(run))

    def load(self) -> StoredSnapshot:
        gateway = self._require()
        events = [event_from_row(row) for row in gateway.fetch_rows("sports_events")]
        quotes = self._load_quotes(gateway)
        runs = [run_from_row(row) for row in gateway.fetch_rows("sports_ingestion_runs")]
        events.sort(key=lambda event: (event.start_time, event.id))
        quotes.sort(key=lambda quote: (quote.captured_at, quote.id))
        runs.sort(key=lambda run: run.finished_at, reverse=True)
        return StoredSnapshot(events=events, quotes=quotes, runs=runs)

    def _require(self) -> QuoteGateway:
        if self._gateway is None:
            self._gateway = PostgrestQuoteGateway()
        return self._gateway

    def _load_quotes(self, gateway: QuoteGateway) -> list[OddsQuote]:
        return [quote_from_row(row) for row in gateway.fetch_rows("sports_quote_observations")]

    def _quote_by_key(self, gateway: QuoteGateway, key: str) -> OddsQuote | None:
        for quote in self._load_quotes(gateway):
            if observation_key(quote) == key:
                return quote
        return None


class PostgrestQuoteGateway:
    """Service-role client. Created only when a method runs, and only if configured."""

    def __init__(self) -> None:
        from db.client import get_client

        self._client = get_client()

    def upsert_event_row(self, row: dict[str, object]) -> None:
        self._client.table("sports_events").upsert(row, on_conflict="id").execute()

    def insert_quote_row(self, row: dict[str, object]) -> None:
        try:
            self._client.table("sports_quote_observations").insert(row).execute()
        except Exception as exc:
            if _is_unique_violation(exc):
                raise UniqueObservation(str(exc)) from exc
            raise

    def insert_run_row(self, row: dict[str, object]) -> None:
        self._client.table("sports_ingestion_runs").insert(row).execute()

    def fetch_rows(self, table: str) -> list[dict[str, object]]:
        response = self._client.table(table).select("*").execute()
        data = getattr(response, "data", None)
        if not isinstance(data, list):
            raise RuntimeError(f"{table} query did not return a row list")
        return data

    def probe_schema(self) -> None:
        """Read one row shape from each sports table. This does not insert or update."""

        for table, columns in SPORTS_SCHEMA_PROBES:
            try:
                response = self._client.table(table).select(columns).limit(1).execute()
            except Exception as exc:
                raise PersistenceUnavailable(
                    f"{table} is missing or incompatible with migrations 002, 003, and 004. "
                    "Apply db/migrations/002_sports_quotes.sql, then "
                    "db/migrations/003_sports_week_scope.sql, then "
                    "db/migrations/004_nba_game_identity.sql, in the Supabase SQL editor. "
                    "No rows were written. "
                    f"Detail: {safe_db_error(exc)}"
                ) from exc
            data = getattr(response, "data", None)
            if not isinstance(data, list):
                raise PersistenceUnavailable(
                    f"{table} probe did not return a row list. No rows were written."
                )


def event_row(event: SportsEvent) -> dict[str, object]:
    return {
        "id": event.id,
        "sport": event.sport.value,
        "league": event.league,
        "home_id": event.home.id,
        "home_name": event.home.name,
        "away_id": event.away.id,
        "away_name": event.away.name,
        "home_provider_ids": event.home.provider_ids,
        "away_provider_ids": event.away.provider_ids,
        "start_time": ensure_utc(event.start_time).isoformat(),
        "status": event.status.value,
        "provider_ids": event.provider_ids,
        "season_year": event.season_year,
        "season_type": None if event.season_type is None else event.season_type.value,
        "week": event.week,
        "site": event.site,
        "neutral_site": event.neutral_site,
        "canonical_key": event.canonical_key,
        "game_date": None if event.game_date is None else event.game_date.isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def quote_row(quote: OddsQuote, *, ingested_at: datetime) -> dict[str, object]:
    return {
        "id": quote.id,
        "observation_key": observation_key(quote),
        "event_id": quote.event_id,
        "market_type": quote.market_type.value,
        "side": quote.side.value,
        "line": None if quote.line is None else format(quote.line, "f"),
        "bookmaker": quote.bookmaker,
        "provider": quote.provider,
        "provider_event_id": quote.provider_event_id,
        "source_format": quote.source_format.value,
        "source_price": quote.source_price,
        "decimal_odds": format(quote.decimal_odds, "f"),
        "captured_at": ensure_utc(quote.captured_at).isoformat(),
        "ingested_at": ensure_utc(ingested_at).isoformat(),
    }


def run_row(run: IngestionRun) -> dict[str, object]:
    return {
        "id": run.run_id,
        "provider": run.provider,
        "status": run.status,
        "started_at": ensure_utc(run.started_at).isoformat(),
        "finished_at": ensure_utc(run.finished_at).isoformat(),
        "fetched_count": run.fetched_count,
        "accepted_count": run.accepted_count,
        "rejected_count": run.rejected_count,
        "persisted_count": run.persisted_count,
        "duplicate_count": run.duplicate_count,
        "error": run.error,
        "rejections": [item.model_dump() for item in run.rejections],
    }


def event_from_row(row: dict[str, object]) -> SportsEvent:
    return SportsEvent.model_validate(
        {
            "id": row["id"],
            "sport": row["sport"],
            "league": row["league"],
            "home": {
                "id": row["home_id"],
                "name": row["home_name"],
                "provider_ids": row.get("home_provider_ids") or {},
            },
            "away": {
                "id": row["away_id"],
                "name": row["away_name"],
                "provider_ids": row.get("away_provider_ids") or {},
            },
            "start_time": row["start_time"],
            "status": row["status"],
            "provider_ids": row.get("provider_ids") or {},
            "season_year": row.get("season_year"),
            "season_type": row.get("season_type"),
            "week": row.get("week"),
            "site": row.get("site"),
            "neutral_site": bool(row.get("neutral_site") or False),
            "canonical_key": row.get("canonical_key"),
            "game_date": row.get("game_date"),
        }
    )


def quote_from_row(row: dict[str, object]) -> OddsQuote:
    return OddsQuote.model_validate(
        {
            "id": row["id"],
            "event_id": row["event_id"],
            "market_type": row["market_type"],
            "side": row["side"],
            "line": row.get("line"),
            "bookmaker": row["bookmaker"],
            "provider": row["provider"],
            "provider_event_id": row.get("provider_event_id"),
            "source_format": row["source_format"],
            "source_price": row["source_price"],
            "decimal_odds": row["decimal_odds"],
            "captured_at": row["captured_at"],
        }
    )


def run_from_row(row: dict[str, object]) -> IngestionRun:
    raw_rejections = row.get("rejections") or []
    rejections = [Rejection.model_validate(item) for item in raw_rejections]
    return IngestionRun.model_validate(
        {
            "run_id": row["id"],
            "provider": row["provider"],
            "status": row["status"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "fetched_count": row["fetched_count"],
            "accepted_count": row["accepted_count"],
            "rejected_count": row["rejected_count"],
            "persisted_count": row["persisted_count"],
            "duplicate_count": row["duplicate_count"],
            "error": row.get("error"),
            "rejections": rejections,
        }
    )


def safe_db_error(exc: Exception) -> str:
    """Exception text with URLs and credential-like values removed."""

    text = re.sub(r"https?://\S+", "[host]", str(exc))
    text = re.sub(r"(?i)(api[_-]?key|bearer|token|secret)\s*[:=]\s*\S+", r"\1=[redacted]", text)
    return f"{type(exc).__name__}: {text[:300]}"


def _is_unique_violation(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code == "23505":
        return True
    message = str(exc).lower()
    return "23505" in message or "duplicate key" in message
