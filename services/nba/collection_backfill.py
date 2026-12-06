"""One-time backfill of prospective JSONL lines through the collection RPCs.

The request body embeds each original line. Records are not rebuilt with
Pydantic. The JSONL files are only read.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

OBSERVATION_RPC = "nba_collection_insert_observation"
RUN_RPC = "nba_collection_insert_run"
OBSERVATION_ID = "observation_id"
RUN_ID = "run_id"
STATUSES = frozenset({"persisted", "duplicate", "conflict"})
SNAPSHOT = {"observations": 67, "runs": 75}

RpcSender = Callable[[str, bytes], str]


class BackfillError(RuntimeError):
    """A source line or a remote write cannot be accepted."""


class RpcFailure(BackfillError):
    """A remote call failed before it could be classified as a stored result."""

    def __init__(self, message: str, http_status: int | None = None) -> None:
        self.http_status = http_status
        super().__init__(sanitize_message(message))


@dataclass(frozen=True)
class SourceFile:
    kind: str
    function: str
    id_key: str
    path: Path
    size: int
    sha256: str
    lines: tuple[str, ...]

    @property
    def count(self) -> int:
        return len(self.lines)


@dataclass(frozen=True)
class WriteSummary:
    kind: str
    persisted: int
    duplicate: int
    conflict: int


def capture_source(
    path: Path,
    copy_dir: Path,
    *,
    kind: str,
    function: str,
    id_key: str,
) -> SourceFile:
    """Copy the file bytes and parse that copy. The original path is not written."""
    source = path.resolve()
    if not source.is_file():
        raise BackfillError(f"{kind} file is missing: {source}")
    data = source.read_bytes()
    copy_path = copy_dir / f"{kind}.jsonl"
    copy_path.write_bytes(data)
    copy_path.chmod(0o444)
    copied = copy_path.read_bytes()
    if copied != data:
        raise BackfillError(f"{source} snapshot copy did not match the captured bytes")
    return load_source(source, data=copied, kind=kind, function=function, id_key=id_key)


def load_source(
    path: Path,
    *,
    kind: str,
    function: str,
    id_key: str,
    data: bytes | None = None,
) -> SourceFile:
    source = path.resolve()
    if data is None:
        if not source.is_file():
            raise BackfillError(f"{kind} file is missing: {source}")
        data = source.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        raise BackfillError(f"{source} starts with a BOM")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BackfillError(f"{source} is not UTF-8") from exc
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        if line.strip() == "":
            raise BackfillError(f"{source} line {number} is blank")
        identity_of(line, id_key, path=source, kind=kind, number=number)
        wrapped = json.loads(rpc_body(line))
        if list(wrapped) != ["payload"] or wrapped["payload"] != json.loads(line):
            raise BackfillError(f"{source} line {number} cannot be sent unchanged")
    _reject_conflicting_duplicates(lines, id_key, source)
    return SourceFile(
        kind,
        function,
        id_key,
        source,
        len(data),
        hashlib.sha256(data).hexdigest(),
        tuple(lines),
    )


def ensure_stable(source: SourceFile) -> None:
    """Fail when the original file no longer matches the captured snapshot."""
    path = source.path
    if not path.is_file():
        raise BackfillError(
            f"{path} disappeared during import; the import may be incomplete"
        )
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != source.size or digest != source.sha256:
        raise BackfillError(
            f"{path} changed during import; "
            f"bytes {source.size} -> {len(data)}; "
            f"sha256 {source.sha256} -> {digest}; "
            f"the import may be incomplete"
        )


def rpc_body(raw_line: str) -> bytes:
    """Embed the original JSON text as the single jsonb argument."""
    return b'{"payload":' + raw_line.encode("utf-8") + b"}"


def identity_of(
    raw_line: str,
    id_key: str,
    *,
    path: Path,
    kind: str,
    number: int,
) -> str:
    location = f"{path} line {number} record_type={kind}"
    try:
        value = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        raise BackfillError(f"{location} is not JSON") from exc
    if not isinstance(value, dict):
        raise BackfillError(f"{location} is not a JSON object")
    record_id = value.get(id_key)
    if not isinstance(record_id, str) or record_id == "":
        raise BackfillError(f"{location} record_id=unavailable is missing {id_key}")
    return record_id


def send_source(source: SourceFile, send: RpcSender) -> WriteSummary:
    persisted = 0
    duplicate = 0
    for number, line in enumerate(source.lines, start=1):
        record_id = identity_of(
            line,
            source.id_key,
            path=source.path,
            kind=source.kind,
            number=number,
        )
        try:
            status = send(source.function, rpc_body(line))
        except RpcFailure as exc:
            raise _rpc_error(source, number, record_id, exc.http_status, str(exc)) from exc
        except BackfillError as exc:
            raise _rpc_error(source, number, record_id, None, str(exc)) from exc
        if status == "persisted":
            persisted += 1
        elif status == "duplicate":
            duplicate += 1
        elif status == "conflict":
            raise _rpc_error(
                source,
                number,
                record_id,
                200,
                "conflict; later lines were not sent",
            )
        else:
            raise _rpc_error(
                source,
                number,
                record_id,
                200,
                f"unexpected response {status!r}; later lines were not sent",
            )
    return WriteSummary(source.kind, persisted, duplicate, 0)


class SupabaseRpc:
    """POST the raw body to the two approved PostgREST functions."""

    def __init__(self, client: httpx.Client, url: str, key: str) -> None:
        self._client = client
        self._endpoint = url.rstrip("/") + "/rest/v1/rpc/"
        self._headers = {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def __call__(self, function: str, body: bytes) -> str:
        if function not in {OBSERVATION_RPC, RUN_RPC}:
            raise BackfillError(f"refusing unapproved function {function}")
        try:
            response = self._client.post(
                self._endpoint + function,
                content=body,
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise RpcFailure(f"request failed: {type(exc).__name__}") from exc
        return status_from_response(response.status_code, response.text)


def status_from_response(status_code: int, body: str) -> str:
    if status_code != 200:
        raise RpcFailure(_error_message(body), http_status=status_code)
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RpcFailure("response was not JSON", http_status=status_code) from exc
    if not isinstance(parsed, str) or parsed not in STATUSES:
        raise RpcFailure(f"unexpected response {parsed!r}", http_status=status_code)
    return parsed


def sanitize_message(message: str) -> str:
    cleaned = _SECRET.sub(r"\1[redacted]", message).replace("\n", " ")
    return cleaned[:300]


def _rpc_error(
    source: SourceFile,
    number: int,
    record_id: str | None,
    http_status: int | None,
    message: str,
) -> BackfillError:
    identity = record_id if record_id else "unavailable"
    status = str(http_status) if http_status is not None else "unavailable"
    return BackfillError(
        f"{source.path} line {number} record_type={source.kind} "
        f"record_id={identity} http {status}: {sanitize_message(message)}"
    )


def _reject_conflicting_duplicates(lines: list[str], id_key: str, path: Path) -> None:
    seen: dict[str, object] = {}
    for number, line in enumerate(lines, start=1):
        value = json.loads(line)
        record_id = value[id_key]
        previous = seen.get(record_id)
        if previous is None:
            seen[record_id] = value
        elif previous != value:
            raise BackfillError(
                f"{path} line {number} record_type repeats {record_id} with a different payload"
            )


_SECRET = re.compile(r"(?i)(authorization\s*[:=]\s*|apikey\s*[:=]\s*|bearer\s+)(\S+)")


def _error_message(body: str) -> str:
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
        return parsed["message"][:300]
    return "request was rejected"
