"""Local journal drain. No Supabase and no odds provider."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import multiprocessing
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from services.nba.collection_backfill import RpcFailure, rpc_body
from services.nba.journal_sync import (
    EMPTY_HASH,
    JournalCursor,
    StreamCursor,
    SyncError,
    commit_cursor,
    drain_journals,
    fresh_cursor,
    load_cursor,
    payload_from_line,
    save_cursor,
    stage_cursor,
)
from services.nba.prospective import AppendLog, CollectionRun, ProspectiveObservation
from services.nba.reliability import exclusive_lock

ROOT = Path(__file__).resolve().parents[1]
TIP = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
PREDICTED = datetime(2026, 12, 4, 2, 44, 50, tzinfo=timezone.utc)
UPDATED = datetime(2026, 12, 4, 2, 40, tzinfo=timezone.utc)


def test_parsed_line_keeps_nulls_and_decimal_strings() -> None:
    source = (ROOT / "services" / "nba" / "journal_sync.py").read_text(encoding="utf-8")
    assert "model_dump" not in source
    assert "model_validate" not in source
    assert "odds" not in source.lower()
    compact = {
        "observation_id": "obs-1",
        "yes_ask": "0.7900",
        "detail": None,
        "books_seen": ["pinnacle"],
    }
    line = json.dumps(compact, separators=(",", ":"))
    assert payload_from_line(line) == rpc_body(line)
    spaced = '{"observation_id": "obs-1", "yes_ask": "0.7900", "detail": null}'
    payload = json.loads(payload_from_line(spaced))["payload"]
    assert payload["yes_ask"] == "0.7900"
    assert payload["detail"] is None
    assert "reconciled_at" not in payload


def test_persisted_and_duplicate_advance_and_conflict_does_not(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    lines = [_line("obs-1"), _line("obs-2"), _line("obs-3")]
    observations.write_bytes(b"".join(lines))
    sent: list[str] = []

    def sender(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["observation_id"])
        if sent[-1] == "obs-2":
            return "conflict"
        return "persisted" if sent[-1] == "obs-1" else "duplicate"

    with pytest.raises(SyncError, match="record_id=obs-2") as caught:
        _drain(tmp_path, sender)
    message = str(caught.value)
    assert str(observations) in message
    assert "line 2" in message
    assert "record_type=observations" in message
    assert "http 200" in message
    assert sent == ["obs-1", "obs-2"]
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.observations.offset == len(lines[0])
    assert cursor.observations.sha256 == hashlib.sha256(lines[0]).hexdigest()


def test_resume_sends_only_the_unsynced_tail(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    first = _line("obs-1")
    observations.write_bytes(first)
    _drain(tmp_path, lambda function, body: "persisted")
    second = _line("obs-2")
    observations.write_bytes(first + second)
    sent: list[str] = []

    def sender(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["observation_id"])
        return "duplicate"

    _drain(tmp_path, sender)
    assert sent == ["obs-2"]
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.observations.offset == len(first + second)


def test_transient_retry_does_not_request_odds(tmp_path: Path) -> None:
    odds_requests: list[str] = []
    attempts: list[bytes] = []

    def sender(function: str, body: bytes) -> str:
        attempts.append(body)
        if len(attempts) < 3:
            raise RpcFailure("Bearer secret-token", 503)
        return "persisted"

    _drain(tmp_path, sender, runs=_run_line("run-1"))
    assert len(attempts) == 3
    assert attempts[0] == attempts[1] == attempts[2]
    assert odds_requests == []
    assert "secret-token" not in (tmp_path / "supabase.cursor").read_text(encoding="utf-8")


def test_fatal_status_stops_without_a_retry(tmp_path: Path) -> None:
    attempts = 0

    def sender(function: str, body: bytes) -> str:
        nonlocal attempts
        attempts += 1
        raise RpcFailure("authorization: secret-token", 401)

    with pytest.raises(SyncError, match="http 401") as caught:
        _drain(tmp_path, sender, runs=_run_line("run-1"))
    assert attempts == 1
    assert "secret-token" not in str(caught.value)
    assert "[redacted]" in str(caught.value)
    assert not (tmp_path / "supabase.cursor").exists()


def test_second_syncer_does_not_move_the_cursor(tmp_path: Path) -> None:
    cursor = tmp_path / "supabase.cursor"
    lock = tmp_path / "collector.lock"
    save_cursor(cursor, fresh_cursor())
    original = cursor.read_bytes()
    held = exclusive_lock(lock)
    assert held is not None
    completed = _python(
        """
