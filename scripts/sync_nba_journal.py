"""Drain the local NBA journals. This command does not collect or call a provider."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx

from services.nba.collection_backfill import RpcSender
from services.nba.journal_sync import DrainCounts, SyncError, drain_journals, live_sender
from services.nba.reliability import exclusive_lock

ROOT = Path(__file__).resolve().parents[1]
PROSPECTIVE = ROOT / "data" / "nba" / "prospective"
LOCK_PATH = PROSPECTIVE / "collector.lock"
OBSERVATION_PATH = PROSPECTIVE / "observations.jsonl"
RUN_PATH = PROSPECTIVE / "runs.jsonl"
CURSOR_PATH = PROSPECTIVE / "supabase.cursor"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(arg != "--dry-run" for arg in args):
        print("usage: sync_nba_journal.py [--dry-run]")
        return 2
    return run(dry_run="--dry-run" in args)


def run(
    *,
    dry_run: bool = False,
    lock_path: Path = LOCK_PATH,
    observation_path: Path = OBSERVATION_PATH,
    run_path: Path = RUN_PATH,
    cursor_path: Path = CURSOR_PATH,
    sender: RpcSender | None = None,
) -> int:
    held = exclusive_lock(lock_path)
    if held is None:
        _report(DrainCounts())
        print("sync blocked; collection lock is held")
        return 1
    client: httpx.Client | None = None
    try:
        active = sender
        if not dry_run and active is None:
            client, active = live_sender()
        counts = drain_journals(
            observation_path=observation_path,
            run_path=run_path,
            cursor_path=cursor_path,
            sender=active,
            dry_run=dry_run,
        )
        _report(counts)
        if dry_run:
            print(f"pending {counts.pending} writes 0")
        return 0
    except SyncError as exc:
        _report(exc.counts)
        print(f"sync stopped: {exc}")
        return 1
    finally:
        if client is not None:
            client.close()
        held.close()


def _report(counts: DrainCounts) -> None:
    print(f"persisted {counts.persisted} duplicate {counts.duplicate} conflict {counts.conflict}")


if __name__ == "__main__":
    raise SystemExit(main())
