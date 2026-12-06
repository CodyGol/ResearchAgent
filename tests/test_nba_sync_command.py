"""Drain-only command and concurrent journal appends. No Supabase and no providers."""

from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from services.nba.collection_backfill import RpcFailure
from services.nba.journal_sync import drain_journals, load_cursor
from services.nba.reliability import exclusive_lock

ROOT = Path(__file__).resolve().parents[1]


def test_dry_run_reports_pending_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations = tmp_path / "observations.jsonl"
    runs = tmp_path / "runs.jsonl"
    observations.write_bytes(_observation("obs-1") + _observation("obs-2") + b'{"observation_id": "partial"')
    runs.write_bytes(_run_line("run-1"))
    before_observations = observations.read_bytes()
    before_runs = runs.read_bytes()
    calls: list[str] = []

    def sender(function: str, body: bytes) -> str:
        calls.append(function)
        return "persisted"

    code = _command().run(
        dry_run=True,
        lock_path=tmp_path / "collector.lock",
        observation_path=observations,
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
    )
    assert code == 0
    assert calls == []
    assert observations.read_bytes() == before_observations
    assert runs.read_bytes() == before_runs
    assert not (tmp_path / "supabase.cursor").exists()
    output = capsys.readouterr().out
    assert "persisted 0 duplicate 0 conflict 0" in output
    assert "pending 3 writes 0" in output


def test_command_does_not_call_providers_or_collection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (ROOT / "scripts" / "sync_nba_journal.py").read_text(encoding="utf-8")
    lowered = source.lower()
    assert "collect_nba_prospective" not in source
    assert "the-odds-api" not in lowered
    assert "theoddsapi" not in lowered
    assert "kalshi" not in lowered
    assert "appendlog" not in lowered
    assert "nba_collection_tick" not in source

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("provider or collection call")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(httpx, "Client", forbidden)
    monkeypatch.setattr(httpx, "get", forbidden)
    monkeypatch.setattr(httpx, "post", forbidden)
    monkeypatch.setattr("services.nba.prospective.current_odds_url", forbidden)
    observations = tmp_path / "observations.jsonl"
    observations.write_bytes(_observation("obs-1"))
    code = _command().run(
        dry_run=True,
        lock_path=tmp_path / "collector.lock",
        observation_path=observations,
        run_path=tmp_path / "runs.jsonl",
        cursor_path=tmp_path / "supabase.cursor",
        sender=lambda function, body: forbidden(),
    )
    assert code == 0


