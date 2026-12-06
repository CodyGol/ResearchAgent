"""Drain the local NBA journals through the collection RPCs.

The JSONL line is parsed and handed to the existing payload wrapper. It is not
rebuilt with Pydantic. The cursor moves only after persisted or duplicate.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

from services.nba.collection_backfill import (
    OBSERVATION_RPC,
    RUN_RPC,
    RpcFailure,
    RpcSender,
    SupabaseRpc,
    rpc_body,
    sanitize_message,
)
from services.nba.prospective import _fsync_directory, read_journal

OBSERVATION_ID = "observation_id"
RUN_ID = "run_id"
TRANSIENT_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
EMPTY_HASH = hashlib.sha256(b"").hexdigest()
ATTEMPTS = 3


@dataclass
class DrainCounts:
    persisted: int = 0
    duplicate: int = 0
    conflict: int = 0
    pending: int = 0


class SyncError(RuntimeError):
    """A journal line was not confirmed and the cursor stays in front of it."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.counts = DrainCounts()


def live_sender() -> tuple[httpx.Client, SupabaseRpc]:
    """Caller closes the client."""

    from config import settings

    if not settings.supabase_url or not settings.supabase_key:
        raise SyncError("supabase is not configured")
    client = httpx.Client(timeout=30.0)
    return client, SupabaseRpc(client, settings.supabase_url, settings.supabase_key)


@dataclass(frozen=True)
class StreamCursor:
    offset: int
    sha256: str


@dataclass(frozen=True)
class JournalCursor:
    observations: StreamCursor
    runs: StreamCursor

    def to_json(self) -> dict[str, dict[str, object]]:
        return {
            "observations": {"offset": self.observations.offset, "sha256": self.observations.sha256},
            "runs": {"offset": self.runs.offset, "sha256": self.runs.sha256},
        }


def fresh_cursor() -> JournalCursor:
    empty = StreamCursor(0, EMPTY_HASH)
    return JournalCursor(empty, empty)


def load_cursor(path: Path) -> JournalCursor:
    """Missing or unreadable cursors resume at the start of each journal."""

    if not path.is_file():
        return fresh_cursor()
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return JournalCursor(
            observations=_stream(parsed["observations"]),
            runs=_stream(parsed["runs"]),
        )
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return fresh_cursor()