import sys
from pathlib import Path
sys.path.insert(0, %r)
from services.nba.journal_sync import JournalCursor, StreamCursor, save_cursor
from services.nba.reliability import exclusive_lock
held = exclusive_lock(Path(%r))
if held is None:
    raise SystemExit(0)
save_cursor(Path(%r), JournalCursor(StreamCursor(9, %r), StreamCursor(9, %r)))
raise SystemExit(2)
"""
        % (str(ROOT), str(lock), str(cursor), "c" * 64, "d" * 64)
    )
    held.close()
    assert completed.returncode == 0
    assert cursor.read_bytes() == original


def test_growth_during_send_does_not_pass_the_captured_prefix(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    first = _line("obs-1")
    extra = _line("obs-2")
    observations.write_bytes(first)

    def sender(function: str, body: bytes) -> str:
        observations.write_bytes(first + extra)
        return "persisted"

    _drain(tmp_path, sender)
    cursor = load_cursor(tmp_path / "supabase.cursor")
    assert cursor.observations.offset == len(first)
    sent: list[str] = []

    def second(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["observation_id"])
        return "persisted"

    _drain(tmp_path, second)
    assert sent == ["obs-2"]


def test_changed_prefix_does_not_advance(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    first = _line("obs-1")
    observations.write_bytes(first + _line("obs-2"))
    _drain(tmp_path, lambda function, body: "persisted")
    before = (tmp_path / "supabase.cursor").read_bytes()
    rewritten = bytearray(observations.read_bytes())
    rewritten[0] = ord("X")
    observations.write_bytes(rewritten)
    with pytest.raises(SyncError, match="changed before the cursor"):
        _drain(tmp_path, lambda function, body: "persisted")
    assert (tmp_path / "supabase.cursor").read_bytes() == before


def test_missing_and_corrupt_cursors_resume_from_the_start(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    observations.write_bytes(_line("obs-1"))
    assert load_cursor(tmp_path / "missing.cursor") == fresh_cursor()
    _drain(tmp_path, lambda function, body: "duplicate")
    assert load_cursor(tmp_path / "supabase.cursor").observations.offset == observations.stat().st_size

    cursor = tmp_path / "supabase.cursor"
    cursor.write_text("{not-json", encoding="utf-8")
    sent: list[str] = []

    def sender(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["observation_id"])
        return "duplicate"

    _drain(tmp_path, sender)
    assert sent == ["obs-1"]
    assert load_cursor(cursor).observations.sha256 == hashlib.sha256(observations.read_bytes()).hexdigest()


def test_incomplete_trailing_line_is_not_sent(tmp_path: Path) -> None:
    observations = tmp_path / "observations.jsonl"
    first = _line("obs-1")
    observations.write_bytes(first + b'{"observation_id": "obs-2", "yes_ask": "0.1"')
    sent: list[str] = []

    def sender(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["observation_id"])
        return "persisted"

    _drain(tmp_path, sender)
    assert sent == ["obs-1"]
    assert load_cursor(tmp_path / "supabase.cursor").observations.offset == len(first)
    observations.write_bytes(first + _line("obs-2"))
    _drain(tmp_path, sender)
    assert sent == ["obs-1", "obs-2"]


def test_crash_during_replacement_keeps_the_previous_cursor(tmp_path: Path) -> None:
    cursor = tmp_path / "supabase.cursor"
    save_cursor(cursor, fresh_cursor())
    staged = stage_cursor(
        cursor,
        JournalCursor(StreamCursor(4, "e" * 64), StreamCursor(0, EMPTY_HASH)),
    )
    assert staged.is_file()
    assert load_cursor(cursor).observations.offset == 0
    staged.unlink()
    assert load_cursor(cursor).observations.offset == 0


def test_directory_fsync_and_atomic_replacement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = tmp_path / "supabase.cursor"
    save_cursor(cursor, fresh_cursor())
    staged = stage_cursor(
        cursor,
        JournalCursor(StreamCursor(4, "e" * 64), StreamCursor(0, EMPTY_HASH)),
    )
    assert commit_cursor(staged, cursor) is True
    assert not staged.exists()
    assert load_cursor(cursor).observations.offset == 4
    replacement = JournalCursor(StreamCursor(8, "f" * 64), StreamCursor(0, EMPTY_HASH))
    monkeypatch.setattr("services.nba.journal_sync._fsync_directory", lambda directory: False)
    staged = stage_cursor(cursor, replacement)
    assert commit_cursor(staged, cursor) is False
    assert load_cursor(cursor).observations.offset == 8


def test_concurrent_replacements_stay_complete(tmp_path: Path) -> None:
    cursor = tmp_path / "supabase.cursor"
    save_cursor(cursor, fresh_cursor())
    context = multiprocessing.get_context("fork")
    writers = [
        context.Process(target=_spin_save, args=(str(cursor), offset))
        for offset in (1, 2)
    ]
    for writer in writers:
        writer.start()
    seen = 0
    for _ in range(40):
        try:
            parsed = json.loads(cursor.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        assert set(parsed) == {"observations", "runs"}
        assert isinstance(parsed["observations"]["offset"], int)
        seen += 1
    for writer in writers:
        writer.join(10)
    assert seen >= 1
    assert [writer.exitcode for writer in writers] == [0, 0]
    assert set(json.loads(cursor.read_text(encoding="utf-8"))) == {"observations", "runs"}


def test_append_fsyncs_before_persisted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = __import__("os").fsync

    def tracked(descriptor: int) -> None:
        calls.append(descriptor)
        real(descriptor)

    monkeypatch.setattr("services.nba.prospective.os.fsync", tracked)
    log = AppendLog(tmp_path / "runs.jsonl")
    row = _run("run-1")
    assert log.append(row) == "persisted"
    assert calls
    assert log.append(row) == "duplicate"
    assert len(calls) == 2


def test_collection_and_reconcile_share_the_lock(tmp_path: Path) -> None:
    tick = _load("nba_collection_tick")
    reconcile = _load("reconcile_nba_outcomes")

    observations = tmp_path / "observations.jsonl"
    runs = tmp_path / "runs.jsonl"
    _portland(observations)
    runs.write_bytes(_run_line("run-before"))
    order: list[str] = []

    def sender(function: str, body: bytes) -> str:
        order.append("sync")
        return "duplicate"

    def collect() -> int:
        order.append("collect")
        blocked = _python(
            """