def test_apply_counts_persisted_duplicate_and_conflict(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations = tmp_path / "observations.jsonl"
    observations.write_bytes(_observation("obs-1") + _observation("obs-2") + _observation("obs-3"))
    sent: list[str] = []

    def sender(function: str, body: bytes) -> str:
        identity = json.loads(body)["payload"]["observation_id"]
        sent.append(identity)
        if identity == "obs-2":
            return "duplicate"
        if identity == "obs-3":
            return "conflict"
        return "persisted"

    code = _command().run(
        lock_path=tmp_path / "collector.lock",
        observation_path=observations,
        run_path=tmp_path / "runs.jsonl",
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
    )
    assert code == 1
    assert sent == ["obs-1", "obs-2", "obs-3"]
    output = capsys.readouterr().out
    assert "persisted 1 duplicate 1 conflict 1" in output
    assert "record_id=obs-3" in output
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.observations.offset == len(_observation("obs-1") + _observation("obs-2"))
    assert cursor.runs.offset == 0


def test_rpc_failure_exits_nonzero_without_advancing(tmp_path: Path) -> None:
    runs = tmp_path / "runs.jsonl"
    runs.write_bytes(_run_line("run-1"))
    attempts = 0

    def sender(function: str, body: bytes) -> str:
        nonlocal attempts
        attempts += 1
        raise RpcFailure("authorization: secret-token", 401)

    code = _command().run(
        lock_path=tmp_path / "collector.lock",
        observation_path=tmp_path / "observations.jsonl",
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
    )
    assert code == 1
    assert attempts == 1
    assert not (tmp_path / "supabase.cursor").exists()


def test_unsafe_cursor_exits_nonzero(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    observations.write_bytes(_observation("obs-1"))
    cursor = tmp_path / "supabase.cursor"
    cursor.write_text(
        json.dumps(
            {
                "observations": {"offset": 4, "sha256": "a" * 64},
                "runs": {"offset": 0, "sha256": hashlib.sha256(b"").hexdigest()},
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    before = cursor.read_bytes()
    code = _command().run(
        dry_run=True,
        lock_path=tmp_path / "collector.lock",
        observation_path=observations,
        run_path=tmp_path / "runs.jsonl",
        cursor_path=cursor,
        sender=lambda function, body: "persisted",
    )
    assert code == 1
    assert cursor.read_bytes() == before


def test_sync_releases_the_collector_lock(tmp_path: Path) -> None:
    lock = tmp_path / "collector.lock"
    runs = tmp_path / "runs.jsonl"
    runs.write_bytes(_run_line("run-1"))
    code = _command().run(
        lock_path=lock,
        observation_path=tmp_path / "observations.jsonl",
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=lambda function, body: (_ for _ in ()).throw(RpcFailure("down", 503)),
    )
    assert code == 1
    completed = _python(
        """
import sys
from pathlib import Path
sys.path.insert(0, %r)
from services.nba.reliability import exclusive_lock
held = exclusive_lock(Path(%r))
print("held" if held is not None else "blocked")
if held is not None:
    held.close()
raise SystemExit(0 if held is not None else 2)
"""
        % (str(ROOT), str(lock))
    )
    assert completed.returncode == 0
    assert "held" in completed.stdout


def test_second_sync_is_blocked_without_writing(tmp_path: Path) -> None:
    lock = tmp_path / "collector.lock"
    held = exclusive_lock(lock)
    assert held is not None
    observations = tmp_path / "observations.jsonl"
    observations.write_bytes(_observation("obs-1"))
    completed = _python(
        """
import importlib.util
import sys
from pathlib import Path
sys.path.insert(0, %r)
spec = importlib.util.spec_from_file_location("sync_nba_journal", %r)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
raise SystemExit(module.run(
    dry_run=True,
    lock_path=Path(%r),
    observation_path=Path(%r),
    run_path=Path(%r),
    cursor_path=Path(%r),
    sender=lambda function, body: "persisted",
))
"""
        % (
            str(ROOT),
            str(ROOT / "scripts" / "sync_nba_journal.py"),
            str(lock),
            str(observations),
            str(tmp_path / "runs.jsonl"),
            str(tmp_path / "supabase.cursor"),
        )
    )
    held.close()
    assert completed.returncode == 1
    assert "sync blocked; collection lock is held" in completed.stdout
    assert "persisted 0 duplicate 0 conflict 0" in completed.stdout
    assert not (tmp_path / "supabase.cursor").exists()


def test_concurrent_appends_do_not_interleave(tmp_path: Path) -> None:
    path = tmp_path / "runs.jsonl"
    workers = []
    for index in range(4):
        workers.append(
            subprocess.Popen(
                [sys.executable, "-c", _append_script(path, index, 5)],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
    for worker in workers:
        stdout, stderr = worker.communicate(timeout=30)
        assert worker.returncode == 0, stderr
    lines = path.read_bytes().splitlines()
    assert len(lines) == 20
    identities = []
    for line in lines:
        row = json.loads(line)
        assert row["skip_reason"].startswith("payload-")
        assert len(row["skip_reason"]) > 2000
        identities.append(row["run_id"])
    assert len(set(identities)) == 20
    _drain_runs(tmp_path, path)
    data = path.read_bytes()
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.runs.offset == len(data)
    assert cursor.runs.sha256 == hashlib.sha256(data).hexdigest()


def test_append_waits_instead_of_interleaving(tmp_path: Path) -> None:
    path = tmp_path / "runs.jsonl"
    ready = tmp_path / "ready"
    done = tmp_path / "done"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    worker = subprocess.Popen(
        [sys.executable, "-c", _one_append_script(path, ready, done)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.exists():
            if worker.poll() is not None:
                stdout, stderr = worker.communicate()
                raise AssertionError(stderr or stdout)
            if time.monotonic() > deadline:
                raise AssertionError("append did not start")
            time.sleep(0.02)
        time.sleep(0.2)
        assert worker.poll() is None
        assert not done.exists()
    finally:
        os.close(descriptor)
    stdout, stderr = worker.communicate(timeout=5)
    assert worker.returncode == 0, stderr
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["run_id"] == "blocked-run"
    assert done.exists()


def test_line_appended_during_drain_is_not_skipped(tmp_path: Path) -> None:
    runs = tmp_path / "runs.jsonl"
    original = _run_line("run-1")
    runs.write_bytes(original)
    tick = _load("nba_collection_tick", "nba_collection_tick.py")

    def sender(function: str, body: bytes) -> str:
        tick._duplicate(runs)
        return "persisted"

    drain_journals(
        observation_path=tmp_path / "observations.jsonl",
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
    )
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.runs.offset == len(original)
    assert cursor.runs.sha256 == hashlib.sha256(original).hexdigest()
    lines = [json.loads(line) for line in runs.read_bytes().splitlines()]
    assert [line["run_id"] for line in lines][0] == "run-1"
    assert lines[1]["mode"] == "duplicate_invocation"
    sent: list[str] = []

    def second(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["run_id"])
        return "duplicate"

    drain_journals(
        observation_path=tmp_path / "observations.jsonl",
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=second,
    )
    assert sent == [lines[1]["run_id"]]
    data = runs.read_bytes()
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.runs.offset == len(data)
    assert cursor.runs.sha256 == hashlib.sha256(data).hexdigest()


def test_duplicate_invocation_is_durable_while_collection_holds_the_lock(tmp_path: Path) -> None:
    lock = exclusive_lock(tmp_path / "collector.lock")
    assert lock is not None
    runs = tmp_path / "runs.jsonl"
    runs.write_bytes(_run_line("run-1"))
    try:
        completed = _python(
            """
import importlib.util
import sys
from pathlib import Path
sys.path.insert(0, %r)
spec = importlib.util.spec_from_file_location("tick", %r)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module._duplicate(Path(%r))
raise SystemExit(0)
"""
            % (str(ROOT), str(ROOT / "scripts" / "nba_collection_tick.py"), str(runs))
        )
        assert completed.returncode == 0, completed.stderr
        lines = [json.loads(line) for line in runs.read_bytes().splitlines()]
        assert len(lines) == 2
        assert lines[1]["mode"] == "duplicate_invocation"
        assert lines[1]["requests_made"] == 0
    finally:
        lock.close()
    _drain_runs(tmp_path, runs)
    data = runs.read_bytes()
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.runs.offset == len(data)
    assert cursor.runs.sha256 == hashlib.sha256(data).hexdigest()


def _drain_runs(directory: Path, runs: Path) -> None:
    def sender(function: str, body: bytes) -> str:
        json.loads(body)
        return "persisted"

    drain_journals(
        observation_path=directory / "observations.jsonl",
        run_path=runs,
        cursor_path=directory / "supabase.cursor",
        sender=sender,
    )


def _command():
    return _load("sync_nba_journal", "sync_nba_journal.py")


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _observation(identity: str) -> bytes:
    return (json.dumps({"observation_id": identity, "yes_ask": "0.7900", "detail": None}, separators=(",", ":")) + "\n").encode()


def _run_line(identity: str) -> bytes:
    return (json.dumps({"run_id": identity, "requests_made": 0, "skip_reason": None}, separators=(",", ":")) + "\n").encode()


def _append_script(path: Path, index: int, count: int) -> str:
    return """
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, %r)
from services.nba.prospective import AppendLog, CollectionRun
path = Path(%r)
log = AppendLog(path)
moment = datetime(2026, 12, 4, 2, 44, 50, tzinfo=timezone.utc)
for number in range(%d):
    log.append(CollectionRun(
        run_id="run-%d-%%d" %% number,
        observed_at=moment,
        endpoint="https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
        requests_made=0,
        historical_endpoint_called=False,
        mode="before_window",
        skip_reason="payload-%d-" + ("x" * 2500),
    ))
""" % (str(ROOT), str(path), count, index, index)


def _one_append_script(path: Path, ready: Path, done: Path) -> str:
    return """
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, %r)
from services.nba.prospective import AppendLog, CollectionRun
Path(%r).write_text("ready")
AppendLog(Path(%r)).append(CollectionRun(
    run_id="blocked-run",
    observed_at=datetime(2026, 12, 4, 2, 44, 50, tzinfo=timezone.utc),
    endpoint="https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
    requests_made=0,
    historical_endpoint_called=False,
    mode="duplicate_invocation",
    skip_reason="duplicate_invocation",
))
Path(%r).write_text("done")
""" % (str(ROOT), str(ready), str(path), str(done))


def _python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
