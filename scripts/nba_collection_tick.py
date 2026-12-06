"""One scheduled collection tick. A second overlapping process does not call a provider."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import httpx

from services.nba.collection_backfill import RpcSender, SupabaseRpc
from services.nba.journal_sync import SyncError, drain_journals
from services.nba.prospective import AppendLog, CollectionRun, current_odds_url
from services.nba.reliability import LOCK_HELD_ENV, exclusive_lock

ROOT = Path(__file__).resolve().parents[1]
PROSPECTIVE = ROOT / "data" / "nba" / "prospective"
LOCK_PATH = PROSPECTIVE / "collector.lock"
OBSERVATION_PATH = PROSPECTIVE / "observations.jsonl"
RUN_PATH = PROSPECTIVE / "runs.jsonl"
CURSOR_PATH = PROSPECTIVE / "supabase.cursor"


def main() -> int:
    return run()


def run(
    *,
    lock_path: Path = LOCK_PATH,
    observation_path: Path = OBSERVATION_PATH,
    run_path: Path = RUN_PATH,
    cursor_path: Path = CURSOR_PATH,
    sender: RpcSender | None = None,
    collect: Callable[[], int] | None = None,
) -> int:
    if "historical" in current_odds_url():
        print("mode refused odds_requests 0")
        return 1
    held = exclusive_lock(lock_path)
    if held is None:
        _duplicate(run_path)
        print("mode duplicate_invocation odds_requests 0")
        return 0
    client: httpx.Client | None = None
    active = sender
    sync_failed = False
    try:
        if active is None:
            try:
                client, active = _live_sender()
            except SyncError as exc:
                print(f"sync stopped: {exc}")
                sync_failed = True
                active = None
        if active is not None and not _drain(observation_path, run_path, cursor_path, active):
            sync_failed = True
        code = collect() if collect is not None else _collect()
        if active is not None and not _drain(observation_path, run_path, cursor_path, active):
            sync_failed = True
        if sync_failed:
            return 1
        return code
    finally:
        if client is not None:
            client.close()
        held.close()


def _drain(observation_path: Path, run_path: Path, cursor_path: Path, sender: RpcSender) -> bool:
    try:
        drain_journals(
            observation_path=observation_path,
            run_path=run_path,
            cursor_path=cursor_path,
            sender=sender,
        )
    except SyncError as exc:
        print(f"sync stopped: {exc}")
        return False
    return True


def _live_sender() -> tuple[httpx.Client, SupabaseRpc]:
    from config import settings

    if not settings.supabase_url or not settings.supabase_key:
        raise SyncError("supabase is not configured")
    client = httpx.Client(timeout=30.0)
    return client, SupabaseRpc(client, settings.supabase_url, settings.supabase_key)


def _collect() -> int:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "collect_nba_prospective.py")],
        cwd=ROOT,
        # This tick holds the collector lock, so the collector it starts must not try to take it.
        env={**os.environ, LOCK_HELD_ENV: "1"},
        check=False,
    )
    return completed.returncode


def _duplicate(run_path: Path = RUN_PATH) -> None:
    """Record the overlap without the collector lock.

    AppendLog holds the journal lock only while this one line is written and
    fsynced. The tick that owns the collector lock is not waited on.
    """
    now = datetime.now(timezone.utc).replace(microsecond=0)
    identity = hashlib.sha256(f"{now.isoformat()}|duplicate_invocation".encode()).hexdigest()[:32]
    AppendLog(run_path).append(
        CollectionRun(
            run_id=identity,
            observed_at=now,
            endpoint=current_odds_url(),
            requests_made=0,
            historical_endpoint_called=False,
            mode="duplicate_invocation",
            skip_reason="duplicate_invocation",
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
