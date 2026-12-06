"""Odds API credit budget: a configurable floor, a manual-refresh cooldown, and the run-log reader.

Pure functions over `CollectionRun` rows. Nothing here calls a provider. The provider's own
`x-requests-remaining` header is the authority for the balance; these helpers only decide whether the
next request may be sent.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from pathlib import Path

from domain.sports import ensure_utc
from services.nba.prospective import CollectionRun, LedgerRun

#: One current US h2h request. Used only when a run row carries no `x-requests-last` header.
ASSUMED_CREDITS_PER_REQUEST = 1


def read_runs(path: Path) -> list[LedgerRun]:
    """Every run row in an append-only journal, oldest first. A malformed line raises: a broken ledger must not read as empty."""

    if not path.exists():
        return []
    rows: list[LedgerRun] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(LedgerRun.model_validate_json(line))
        except ValueError as exc:
            raise ValueError(f"{path.name} line {number} is not a collection run") from exc
    return rows


def last_remaining(runs: list[CollectionRun]) -> int | None:
    """The newest balance the provider reported. None when no run has recorded one."""

    known = [run for run in runs if run.credits_remaining is not None]
    if not known:
        return None
    return max(known, key=lambda run: ensure_utc(run.observed_at)).credits_remaining


def allows_request(remaining: int | None, floor: int, cost: int = ASSUMED_CREDITS_PER_REQUEST) -> bool:
    """True when sending one request still leaves at least `floor` credits.

    An unknown balance is allowed: the first response reports it, and every later decision then uses it.
    """

    if floor < 0 or cost < 1:
        raise ValueError("floor must be 0 or more and cost 1 or more")
    return remaining is None or remaining - cost >= floor


def credits_spent(run: CollectionRun) -> int:
    """Credits a run consumed: the provider's `x-requests-last`, else one per request made."""

    if run.requests_made <= 0:
        return 0
    if run.credits_last is not None:
        return run.credits_last
    return ASSUMED_CREDITS_PER_REQUEST * run.requests_made


def cooldown_left(runs: list[CollectionRun], now: datetime, seconds: int) -> int:
    """Whole seconds until a manual refresh may spend a credit; 0 when it may.

    Any run that made a request counts, whether a scheduled capture, a checkpoint, or an earlier refresh,
    so a refresh cannot immediately repeat a credit a tick just spent.
    """

    if seconds <= 0:
        return 0
    paid = [ensure_utc(run.observed_at) for run in runs if run.requests_made > 0]
    if not paid:
        return 0
    ready = max(paid) + timedelta(seconds=seconds)
    left = (ready - ensure_utc(now)).total_seconds()
    return max(0, math.ceil(left))