def stage_cursor(path: Path, cursor: JournalCursor) -> Path:
    """Write and fsync a temporary cursor without replacing the live file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(cursor.to_json(), separators=(",", ":")).encode("utf-8")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        remaining = payload
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("cursor write ended before the file was complete")
            remaining = remaining[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return temporary


def commit_cursor(temporary: Path, path: Path) -> bool:
    """Atomically replace the cursor, then fsync its directory when the OS allows it."""

    os.replace(temporary, path)
    return _fsync_directory(path.parent)


def save_cursor(path: Path, cursor: JournalCursor) -> bool:
    temporary = stage_cursor(path, cursor)
    return commit_cursor(temporary, path)


def payload_from_line(raw_line: str) -> bytes:
    """Parse one journal line and wrap that JSON value. This is not a model dump."""

    parsed = json.loads(raw_line)
    if not isinstance(parsed, dict):
        raise SyncError("journal line is not a JSON object")
    encoded = json.dumps(parsed, separators=(",", ":"), ensure_ascii=False)
    return rpc_body(encoded)


def drain_journals(
    *,
    observation_path: Path,
    run_path: Path,
    cursor_path: Path,
    sender: RpcSender | None = None,
    dry_run: bool = False,
) -> DrainCounts:
    if not dry_run and sender is None:
        raise SyncError("supabase sender is not configured")
    counts = DrainCounts()
    try:
        cursor = load_cursor(cursor_path)
        cursor = JournalCursor(
            observations=_drain_stream(
                observation_path,
                cursor.observations,
                kind="observations",
                function=OBSERVATION_RPC,
                id_key=OBSERVATION_ID,
                sender=sender,
                cursor_path=cursor_path,
                base=cursor,
                counts=counts,
                dry_run=dry_run,
            ),
            runs=cursor.runs,
        )
        _drain_stream(
            run_path,
            cursor.runs,
            kind="runs",
            function=RUN_RPC,
            id_key=RUN_ID,
            sender=sender,
            cursor_path=cursor_path,
            base=cursor,
            counts=counts,
            dry_run=dry_run,
        )
    except SyncError as exc:
        exc.counts = counts
        raise
    return counts


def _drain_stream(
    journal: Path,
    stream: StreamCursor,
    *,
    kind: str,
    function: str,
    id_key: str,
    sender: RpcSender | None,
    cursor_path: Path,
    base: JournalCursor,
    counts: DrainCounts,
    dry_run: bool,
) -> StreamCursor:
    data = read_journal(journal)
    if stream.offset > len(data):
        raise SyncError(f"{journal} shrank below the cursor; the import may be incomplete")
    if hashlib.sha256(data[: stream.offset]).hexdigest() != stream.sha256:
        raise SyncError(f"{journal} changed before the cursor; the import may be incomplete")
    position = stream.offset
    snapshot = len(data)
    while position < snapshot:
        newline = data.find(b"\n", position, snapshot)
        if newline < 0:
            break
        raw = data[position:newline]
        line_number = data[:position].count(b"\n") + 1
        try:
            text = raw.decode("utf-8")
            parsed = json.loads(text)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise SyncError(
                f"{journal} line {line_number} record_type={kind} record_id=unavailable "
                "is not a complete JSON object"
            ) from exc
        if not isinstance(parsed, dict):
            raise SyncError(
                f"{journal} line {line_number} record_type={kind} record_id=unavailable "
                "is not a JSON object"
            )
        record_id = parsed.get(id_key)
        if not isinstance(record_id, str) or record_id == "":
            raise SyncError(
                f"{journal} line {line_number} record_type={kind} record_id=unavailable is missing {id_key}"
            )
        if dry_run:
            counts.pending += 1
            position = newline + 1
            continue
        if sender is None:
            raise SyncError("supabase sender is not configured")
        body = payload_from_line(text)
        status = _send(function, body, sender, journal, line_number, kind, record_id)
        if status == "conflict":
            counts.conflict += 1
            raise SyncError(
                f"{journal} line {line_number} record_type={kind} record_id={record_id} "
                "http 200: conflict; later lines were not sent"
            )
        if status == "persisted":
            counts.persisted += 1
        elif status == "duplicate":
            counts.duplicate += 1
        else:
            raise SyncError(
                f"{journal} line {line_number} record_type={kind} record_id={record_id} "
                f"http 200: {sanitize_message(status)}; later lines were not sent"
            )
        position = newline + 1
        acknowledged = hashlib.sha256(data[:position]).hexdigest()
        current = read_journal(journal)
        if len(current) < position or hashlib.sha256(current[:position]).hexdigest() != acknowledged:
            raise SyncError(f"{journal} changed before the cursor; the import may be incomplete")
        stream = StreamCursor(position, acknowledged)
        updated = _replace_stream(base, kind, stream)
        save_cursor(cursor_path, updated)
        base = updated
    return stream


def _send(
    function: str,
    body: bytes,
    sender: RpcSender,
    journal: Path,
    line_number: int,
    kind: str,
    record_id: str,
) -> str:
    last_error: SyncError | None = None
    for attempt in range(ATTEMPTS):
        try:
            return sender(function, body)
        except RpcFailure as exc:
            last_error = SyncError(
                f"{journal} line {line_number} record_type={kind} record_id={record_id} "
                f"http {exc.http_status if exc.http_status is not None else 'unavailable'}: "
                f"{sanitize_message(str(exc))}"
            )
            if not _transient(exc.http_status) or attempt == ATTEMPTS - 1:
                raise last_error from exc
    if last_error is not None:
        raise last_error
    raise SyncError(f"{journal} line {line_number} record_type={kind} record_id={record_id} was not sent")


def _transient(status: int | None) -> bool:
    return status is None or status in TRANSIENT_STATUSES


def _replace_stream(cursor: JournalCursor, kind: str, stream: StreamCursor) -> JournalCursor:
    if kind == "observations":
        return JournalCursor(stream, cursor.runs)
    return JournalCursor(cursor.observations, stream)


def _stream(value: object) -> StreamCursor:
    if not isinstance(value, dict):
        raise ValueError("cursor stream is missing")
    offset = value.get("offset")
    digest = value.get("sha256")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("cursor offset is invalid")
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("cursor hash is invalid")
    return StreamCursor(offset, digest)
