"""Opt-in research checkpoints, the retry loop, and the collector lock. No network: every provider call is a stub."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from services.nba import checkpoints
from services.nba.checkpoints import CheckpointConfigError, due_checkpoints, parse_game_ids, parse_minutes
from services.nba.prospective import AppendLog, CollectionRun, current_odds_url
from services.nba.reliability import LOCK_HELD_ENV, exclusive_lock
from services.nba.schedule import parse_nba_schedule

ROOT = Path(__file__).resolve().parents[1]
TIP = datetime(2026, 12, 7, 0, 30, tzinfo=timezone.utc)
IDS = {"atl": 1610612737, "bos": 1610612738, "por": 1610612757, "uta": 1610612762}
TRI = {"atl": "ATL", "bos": "BOS", "por": "POR", "uta": "UTA"}
NAMES = {"atl": "Atlanta Hawks", "bos": "Boston Celtics"}


def card(game_id: str, tip: datetime, home: str, away: str, status: int = 1) -> dict:
    return {
        "gameId": game_id,
        "gameStatus": status,
        "gameStatusText": "Final" if status == 3 else "7:30 pm ET",
        "gameDate": "12/06/2026",
        "gameDateTimeUTC": tip.isoformat().replace("+00:00", "Z"),
        "seasonType": "Regular Season",
        "homeTeam": {"teamId": IDS[home], "teamTricode": TRI[home], **({"score": 100} if status == 3 else {})},
        "awayTeam": {"teamId": IDS[away], "teamTricode": TRI[away], **({"score": 90} if status == 3 else {})},
    }


def events(*cards: dict):
    return parse_nba_schedule({"leagueSchedule": {"gameDates": [{"gameDate": "x", "games": list(cards)}]}}).events


def paid(at: datetime, key: str, *, status: int = 200, last: int | None = 1, remaining: int | None = 400) -> CollectionRun:
    return CollectionRun(
        run_id=f"{at.isoformat()}|{key}|{status}",
        observed_at=at,
        endpoint=current_odds_url(),
        requests_made=1,
        http_status=status,
        credits_last=last,
        credits_remaining=remaining,
        mode=checkpoints.MODE,
        skip_reason=key,
    )


def due(evs, now, runs=(), *, minutes=(60, 30), cap=10, remaining=400, floor=25, game_ids=frozenset()):
    return due_checkpoints(list(evs), now, list(runs), minutes=minutes, cap=cap, game_ids=game_ids, remaining=remaining, floor=floor)


# ---- configuration ----


def test_minutes_parse_sort_and_drop_the_ones_the_normal_window_covers() -> None:
    assert parse_minutes("") == ()
    assert parse_minutes("   ") == ()
    assert parse_minutes("30, 60,60") == (60, 30)
    assert parse_minutes("60,30,15,10") == (60, 30)  # 15 and 10 are inside tip-20..tip-10 and cost nothing extra
    assert parse_minutes("20") == ()


@pytest.mark.parametrize("raw", ["abc", "60,,30", "9", "181", "-5", "60;30", "1.5"])
def test_a_bad_checkpoint_setting_fails_loudly(raw: str) -> None:
    with pytest.raises(CheckpointConfigError):
        parse_minutes(raw)


def test_game_ids_parse() -> None:
    assert parse_game_ids("") == frozenset()
    assert parse_game_ids(" 0022601300 , 0022601301,") == {"0022601300", "0022601301"}


# ---- due_checkpoints ----


def test_nothing_is_due_when_disabled() -> None:
    evs = events(card("0022601300", TIP, "atl", "bos"))
    now = TIP - timedelta(minutes=58)
    assert due(evs, now, minutes=()) == []
    assert due(evs, now, cap=0) == []


def test_a_checkpoint_is_due_from_its_minute_until_the_grace_ends() -> None:
    evs = events(card("0022601300", TIP, "atl", "bos"))
    assert due(evs, TIP - timedelta(minutes=61)) == []
    first = due(evs, TIP - timedelta(minutes=60))
    assert [(d.minutes, d.game_ids) for d in first] == [(60, ("0022601300",))]
    assert due(evs, TIP - timedelta(minutes=53, seconds=1))  # still inside the 7-minute grace
    assert due(evs, TIP - timedelta(minutes=52, seconds=59)) == []
    assert [d.minutes for d in due(evs, TIP - timedelta(minutes=29))] == [30]
    assert due(evs, TIP - timedelta(minutes=15)) == []  # the normal window handles this one


def test_games_that_tip_together_share_one_request() -> None:
    evs = events(card("0022601300", TIP, "atl", "bos"), card("0022601301", TIP, "por", "uta"))
    result = due(evs, TIP - timedelta(minutes=58))
    assert len(result) == 1 and set(result[0].game_ids) == {"0022601300", "0022601301"}


def test_completed_started_and_unselected_games_are_never_due() -> None:
    final = events(card("0022601300", TIP, "atl", "bos", status=3))
    assert due(final, TIP - timedelta(minutes=58)) == []
    started = events(card("0022601300", TIP, "atl", "bos"))
    assert due(started, TIP + timedelta(minutes=1)) == []
    two = events(card("0022601300", TIP, "atl", "bos"), card("0022601301", TIP, "por", "uta"))
    only = due(two, TIP - timedelta(minutes=58), game_ids=frozenset({"0022601301"}))
    assert only[0].game_ids == ("0022601301",)


def test_an_attempted_checkpoint_never_repeats_whatever_its_outcome() -> None:
    evs = events(card("0022601300", TIP, "atl", "bos"))
    now = TIP - timedelta(minutes=58)
    key = checkpoints.checkpoint_key(TIP, 60)
    for status in (200, 503, 429):
        assert due(evs, now, [paid(now, key, status=status)]) == []
    assert due(evs, now, [paid(now, checkpoints.checkpoint_key(TIP, 30))])  # a different minute is independent


def test_the_credit_cap_is_strict_and_counts_actual_credits() -> None:
    later = TIP + timedelta(minutes=30)
    evs = events(card("0022601300", TIP, "atl", "bos"), card("0022601301", later, "por", "uta"))
    now = TIP - timedelta(minutes=28)  # (TIP,30) and (later,60) are both due
    assert [d.minutes for d in due(evs, now, cap=1)] == [30]
    assert len(due(evs, now, cap=2)) == 2
    spent = [paid(TIP - timedelta(hours=3), "old|60", last=4)]
    assert due(evs, now, spent, cap=4) == []
    assert len(due(evs, now, spent, cap=5)) == 1
    assert checkpoints.credits_used(spent) == 4
    assert checkpoints.cap_left(spent, 3) == 0


def test_the_credit_floor_stops_checkpoints() -> None:
    evs = events(card("0022601300", TIP, "atl", "bos"))
    now = TIP - timedelta(minutes=58)
    assert due(evs, now, remaining=26, floor=25)
    assert due(evs, now, remaining=25, floor=25) == []
    assert due(evs, now, remaining=None, floor=25)


# ---- the collector script ----


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_nba_prospective", ROOT / "scripts" / "collect_nba_prospective.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def payload(updated: datetime) -> list[object]:
    stamp = updated.isoformat().replace("+00:00", "Z")
    return [
        {
            "sport_key": "basketball_nba",
            "home_team": NAMES["atl"],
            "away_team": NAMES["bos"],
            "commence_time": TIP.isoformat().replace("+00:00", "Z"),
            "bookmakers": [
                {
                    "key": "fanduel",
                    "last_update": stamp,
                    "markets": [
                        {
                            "key": "h2h",
                            "last_update": stamp,
                            "outcomes": [{"name": NAMES["atl"], "price": -150}, {"name": NAMES["bos"], "price": 130}],
                        }
                    ],
                }
            ],
        }
    ]


class Provider:
    """A scripted `_odds`: each call pops the next (status, remaining) and never touches the network."""

    def __init__(self, *results, body=None) -> None:
        self.results = list(results)
        self.body = body
        self.calls = 0

    def __call__(self, enabled: bool = True):
        self.calls += 1
        result = self.results.pop(0) if self.results else (200, 300)
        if isinstance(result, Exception):
            raise result
        status, remaining = result
        audit = {"requests_made": 1, "http_status": status, "credits_last": 1, "credits_remaining": remaining}
        if status != 200:
            return None, audit
        return self.body, audit


@pytest.fixture()
def collector(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    module = load_collector()
    monkeypatch.setattr(module, "DOC_PATH", tmp_path / "doc.md")
    monkeypatch.setattr(module, "LOCK_PATH", tmp_path / "collector.lock")
    monkeypatch.setattr(module, "_elo", lambda event, now: None)
    monkeypatch.setattr(module, "fetch_kalshi", lambda selected, enabled: ({}, {}, {}, 0))
    return module


def logs(tmp_path: Path) -> tuple[AppendLog, AppendLog]:
    return AppendLog(tmp_path / "observations.jsonl"), AppendLog(tmp_path / "runs.jsonl")


def enable(monkeypatch: pytest.MonkeyPatch, module, *, minutes="60,30", cap=5, ids="") -> None:
    monkeypatch.setattr(module.settings, "nba_checkpoint_minutes", minutes)
    monkeypatch.setattr(module.settings, "nba_checkpoint_credit_cap", cap)
    monkeypatch.setattr(module.settings, "nba_checkpoint_game_ids", ids)
    monkeypatch.setattr(module.settings, "odds_credit_floor", 25)


def test_disabled_checkpoints_make_no_request_and_read_nothing(collector, monkeypatch, tmp_path: Path) -> None:
    observations, runs = logs(tmp_path)
    provider = Provider()
    monkeypatch.setattr(collector, "_odds", provider)
    evs = events(card("0022601300", TIP, "atl", "bos"))
    now = TIP - timedelta(minutes=58)
    for minutes, cap in (("", 5), ("60,30", 0), ("", 0)):
        enable(monkeypatch, collector, minutes=minutes, cap=cap)
        assert collector._checkpoints(evs, now, observations, runs) == 0
    assert provider.calls == 0
    assert not (tmp_path / "runs.jsonl").exists() and not (tmp_path / "observations.jsonl").exists()


def test_an_enabled_checkpoint_captures_once_and_keeps_the_outside_window_label(collector, monkeypatch, tmp_path: Path) -> None:
    observations, runs = logs(tmp_path)
    provider = Provider((200, 399), body=payload(TIP - timedelta(minutes=59)))
    monkeypatch.setattr(collector, "_odds", provider)
    enable(monkeypatch, collector)
    evs = events(card("0022601300", TIP, "atl", "bos"))
    now = TIP - timedelta(minutes=58)

    assert collector._checkpoints(evs, now, observations, runs) == 1
    assert provider.calls == 1
    row = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[0])
    assert row["mode"] == "research_checkpoint"
    assert row["skip_reason"] == checkpoints.checkpoint_key(TIP, 60)
    assert row["requests_made"] == 1 and row["attempt"] == 1 and row["requested_at"] is not None
    assert row["credits_last"] == 1 and row["credits_remaining"] == 399

    stored = observations.observations()
    assert stored and all(item.window == "before_window" for item in stored)
    assert not any(item.window == "inside" or item.comparable for item in stored)
    assert all("checkpoint:60" in item.detail for item in stored)

    # The same tick again, and the next tick, never repeat it.
    assert collector._checkpoints(evs, now, observations, runs) == 0
    assert collector._checkpoints(evs, now + timedelta(minutes=5), observations, runs) == 0
    assert provider.calls == 1


@pytest.mark.parametrize("outcome", [(503, 300), (429, 300), httpx.ConnectTimeout("slow")])
def test_a_failed_checkpoint_is_recorded_and_never_retried(collector, monkeypatch, tmp_path: Path, outcome) -> None:
    observations, runs = logs(tmp_path)
    provider = Provider(outcome)
    monkeypatch.setattr(collector, "_odds", provider)
    enable(monkeypatch, collector)
    evs = events(card("0022601300", TIP, "atl", "bos"))
    now = TIP - timedelta(minutes=58)
    assert collector._checkpoints(evs, now, observations, runs) == 1
    assert collector._checkpoints(evs, now + timedelta(minutes=2), observations, runs) == 0
    assert provider.calls == 1
    assert not (tmp_path / "observations.jsonl").exists()
    rows = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["mode"] == "research_checkpoint" and rows[0]["requests_made"] == 1


def test_two_checkpoints_in_one_tick_keep_separate_ledger_rows(collector, monkeypatch, tmp_path: Path) -> None:
    observations, runs = logs(tmp_path)
    provider = Provider((503, 300), (503, 299))
    monkeypatch.setattr(collector, "_odds", provider)
    enable(monkeypatch, collector, cap=5)
    later = TIP + timedelta(minutes=30)
    evs = events(card("0022601300", TIP, "atl", "bos"), card("0022601301", later, "por", "uta"))
    assert collector._checkpoints(evs, TIP - timedelta(minutes=28), observations, runs) == 2
    assert len((tmp_path / "runs.jsonl").read_text().splitlines()) == 2


def test_the_cap_and_the_floor_stop_further_requests(collector, monkeypatch, tmp_path: Path) -> None:
    observations, runs = logs(tmp_path)
    provider = Provider((503, 300))
    monkeypatch.setattr(collector, "_odds", provider)
    enable(monkeypatch, collector, cap=1)
    later = TIP + timedelta(minutes=30)
    evs = events(card("0022601300", TIP, "atl", "bos"), card("0022601301", later, "por", "uta"))
    assert collector._checkpoints(evs, TIP - timedelta(minutes=28), observations, runs) == 1
    assert collector._checkpoints(evs, TIP - timedelta(minutes=28), observations, runs) == 0
    assert provider.calls == 1

    low_runs = AppendLog(tmp_path / "low.jsonl")
    low_runs.append(paid(TIP - timedelta(days=1), "x|y", remaining=25).model_copy(update={"mode": "window", "skip_reason": None}))
    enable(monkeypatch, collector, cap=5)
    assert collector._checkpoints(evs, TIP - timedelta(minutes=28), AppendLog(tmp_path / "o2.jsonl"), low_runs) == 0
    assert provider.calls == 1


def test_a_bad_checkpoint_setting_is_reported_and_spends_nothing(collector, monkeypatch, tmp_path: Path, capsys) -> None:
    observations, runs = logs(tmp_path)
    provider = Provider()
    monkeypatch.setattr(collector, "_odds", provider)
    enable(monkeypatch, collector, minutes="sixty")
    evs = events(card("0022601300", TIP, "atl", "bos"))
    assert collector._checkpoints(evs, TIP - timedelta(minutes=58), observations, runs) == 0
    assert "checkpoints refused" in capsys.readouterr().out
    assert provider.calls == 0


# ---- the window retry loop ----


def window_inputs(tmp_path: Path):
    observations, runs = logs(tmp_path)
    selected = events(card("0022601300", TIP, "atl", "bos"))
    return selected, TIP - timedelta(minutes=15), observations, runs


def run_loop(collector, tmp_path: Path, provider: Provider, **kwargs):
    selected, now, observations, runs = window_inputs(tmp_path)
    sleeps: list[float] = []
    kwargs.setdefault("retries_remaining", 1)
    result = collector._collect_with_retries(
        selected,
        now,
        kwargs.pop("retries_remaining"),
        observations,
        runs,
        sleep=sleeps.append,
        **kwargs,
    )
    return result, sleeps, [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]


def test_a_retry_waits_for_the_backoff_and_each_attempt_is_stamped(collector, monkeypatch, tmp_path: Path) -> None:
    provider = Provider((503, 90), (200, 89), body=payload(TIP - timedelta(minutes=16)))
    monkeypatch.setattr(collector, "_odds", provider)
    (_, stored, _, _), sleeps, rows = run_loop(collector, tmp_path, provider, remaining=91, floor=25, backoff=5.0)
    assert provider.calls == 2 and sleeps == [5.0]
    assert [row["attempt"] for row in rows] == [1, 2]
    assert [row["http_status"] for row in rows] == [503, 200]
    assert all(row["requested_at"] is not None and row["mode"] == "window" for row in rows)
    assert stored.count("persisted") > 0


def test_no_retry_when_the_retry_budget_is_spent(collector, monkeypatch, tmp_path: Path) -> None:
    provider = Provider((503, 90))
    monkeypatch.setattr(collector, "_odds", provider)
    _, sleeps, rows = run_loop(collector, tmp_path, provider, retries_remaining=0, remaining=91, floor=25, backoff=5.0)
    assert provider.calls == 1 and sleeps == [] and len(rows) == 1


def test_a_retry_that_would_breach_the_credit_floor_is_not_sent(collector, monkeypatch, tmp_path: Path) -> None:
    provider = Provider((503, 25))
    monkeypatch.setattr(collector, "_odds", provider)
    _, sleeps, _ = run_loop(collector, tmp_path, provider, remaining=26, floor=25, backoff=5.0)
    assert provider.calls == 1 and sleeps == []


def test_a_transport_error_is_assumed_to_have_cost_a_credit(collector, monkeypatch, tmp_path: Path) -> None:
    provider = Provider(httpx.ReadTimeout("slow"))
    monkeypatch.setattr(collector, "_odds", provider)
    _, sleeps, rows = run_loop(collector, tmp_path, provider, remaining=26, floor=25, backoff=5.0)
    assert provider.calls == 1 and sleeps == []
    assert rows[0]["requests_made"] == 1 and rows[0]["http_status"] is None and rows[0]["credits_last"] is None


def test_a_200_that_is_not_a_slate_is_flagged_and_not_retried(collector, monkeypatch, tmp_path: Path) -> None:
    provider = Provider((200, 90), body=None)
    monkeypatch.setattr(collector, "_odds", provider)
    _, sleeps, rows = run_loop(collector, tmp_path, provider, remaining=91, floor=25, backoff=5.0)
    assert provider.calls == 1 and sleeps == []
    assert rows[0]["skip_reason"] == "partial_response"


# ---- the collector lock ----


def test_running_the_collector_directly_cannot_overlap_a_tick(collector, monkeypatch, tmp_path: Path, capsys) -> None:
    calls: list[str] = []
    monkeypatch.setattr(collector, "_collect_once", lambda: calls.append("ran"))
    monkeypatch.delenv(LOCK_HELD_ENV, raising=False)

    held = exclusive_lock(collector.LOCK_PATH)
    assert held is not None
    collector.main()
    assert calls == [] and "duplicate_invocation" in capsys.readouterr().out
    held.close()

    collector.main()  # lock is free: it runs, then releases the lock
    assert calls == ["ran"]
    again = exclusive_lock(collector.LOCK_PATH)
    assert again is not None
    again.close()


def test_a_collector_started_by_the_tick_does_not_wait_on_its_parents_lock(collector, monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(collector, "_collect_once", lambda: calls.append("ran"))
    held = exclusive_lock(collector.LOCK_PATH)
    assert held is not None
    monkeypatch.setenv(LOCK_HELD_ENV, "1")
    collector.main()
    held.close()
    assert calls == ["ran"]


def test_the_tick_hands_its_lock_to_the_collector_it_starts(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("nba_collection_tick", ROOT / "scripts" / "nba_collection_tick.py")
    assert spec is not None and spec.loader is not None
    tick = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tick)
    seen: dict[str, object] = {}

    class Done:
        returncode = 0

    def fake_run(command, **kwargs):
        seen.update(kwargs)
        return Done()

    monkeypatch.setattr(tick.subprocess, "run", fake_run)
    assert tick._collect() == 0
    assert seen["env"][LOCK_HELD_ENV] == "1"
