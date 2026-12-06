"""The collection backfill sends original JSONL lines and does not write by default."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from services.nba.collection_backfill import (
    OBSERVATION_RPC,
    RUN_RPC,
    BackfillError,
    RpcFailure,
    load_source,
    rpc_body,
    sanitize_message,
    send_source,
    status_from_response,
)

ROOT = Path(__file__).resolve().parents[1]
OBSERVATIONS = ROOT / "tests" / "fixtures" / "nba" / "observations_snapshot.jsonl"
RUNS = ROOT / "tests" / "fixtures" / "nba" / "runs_snapshot.jsonl"

OBSERVATION = (
    '{"observation_id":"obs-1","official_game_id":"0022600340",'
    '"yes_ask":"0.7900","home_probability":null,"tipoff":"2026-12-04T03:00:00Z"}'
)
RUN = (
    '{"run_id":"run-1","observed_at":"2026-12-04T02:44:50Z",'
    '"requests_made":0,"credits_remaining":null}'
)


def test_rpc_body_embeds_the_original_line() -> None:
    body = rpc_body(OBSERVATION)
    assert body == b'{"payload":' + OBSERVATION.encode() + b"}"
    payload = json.loads(body)["payload"]
    assert payload["yes_ask"] == "0.7900"
    assert payload["home_probability"] is None
    assert payload["tipoff"] == "2026-12-04T03:00:00Z"
    assert "detail" not in payload
    assert "reconciled_at" not in payload


def test_real_jsonl_lines_round_trip_without_added_keys() -> None:
    observations = load_source(
        OBSERVATIONS,
        kind="observations",
        function=OBSERVATION_RPC,
        id_key="observation_id",
    )
    runs = load_source(RUNS, kind="runs", function=RUN_RPC, id_key="run_id")
    assert observations.count == 67
    assert runs.count == 75
    for source in (observations, runs):
        for line in source.lines:
            assert json.loads(rpc_body(line))["payload"] == json.loads(line)


def test_malformed_line_is_refused_before_a_write(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    path.write_text(OBSERVATION + "\nnot-json\n", encoding="utf-8")
    with pytest.raises(BackfillError, match="line 2"):
        load_source(path, kind="observations", function=OBSERVATION_RPC, id_key="observation_id")


def test_same_id_with_a_different_payload_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    other = OBSERVATION.replace('"0.7900"', '"0.8000"')
    path.write_text(OBSERVATION + "\n" + other + "\n", encoding="utf-8")
    with pytest.raises(BackfillError, match="different payload"):
        load_source(path, kind="observations", function=OBSERVATION_RPC, id_key="observation_id")


def test_apply_counts_persisted_and_duplicate_and_stops_on_conflict(tmp_path: Path) -> None:
    path = tmp_path / "observations.jsonl"
    second = OBSERVATION.replace("obs-1", "obs-2")
    third = OBSERVATION.replace("obs-1", "obs-3")
    fourth = OBSERVATION.replace("obs-1", "obs-4")
    path.write_text("\n".join((OBSERVATION, second, third, fourth)) + "\n", encoding="utf-8")
    source = load_source(path, kind="observations", function=OBSERVATION_RPC, id_key="observation_id")
    calls: list[bytes] = []

    def send(function: str, body: bytes) -> str:
        assert function == OBSERVATION_RPC
        calls.append(body)
        return ("persisted", "duplicate", "conflict")[len(calls) - 1]

    with pytest.raises(BackfillError, match="record_id=obs-3") as caught:
        send_source(source, send)
    message = str(caught.value)
    assert str(path.resolve()) in message
    assert "line 3" in message
    assert "record_type=observations" in message
    assert "http 200" in message
    assert "conflict" in message
    assert calls == [rpc_body(OBSERVATION), rpc_body(second), rpc_body(third)]


def test_http_failure_is_not_a_status(tmp_path: Path) -> None:
    path = tmp_path / "runs.jsonl"
    path.write_text(RUN + "\n", encoding="utf-8")
    source = load_source(path, kind="runs", function=RUN_RPC, id_key="run_id")

    def send(function: str, body: bytes) -> str:
        raise RpcFailure("Bearer supersecretvalue", http_status=401)

    with pytest.raises(BackfillError, match="http 401") as caught:
        send_source(source, send)
    message = str(caught.value)
    assert str(path.resolve()) in message
    assert "line 1" in message
    assert "record_type=runs" in message
    assert "record_id=run-1" in message
    assert "supersecretvalue" not in message
    assert "Authorization" not in message


def test_response_parser_accepts_only_the_three_statuses() -> None:
    assert status_from_response(200, '"persisted"') == "persisted"
    assert status_from_response(200, '"duplicate"') == "duplicate"
    assert status_from_response(200, '"conflict"') == "conflict"
    with pytest.raises(RpcFailure, match="permission denied") as denied:
        status_from_response(401, '{"message":"permission denied"}')
    assert denied.value.http_status == 401
    with pytest.raises(RpcFailure, match="unexpected") as unexpected:
        status_from_response(200, '"skipped"')
    assert unexpected.value.http_status == 200


def _command():
    path = ROOT / "scripts" / "backfill_nba_collection.py"
    spec = importlib.util.spec_from_file_location("backfill_nba_collection", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_error_text_redacts_credentials() -> None:
    with pytest.raises(RpcFailure) as caught:
        status_from_response(401, '{"message":"Bearer supersecretvalue"}')
    assert caught.value.http_status == 401
    assert "supersecretvalue" not in str(caught.value)
    assert "[redacted]" in str(caught.value)
    assert "supersecretvalue" not in sanitize_message("apikey=supersecretvalue")


def test_real_before_window_runs_are_included() -> None:
    runs = load_source(RUNS, kind="runs", function=RUN_RPC, id_key="run_id")
    parsed = [json.loads(line) for line in runs.lines]
    assert len(parsed) == len(RUNS.read_text(encoding="utf-8").splitlines())
    assert any(row.get("mode") == "before_window" for row in parsed)
    assert runs.count == 75


def test_growth_during_apply_is_incomplete(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations, runs = _pair(tmp_path)
    extra = RUN.replace("run-1", "run-new")
    sent: list[bytes] = []

    def send(function: str, body: bytes) -> str:
        sent.append(body)
        if function == RUN_RPC:
            runs.write_text(runs.read_text(encoding="utf-8") + extra + "\n", encoding="utf-8")
        return "persisted"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 1
    captured = capsys.readouterr()
    assert "the import may be incomplete" in captured.out
    assert "changed during import" in captured.out
    assert str(runs.resolve()) in captured.out
    assert b"run-new" not in b"".join(sent)
    assert "writes 0" not in captured.out


def test_shrink_and_replacement_are_incomplete(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations, runs = _pair(tmp_path)
    original = observations.read_bytes()

    def shrink(function: str, body: bytes) -> str:
        if function == OBSERVATION_RPC:
            observations.write_bytes(b"{}\n")
        return "persisted"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=shrink,
    ) == 1
    assert "the import may be incomplete" in capsys.readouterr().out

    observations.write_bytes(original)
    replacement = b"x" * len(original)

    def replace(function: str, body: bytes) -> str:
        if function == OBSERVATION_RPC:
            observations.write_bytes(replacement)
        return "persisted"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=replace,
    ) == 1
    assert "the import may be incomplete" in capsys.readouterr().out


def test_disappeared_source_is_incomplete(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations, runs = _pair(tmp_path)

    def remove(function: str, body: bytes) -> str:
        if function == RUN_RPC:
            runs.unlink()
        return "persisted"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=remove,
    ) == 1
    captured = capsys.readouterr()
    assert "disappeared during import" in captured.out
    assert "the import may be incomplete" in captured.out
    assert str(runs.resolve()) in captured.out


def test_failed_rpc_reports_path_line_and_stops(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations, runs = _pair(tmp_path)
    second = OBSERVATION.replace("obs-1", "obs-2")
    third = OBSERVATION.replace("obs-1", "obs-3")
    observations.write_text("\n".join((OBSERVATION, second, third)) + "\n", encoding="utf-8")
    sent: list[str] = []

    def send(function: str, body: bytes) -> str:
        sent.append(json.loads(body)["payload"]["observation_id"])
        if json.loads(body)["payload"]["observation_id"] == "obs-2":
            raise RpcFailure("database unavailable", http_status=503)
        return "persisted"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 1
    captured = capsys.readouterr()
    assert str(observations.resolve()) in captured.out
    assert "line 2" in captured.out
    assert "record_type=observations" in captured.out
    assert "record_id=obs-2" in captured.out
    assert "http 503" in captured.out
    assert "database unavailable" in captured.out
    assert sent == ["obs-1", "obs-2"]
    assert "mode dry-run" not in captured.out


def test_repeated_backfill_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    observations, runs = _pair(tmp_path)
    before = observations.read_bytes(), runs.read_bytes()
    seen: set[bytes] = set()

    def send(function: str, body: bytes) -> str:
        if body in seen:
            return "duplicate"
        seen.add(body)
        return "persisted"

    command = _command()
    assert command.execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 0
    assert command.execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 0
    captured = capsys.readouterr()
    assert "observations persisted 1 duplicate 0 conflict 0" in captured.out
    assert "observations persisted 0 duplicate 1 conflict 0" in captured.out
    assert (observations.read_bytes(), runs.read_bytes()) == before


def test_before_window_runs_are_sent(tmp_path: Path) -> None:
    observations, runs = _pair(tmp_path)
    window = RUN.replace("run-1", "run-window").replace(
        '"requests_made":0',
        '"requests_made":0,"mode":"window"',
    )
    before = RUN.replace("run-1", "run-before").replace(
        '"requests_made":0',
        '"requests_made":0,"mode":"before_window","skip_reason":"before_window"',
    )
    runs.write_text(before + "\n" + window + "\n", encoding="utf-8")
    sent: list[str] = []

    def send(function: str, body: bytes) -> str:
        if function == RUN_RPC:
            sent.append(json.loads(body)["payload"]["run_id"])
        return "persisted"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 0
    assert sent == ["run-before", "run-window"]


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    observations = tmp_path / "observations.jsonl"
    runs = tmp_path / "runs.jsonl"
    observations.write_text(OBSERVATION + "\n", encoding="utf-8")
    runs.write_text(RUN + "\n", encoding="utf-8")
    return observations, runs


def test_dry_run_does_not_send(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[bytes] = []

    def send(function: str, body: bytes) -> str:
        calls.append(body)
        return "persisted"

    observations, runs = _pair(tmp_path)
    assert _command().execute(
        apply=False,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 0
    captured = capsys.readouterr()
    assert "mode dry-run" in captured.out
    assert "writes 0" in captured.out
    assert "sha256" in captured.out
    assert calls == []


def test_apply_uses_the_injected_sender_for_both_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    observations, runs = _pair(tmp_path)
    seen: list[tuple[str, bytes]] = []

    def send(function: str, body: bytes) -> str:
        seen.append((function, body))
        return "duplicate"

    assert _command().execute(
        apply=True,
        observation_path=observations,
        run_path=runs,
        sender=send,
    ) == 0
    functions = {function for function, _body in seen}
    assert functions == {OBSERVATION_RPC, RUN_RPC}
    assert seen[0][1] == rpc_body(OBSERVATION)
    assert seen[1][1] == rpc_body(RUN)
    captured = capsys.readouterr()
    assert "observations persisted 0 duplicate 1 conflict 0" in captured.out
    assert "runs persisted 0 duplicate 1 conflict 0" in captured.out
    assert "mode dry-run" not in captured.out