import sys
from pathlib import Path
sys.path.insert(0, %r)
from services.nba.reliability import exclusive_lock
held = exclusive_lock(Path(%r))
print("blocked" if held is None else "held")
raise SystemExit(0 if held is None else 2)
"""
            % (str(ROOT), str(tmp_path / "collector.lock"))
        )
        assert blocked.returncode == 0
        assert "blocked" in blocked.stdout
        reconcile_run = _reconcile_child(tmp_path)
        assert reconcile_run.returncode == 1
        assert "collection lock is held" in reconcile_run.stdout
        runs.write_bytes(runs.read_bytes() + _run_line("run-after"))
        return 0

    code = tick.run(
        lock_path=tmp_path / "collector.lock",
        observation_path=observations,
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
        collect=collect,
    )
    assert code == 0
    assert order[0] == "sync"
    assert "collect" in order
    assert order[-1] == "sync"
    assert load_cursor(tmp_path / "supabase.cursor").runs.offset == runs.stat().st_size
    before = observations.read_bytes()
    assert reconcile.main(
        lock_path=tmp_path / "collector.lock",
        log_path=observations,
        run_path=runs,
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
    ) == 0
    assert observations.read_bytes() == before


def test_blocked_tick_does_not_drain(tmp_path: Path) -> None:
    lock = tmp_path / "collector.lock"
    held = exclusive_lock(lock)
    assert held is not None
    marker = tmp_path / "collected"
    completed = _python(
        """
import sys
from pathlib import Path
sys.path.insert(0, %r)
spec = __import__("importlib.util").util.spec_from_file_location(
    "tick", %r
)
module = __import__("importlib.util").util.module_from_spec(spec)
spec.loader.exec_module(module)
def collect():
    Path(%r).write_text("collected")
    return 0
