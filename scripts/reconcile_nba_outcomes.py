"""Append official finals for collected games.

The games page is the source. The odds API is not called. A repeated run
leaves the existing outcome row in place.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx

from services.nba.collection_backfill import RpcSender, SupabaseRpc
from services.nba.games_page import page_props, schedule_document
from services.nba.journal_sync import SyncError, drain_journals
from services.nba.prospective import AppendLog
from services.nba.reliability import exclusive_lock, first_comparison_problems, reconcile
from services.nba.results import finals_from_league_schedule
from services.nba.schedule import parse_nba_schedule

ROOT = Path(__file__).resolve().parents[1]
PROSPECTIVE = ROOT / "data" / "nba" / "prospective"
LOG_PATH = PROSPECTIVE / "observations.jsonl"
LOCK_PATH = PROSPECTIVE / "collector.lock"
RUN_PATH = PROSPECTIVE / "runs.jsonl"
CURSOR_PATH = PROSPECTIVE / "supabase.cursor"
GAMES_PAGE = "https://www.nba.com/games?date={date}"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
PREGAME = {"model", "sportsbook", "kalshi", "consensus"}


def main(
    lock_path: Path | None = None,
    log_path: Path | None = None,
    run_path: Path | None = None,
    cursor_path: Path | None = None,
    sender: RpcSender | None = None,
) -> int:
    lock = lock_path or LOCK_PATH
    observations = log_path or LOG_PATH
    runs = run_path or RUN_PATH
    cursor = cursor_path or CURSOR_PATH
    held = exclusive_lock(lock)
    if held is None:
        print("reconcile blocked; collection lock is held")
        return 1
    try:
        return _reconcile(observations, runs, cursor, sender)
    finally:
        held.close()


def _reconcile(
    log_path: Path,
    run_path: Path,
    cursor_path: Path,
    sender: RpcSender | None,
) -> int:
    if not log_path.exists():
        print("observations missing")
        return 1
    before = log_path.read_text(encoding="utf-8").splitlines()
    log = AppendLog(log_path)
    rows = log.observations()
    problems = first_comparison_problems(rows)
    if problems:
        print("comparison", *problems)
        return 1
    collected = {row.official_game_id for row in rows if row.kind in PREGAME}
    finals_already = {row.official_game_id for row in rows if row.kind == "outcome" and row.status == "final"}
    dates = sorted({row.league_date for row in rows if row.official_game_id in collected - finals_already and row.league_date})
    now = datetime.now(timezone.utc).replace(microsecond=0)
    appended = 0
    for league_date in dates:
        document = _document(league_date)
        parsed = parse_nba_schedule(document)
        events = [event for event in parsed.events if str(event.provider_ids.get("nba")) in collected]
        finals = [game for game in finals_from_league_schedule(document).games if game.source_key in collected]
        for outcome in reconcile(events, log.observations(), finals, now):
            result = log.append(outcome)
            appended += result == "persisted"
            print(
                "outcome",
                outcome.official_game_id,
                outcome.status,
                outcome.home_score,
                outcome.away_score,
                result,
            )
    after = log_path.read_text(encoding="utf-8").splitlines()
    if after[: len(before)] != before:
        print("original observations changed")
        return 1
    remaining = first_comparison_problems(log.observations())
    if remaining:
        print("comparison", *remaining)
        return 1
    if not _drain(log_path, run_path, cursor_path, sender):
        return 1
    print("appended", appended, "preserved", "0022600340")
    return 0


def _drain(
    observation_path: Path,
    run_path: Path,
    cursor_path: Path,
    sender: RpcSender | None,
) -> bool:
    client: httpx.Client | None = None
    active = sender
    try:
        if active is None:
            from config import settings

            if not settings.supabase_url or not settings.supabase_key:
                print("sync stopped: supabase is not configured")
                return False
            client = httpx.Client(timeout=30.0)
            active = SupabaseRpc(client, settings.supabase_url, settings.supabase_key)
        try:
            drain_journals(
                observation_path=observation_path,
                run_path=run_path,
                cursor_path=cursor_path,
                sender=active,
            )
        except SyncError as exc:
            print(f"sync stopped: {exc}")
            return False
    finally:
        if client is not None:
            client.close()
    return True


def _document(league_date: str) -> dict[str, object]:
    try:
        response = httpx.get(
            GAMES_PAGE.format(date=league_date),
            headers={"User-Agent": USER_AGENT},
            timeout=30.0,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        raise SystemExit(f"games page {league_date} was not retrieved: {exc}") from exc
    if response.status_code != 200:
        raise SystemExit(f"games page {league_date} returned {response.status_code}")
    if "historical" in str(response.url):
        raise SystemExit("refusing a historical odds URL")
    return schedule_document(page_props(response.text))


if __name__ == "__main__":
    raise SystemExit(main())
