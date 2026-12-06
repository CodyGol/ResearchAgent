"""Opt-in research checkpoints: capture a game 60 or 30 minutes before tip, within a strict credit cap.

Disabled unless `NBA_CHECKPOINT_MINUTES` names minutes and `NBA_CHECKPOINT_CREDIT_CAP` is above zero. A
checkpoint is one ordinary current-slate request that serves every selected game at that tip, so the cost is
one credit per (tip, minute). Rows keep their real `before_window` / `outside_window` classification; nothing
here can mark a row `in_window`.

Minutes from 10 to 20 fall inside the normal collection window (tip-20 through tip-10), which already
captures the slate for free. They are accepted in the setting and ignored, so they never spend a credit.
Each checkpoint is attempted once: it is never retried, and a failed attempt still counts as done.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from domain.sports import EventStatus, SportsEvent, ensure_utc
from services.nba.odds_budget import allows_request, credits_spent
from services.nba.prospective import CollectionRun

MODE = "research_checkpoint"
#: The normal window already covers tip-20 through tip-10.
WINDOW_OPENS_MINUTES = 20
WINDOW_CLOSES_MINUTES = 10
MAX_MINUTES = 180
#: A tick can land this long after a checkpoint minute (launchd runs every 5 minutes) and still capture it.
GRACE = timedelta(minutes=7)


class CheckpointConfigError(ValueError):
    """The checkpoint setting is not a list of whole minutes. Fatal: fix the setting, do not guess."""


@dataclass(frozen=True)
class DueCheckpoint:
    tip: datetime
    minutes: int
    game_ids: tuple[str, ...]

    @property
    def key(self) -> str:
        return checkpoint_key(self.tip, self.minutes)


def checkpoint_key(tip: datetime, minutes: int) -> str:
    """The duplicate-prevention key stored in `skip_reason` of the checkpoint run row."""

    return f"{ensure_utc(tip).isoformat()}|{minutes}"


def parse_minutes(raw: str) -> tuple[int, ...]:
    """`"60, 30"` -> (60, 30). Empty is disabled. Minutes 10-20 are dropped because the normal window covers them."""

    text = raw.strip()
    if not text:
        return ()
    minutes: list[int] = []
    for part in text.split(","):
        item = part.strip()
        if not item.isdigit():
            raise CheckpointConfigError(f"checkpoint minutes must be whole numbers, got {item!r}")
        value = int(item)
        if not WINDOW_CLOSES_MINUTES <= value <= MAX_MINUTES:
            raise CheckpointConfigError(
                f"checkpoint minutes must be {WINDOW_CLOSES_MINUTES} to {MAX_MINUTES}, got {value}"
            )
        if value <= WINDOW_OPENS_MINUTES:
            continue
        if value not in minutes:
            minutes.append(value)
    return tuple(sorted(minutes, reverse=True))


def parse_game_ids(raw: str) -> frozenset[str]:
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def credits_used(runs: Iterable[CollectionRun]) -> int:
    """Credits every checkpoint request has consumed so far."""

    return sum(credits_spent(run) for run in runs if run.mode == MODE)


def cap_left(runs: Iterable[CollectionRun], cap: int) -> int:
    return max(0, cap - credits_used(runs))


def due_checkpoints(
    events: list[SportsEvent],
    now: datetime,
    runs: list[CollectionRun],
    *,
    minutes: tuple[int, ...],
    cap: int,
    game_ids: frozenset[str] = frozenset(),
    remaining: int | None,
    floor: int,
) -> list[DueCheckpoint]:
    """The checkpoints to capture on this tick, earliest tip first. Empty when disabled, capped, or below the floor.

    Only scheduled games that have not tipped are eligible, so a completed game never spends a credit. A
    (tip, minute) already attempted, in any outcome, is not due again.
    """

    if not minutes or cap <= 0:
        return []
    moment = ensure_utc(now)
    attempted = {run.skip_reason for run in runs if run.mode == MODE and run.requests_made > 0}
    budget = cap_left(runs, cap)
    due: list[DueCheckpoint] = []
    groups: dict[tuple[datetime, int], list[str]] = {}
    for event in sorted(events, key=lambda item: item.start_time):
        game_id = str(event.provider_ids.get("nba") or "")
        if not game_id or event.status is not EventStatus.SCHEDULED:
            continue
        if game_ids and game_id not in game_ids:
            continue
        tip = ensure_utc(event.start_time)
        if tip <= moment:
            continue
        for minute in minutes:
            target = tip - timedelta(minutes=minute)
            if target <= moment < target + GRACE:
                groups.setdefault((tip, minute), []).append(game_id)
    spendable = remaining
    for (tip, minute), ids in sorted(groups.items()):
        if checkpoint_key(tip, minute) in attempted:
            continue
        if budget < 1 or not allows_request(spendable, floor):
            break
        due.append(DueCheckpoint(tip=tip, minutes=minute, game_ids=tuple(ids)))
        budget -= 1
        if spendable is not None:
            spendable -= 1
    return due