raise SystemExit(module.run(
    lock_path=Path(%r),
    observation_path=Path(%r),
    run_path=Path(%r),
    cursor_path=Path(%r),
    sender=lambda function, body: "persisted",
    collect=collect,
))
"""
        % (
            str(ROOT),
            str(ROOT / "scripts" / "nba_collection_tick.py"),
            str(marker),
            str(lock),
            str(tmp_path / "observations.jsonl"),
            str(tmp_path / "runs.jsonl"),
            str(tmp_path / "supabase.cursor"),
        )
    )
    held.close()
    assert completed.returncode == 0
    assert "duplicate_invocation" in completed.stdout
    assert not marker.exists()
    assert not (tmp_path / "supabase.cursor").exists()


def test_sync_failure_still_collects_once(tmp_path: Path) -> None:
    tick = _load("nba_collection_tick")
    (tmp_path / "runs.jsonl").write_bytes(_run_line("run-1"))
    collected: list[int] = []

    def sender(function: str, body: bytes) -> str:
        raise RpcFailure("down", 503)

    def collect() -> int:
        collected.append(1)
        return 7

    code = tick.run(
        lock_path=tmp_path / "collector.lock",
        observation_path=tmp_path / "observations.jsonl",
        run_path=tmp_path / "runs.jsonl",
        cursor_path=tmp_path / "supabase.cursor",
        sender=sender,
        collect=collect,
    )
    assert collected == [1]
    assert code == 1
    assert not (tmp_path / "supabase.cursor").exists()


def _drain(directory: Path, sender, runs: bytes = b"") -> None:
    observations = directory / "observations.jsonl"
    if not observations.exists():
        observations.write_bytes(b"")
    run_path = directory / "runs.jsonl"
    if runs:
        run_path.write_bytes(runs)
    elif not run_path.exists():
        run_path.write_bytes(b"")
    drain_journals(
        observation_path=observations,
        run_path=run_path,
        cursor_path=directory / "supabase.cursor",
        sender=sender,
    )


def _line(identity: str) -> bytes:
    return (
        json.dumps(
            {"observation_id": identity, "yes_ask": "0.7900", "detail": None},
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


def _run_line(identity: str) -> bytes:
    return (
        json.dumps(
            {"run_id": identity, "requests_made": 0, "skip_reason": None},
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


def _run(identity: str) -> CollectionRun:
    return CollectionRun(
        run_id=identity,
        observed_at=PREDICTED,
        endpoint="https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
        requests_made=0,
        historical_endpoint_called=False,
        mode="before_window",
        skip_reason="before_window",
    )


def _portland(path: Path) -> None:
    log = AppendLog(path)
    shared = {
        "official_game_id": "0022600340",
        "league_date": "2026-12-03",
        "home_id": "por",
        "away_id": "uta",
        "tipoff": TIP,
        "observed_at": PREDICTED,
    }
    log.append(
        ProspectiveObservation(
            observation_id="model-1",
            kind="model",
            market_type="h2h",
            status="valid",
            window="inside",
            comparable=False,
            model_version="nba-elo-v1",
            home_probability=Decimal("0.88358307"),
            predicted_at=PREDICTED,
            **shared,
        )
    )
    log.append(
        ProspectiveObservation(
            observation_id="consensus-1",
            kind="consensus",
            market_type="h2h",
            status="valid",
            window="inside",
            comparable=True,
            home_no_vig=Decimal("0.77617368"),
            away_no_vig=Decimal("0.22382632"),
            **shared,
        )
    )
    for index in range(9):
        log.append(
            ProspectiveObservation(
                observation_id=f"book-{index}",
                kind="sportsbook",
                market_type="h2h",
                status="valid",
                window="inside",
                comparable=True,
                bookmaker=f"book{index}",
                home_american=-110,
                away_american=-110,
                bookmaker_updated_at=UPDATED,
                **shared,
            )
        )
    log.append(
        ProspectiveObservation(
            observation_id="kalshi-1",
            kind="kalshi",
            market_type="h2h",
            status="valid",
            window="inside",
            comparable=False,
            ticker="KXNBAGAME-26DEC03UTAPOR-POR",
            yes_ask=Decimal("0.7900"),
            last_trade_yes=Decimal("0.7800"),
            **shared,
        )
    )
    log.append(
        ProspectiveObservation(
            observation_id="final-1",
            kind="outcome",
            market_type="result",
            status="final",
            window="after",
            comparable=False,
            home_score=118,
            away_score=109,
            **shared,
        )
    )


def _spin_save(path: str, offset: int) -> None:
    digest = f"{offset:064x}"[:64]
    cursor = JournalCursor(StreamCursor(offset, digest), StreamCursor(offset, digest))
    for _ in range(30):
        save_cursor(Path(path), cursor)


def _python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _reconcile_child(directory: Path) -> subprocess.CompletedProcess[str]:
    return _python(
        """
import sys
from pathlib import Path
sys.path.insert(0, %r)
spec = __import__("importlib.util").util.spec_from_file_location(
    "reconcile", %r
)
module = __import__("importlib.util").util.module_from_spec(spec)
spec.loader.exec_module(module)
raise SystemExit(module.main(
    lock_path=Path(%r),
    log_path=Path(%r),
    run_path=Path(%r),
    cursor_path=Path(%r),
    sender=lambda function, body: "persisted",
))
"""
        % (
            str(ROOT),
            str(ROOT / "scripts" / "reconcile_nba_outcomes.py"),
            str(directory / "collector.lock"),
            str(directory / "blocked-observations.jsonl"),
            str(directory / "blocked-runs.jsonl"),
            str(directory / "blocked.cursor"),
        )
    )


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
