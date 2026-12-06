"""Odds API credit budget: the floor, the cooldown, the run-log reader, and the window retry rules. No network."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from services.nba.odds_budget import (
    allows_request,
    cooldown_left,
    credits_spent,
    last_remaining,
    read_runs,
)
from services.nba.prospective import AppendLog, CollectionRun, LedgerRun, current_odds_url
from services.nba.reliability import PARTIAL_RESPONSE, decide_collection
from services.nba.schedule import parse_nba_schedule

T0 = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)


def run(
    *,
    at: datetime = T0,
    requests: int = 1,
    status: int | None = 200,
    last: int | None = 1,
    remaining: int | None = 100,
    mode: str = "window",
    skip: str | None = None,
    rid: str | None = None,
) -> CollectionRun:
    return CollectionRun(
        run_id=rid or f"{at.isoformat()}|{mode}|{status}|{remaining}",
        observed_at=at,
        endpoint=current_odds_url(),
        requests_made=requests,
        http_status=status,
        credits_last=last,
        credits_remaining=remaining,
        mode=mode,
        skip_reason=skip,
    )


def test_unknown_balance_is_allowed_and_the_floor_is_exact() -> None:
    assert allows_request(None, 25)
    assert allows_request(26, 25)  # leaves exactly the floor
    assert not allows_request(25, 25)
    assert not allows_request(0, 0)
    assert allows_request(1, 0)
    assert allows_request(30, 25, cost=5)
    assert not allows_request(29, 25, cost=5)


def test_invalid_budget_arguments_fail_loudly() -> None:
    with pytest.raises(ValueError):
        allows_request(10, -1)
    with pytest.raises(ValueError):
        allows_request(10, 0, cost=0)


def test_credits_spent_uses_the_provider_header_before_assuming_one() -> None:
    assert credits_spent(run(last=10)) == 10
    assert credits_spent(run(last=None)) == 1
    assert credits_spent(run(requests=2, last=None)) == 2
    assert credits_spent(run(requests=0, last=None)) == 0


def test_last_remaining_is_the_newest_reported_balance() -> None:
    runs = [
        run(at=T0, remaining=100),
        run(at=T0 + timedelta(hours=2), remaining=97),
        run(at=T0 + timedelta(hours=1), remaining=99),
        run(at=T0 + timedelta(hours=3), requests=0, remaining=None),
    ]
    assert last_remaining(runs) == 97
    assert last_remaining([run(remaining=None)]) is None
    assert last_remaining([]) is None


def test_cooldown_counts_any_paid_request_and_ignores_skipped_ticks() -> None:
    runs = [run(at=T0, mode="window"), run(at=T0 + timedelta(minutes=1), requests=0, mode="before_window", status=None)]
    assert cooldown_left(runs, T0 + timedelta(minutes=4), 600) == 360
    assert cooldown_left(runs, T0 + timedelta(minutes=10), 600) == 0
    assert cooldown_left(runs, T0 + timedelta(seconds=30), 0) == 0
    assert cooldown_left([], T0, 600) == 0
    assert cooldown_left([run(at=T0, requests=0, status=None)], T0, 600) == 0


def test_read_runs_returns_rows_and_refuses_a_broken_ledger(tmp_path: Path) -> None:
    path = tmp_path / "runs.jsonl"
    assert read_runs(path) == []
    log = AppendLog(path)
    log.append(run(rid="a"))
    log.append(run(rid="b", at=T0 + timedelta(minutes=1)))
    assert [row.run_id for row in read_runs(path)] == ["a", "b"]
    with path.open("a") as handle:
        handle.write("{not json}\n")
    with pytest.raises(ValueError, match="line 3"):
        read_runs(path)


def test_new_run_fields_are_additive_and_old_rows_still_load(tmp_path: Path) -> None:
    path = tmp_path / "runs.jsonl"
    old = (
        '{"run_id":"old","observed_at":"2026-12-05T02:13:52Z","endpoint":"https://api.the-odds-api.com/v4/sports/basketball_nba/odds",'
        '"requests_made":1,"http_status":200,"credits_last":1,"credits_used":4,"credits_remaining":496,"events_returned":6,'
        '"books_seen":[],"events_with_both_sides":0,"events_with_bookmaker_timestamp":0,"historical_endpoint_called":false,'
        '"mode":"window","skip_reason":null}\n'
    )
    path.write_text(old)
    row = read_runs(path)[0]
    assert row.requested_at is None and row.attempt is None
    stamped = LedgerRun.model_validate({**run(rid="new").model_dump(mode="json"), "requested_at": T0.isoformat(), "attempt": 2})
    assert stamped.model_dump(mode="json")["attempt"] == 2
    assert "attempt" not in CollectionRun.model_fields  # the typed schema is untouched


# ---- decide_collection ----

TIP = datetime(2026, 12, 7, 0, 30, tzinfo=timezone.utc)
INSIDE = TIP - timedelta(minutes=15)


def event():
    card = {
        "gameId": "0022601300",
        "gameStatus": 1,
        "gameStatusText": "7:30 pm ET",
        "gameDate": "12/06/2026",
        "gameDateTimeUTC": TIP.isoformat().replace("+00:00", "Z"),
        "seasonType": "Regular Season",
        "homeTeam": {"teamId": 1610612737, "teamTricode": "ATL"},
        "awayTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
    }
    return parse_nba_schedule({"leagueSchedule": {"gameDates": [{"gameDate": "x", "games": [card]}]}}).events[0]


def test_the_credit_floor_blocks_a_request_that_would_breach_it() -> None:
    ev = event()
    assert decide_collection([ev], INSIDE, [], [], quota_remaining=26, credit_floor=25).request_odds
    blocked = decide_collection([ev], INSIDE, [], [], quota_remaining=25, credit_floor=25)
    assert not blocked.request_odds and blocked.skip_reason == "quota"
    assert decide_collection([ev], INSIDE, [], [], quota_remaining=None, credit_floor=25).request_odds


def test_the_retry_limit_is_configurable_and_bounds_the_whole_window() -> None:
    ev = event()
    failed = [run(at=INSIDE, status=503, rid=f"f{i}", remaining=90) for i in range(2)]
    one = decide_collection([ev], INSIDE, [], failed[:1], quota_remaining=90, retry_limit=1)
    assert one.request_odds and one.retries_remaining == 0
    stopped = decide_collection([ev], INSIDE, [], failed, quota_remaining=90, retry_limit=1)
    assert not stopped.request_odds and stopped.skip_reason == "retry_limit"
    # The documented default of two retries still holds for callers that do not pass a limit.
    assert decide_collection([ev], INSIDE, [], failed, quota_remaining=90).request_odds


def test_a_200_that_is_not_a_slate_counts_as_a_failure() -> None:
    ev = event()
    partial = [run(at=INSIDE, status=200, skip=PARTIAL_RESPONSE, rid=f"p{i}", remaining=90) for i in range(2)]
    decision = decide_collection([ev], INSIDE, [], partial, quota_remaining=90, retry_limit=1)
    assert not decision.request_odds and decision.skip_reason == "retry_limit"
    healthy = [run(at=INSIDE, status=200, rid="ok", remaining=90)]
    assert decide_collection([ev], INSIDE, [], healthy, quota_remaining=90, retry_limit=0).request_odds


def test_checkpoint_failures_do_not_use_up_the_window_retries() -> None:
    ev = event()
    checkpoint = [
        run(at=INSIDE, status=503, mode="research_checkpoint", skip="k", rid=f"c{i}", remaining=90) for i in range(3)
    ]
    decision = decide_collection([ev], INSIDE, [], checkpoint, quota_remaining=90, retry_limit=1)
    assert decision.request_odds and decision.retries_remaining == 1
    rejected = [run(at=INSIDE, status=429, mode="research_checkpoint", skip="k", remaining=90)]
    assert decide_collection([ev], INSIDE, [], rejected, quota_remaining=90).skip_reason == "provider_rejected"
