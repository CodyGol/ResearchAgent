"""Record closed collection windows and write the lifecycle report.

This command does not call the odds API and does not invent prices.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx

from services.nba.games_page import page_props, schedule_document
from services.nba.prospective import AppendLog, CollectionRun, LedgerRun
from services.nba.reliability import first_comparison_problems, lifecycle_document, missed_window_records
from domain.sports import SportsEvent
from services.nba.schedule import parse_nba_schedule

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "data" / "nba" / "prospective" / "observations.jsonl"
RUN_PATH = ROOT / "data" / "nba" / "prospective" / "runs.jsonl"
DOC_PATH = ROOT / "docs" / "NBA_GAME_LIFECYCLE.md"
GAMES_PAGE = "https://www.nba.com/games"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def main() -> int:
    observations = AppendLog(LOG_PATH)
    runs = _runs()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    events = _upcoming()
    recorded = missed_window_records(events, observations.observations(), runs, now)
    for row in recorded:
        print("missed_window", row.official_game_id, row.detail, observations.append(row))
    document = lifecycle_document(observations.observations(), runs, events, now)
    DOC_PATH.write_text(document, encoding="utf-8")
    print("wrote", DOC_PATH)
    problems = first_comparison_problems(observations.observations())
    if problems and problems != ["portland comparison is not in this log"]:
        print("comparison", *problems)
        return 1
    return 0


def _runs() -> list[CollectionRun]:
    if not RUN_PATH.exists():
        return []
    return [
        LedgerRun.model_validate_json(line)
        for line in RUN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _upcoming() -> list[SportsEvent]:
    try:
        response = httpx.get(
            GAMES_PAGE,
            headers={"User-Agent": USER_AGENT},
            timeout=30.0,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        print("games page unavailable", exc)
        return []
    if response.status_code != 200:
        print("games page", response.status_code)
        return []
    try:
        return parse_nba_schedule(schedule_document(page_props(response.text))).events
    except ValueError as exc:
        print("games page", exc)
        return []


if __name__ == "__main__":
    raise SystemExit(main())
