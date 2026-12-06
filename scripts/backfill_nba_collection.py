"""Backfill prospective NBA JSONL lines into the collection log.

Dry-run is the default. ``--apply`` calls the two Supabase insert functions.
The collector does not run this script. Odds and Kalshi are not called.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.nba.collection_backfill import (  # noqa: E402
    OBSERVATION_ID,
    OBSERVATION_RPC,
    RUN_ID,
    RUN_RPC,
    SNAPSHOT,
    BackfillError,
    RpcSender,
    SourceFile,
    SupabaseRpc,
    capture_source,
    ensure_stable,
    send_source,
)

OBSERVATIONS = ROOT / "data" / "nba" / "prospective" / "observations.jsonl"
RUNS = ROOT / "data" / "nba" / "prospective" / "runs.jsonl"


def execute(
    *,
    apply: bool,
    observation_path: Path = OBSERVATIONS,
    run_path: Path = RUNS,
    sender: RpcSender | None = None,
) -> int:
    with tempfile.TemporaryDirectory(prefix="nba-collection-backfill-") as directory:
        copy_dir = Path(directory)
        try:
            observations = capture_source(
                observation_path,
                copy_dir,
                kind="observations",
                function=OBSERVATION_RPC,
                id_key=OBSERVATION_ID,
            )
            runs = capture_source(
                run_path,
                copy_dir,
                kind="runs",
                function=RUN_RPC,
                id_key=RUN_ID,
            )
        except BackfillError as exc:
            print(f"backfill refused: {exc}")
            return 1
        _print_source(observations)
        _print_source(runs)
        try:
            if not apply:
                ensure_stable(observations)
                ensure_stable(runs)
                print("mode dry-run")
                print("writes 0")
                return 0
            if sender is None:
                with _live_sender() as live:
                    _write_both(observations, runs, live)
            else:
                _write_both(observations, runs, sender)
            ensure_stable(observations)
            ensure_stable(runs)
        except BackfillError as exc:
            print(f"backfill stopped: {exc}")
            return 1
    return 0


def _write_both(observations: SourceFile, runs: SourceFile, sender: RpcSender) -> None:
    for source in (observations, runs):
        summary = send_source(source, sender)
        print(
            f"{summary.kind} persisted {summary.persisted} "
            f"duplicate {summary.duplicate} conflict {summary.conflict}"
        )


def _print_source(source: SourceFile) -> None:
    expected = SNAPSHOT[source.kind]
    print(f"{source.kind} lines {source.count} snapshot {expected}")
    print(f"{source.kind} bytes {source.size} sha256 {source.sha256}")
    if source.count != expected:
        print(f"{source.kind} snapshot differs by {source.count - expected}")


def _live_sender() -> SupabaseRpcContext:
    from config import settings

    if not settings.supabase_url or not settings.supabase_key:
        raise BackfillError("supabase is not configured")
    return SupabaseRpcContext(settings.supabase_url, settings.supabase_key)


class SupabaseRpcContext:
    def __init__(self, url: str, key: str) -> None:
        self._url = url
        self._key = key
        self._client: httpx.Client | None = None
        self._rpc: SupabaseRpc | None = None

    def __enter__(self) -> SupabaseRpc:
        self._client = httpx.Client(timeout=30.0)
        self._rpc = SupabaseRpc(self._client, self._url, self._key)
        return self._rpc

    def __exit__(self, *args: object) -> None:
        if self._client is not None:
            self._client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill NBA collection JSONL through Supabase RPCs.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write to Supabase. Without this flag the command only reads the local files.",
    )
    args = parser.parse_args(argv)
    return execute(apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
