"""Regenerate the NBA prospective data-quality report from the append-only logs.

uv run python scripts/report_nba_data_quality.py
uv run python scripts/report_nba_data_quality.py --finals path/to/schedule.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from services.nba.prospective import AppendLog, CollectionRun, LedgerRun, ProspectiveObservation
from services.nba.reliability import alerts, reconcile
from services.nba.results import finals_from_league_schedule

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "data" / "nba" / "prospective" / "observations.jsonl"
RUN_PATH = ROOT / "data" / "nba" / "prospective" / "runs.jsonl"
DOC_PATH = ROOT / "docs" / "NBA_DATA_QUALITY.md"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--finals", type=Path, default=None)
    args = parser.parse_args()
    observations = AppendLog(LOG_PATH).observations()
    runs = _runs()
    if args.finals is not None:
        document = json.loads(args.finals.read_text())
        finals = finals_from_league_schedule(document).games
        log = AppendLog(LOG_PATH)
        for row in reconcile([], observations, finals, datetime.now(timezone.utc)):
            log.append(row)
        observations = log.observations()
    DOC_PATH.write_text(_document(observations, runs))
    print("games", len({row.official_game_id for row in observations}), "runs", len(runs))


def _runs() -> list[CollectionRun]:
    if not RUN_PATH.exists():
        return []
    return [LedgerRun.model_validate_json(line) for line in RUN_PATH.read_text().splitlines() if line.strip()]


def _document(observations: list[ProspectiveObservation], runs: list[CollectionRun]) -> str:
    now = datetime.now(timezone.utc)
    games = {row.official_game_id for row in observations}
    statuses = Counter(row.status for row in observations)
    kinds = Counter(row.kind for row in observations)
    books = sorted({row.bookmaker for row in observations if row.kind == "sportsbook" and row.bookmaker})
    valid_books = sum(row.kind == "sportsbook" and row.status == "valid" for row in observations)
    valid_kalshi = sum(row.kind == "kalshi" and row.status == "valid" for row in observations)
    comparisons = len(
        {row.official_game_id for row in observations if row.kind == "consensus" and row.comparable}
        & {row.official_game_id for row in observations if row.kind == "model" and row.comparable}
    )
    finals = {row.official_game_id for row in observations if row.kind == "outcome" and row.status == "final"}
    missing_model = sorted({row.official_game_id for row in observations if row.status == "model_missing"})
    missing_final = sorted(games - finals)
    credits = sum(run.credits_last or 0 for run in runs)
    requests = sum(run.requests_made for run in runs)
    successes = sum(run.http_status == 200 for run in runs)
    skips = [run for run in runs if run.requests_made == 0]
    found = alerts([], observations, runs, now)
    lines = [
        "# NBA prospective data quality",
        "",
        "Champion remains `nba-elo-v1`. This report does not recompute the locked 2026-27 test and does not call a provider.",
        "",
        "Regenerate it with:",
        "",
        "```",
        "uv run python scripts/report_nba_data_quality.py",
        "```",
        "",
        "Append official finals from the NBA.com games page without editing pregame rows:",
        "",
        "```",
        "uv run python scripts/reconcile_nba_outcomes.py",
        "```",
        "",
        "A saved league-schedule document can be reconciled the same way:",
        "",
        "```",
        "uv run python scripts/report_nba_data_quality.py --finals path/to/official_finals.json",
        "```",
        "",
        "## Workflow",
        "",
        "The collector is `uv run python scripts/collect_nba_prospective.py`. It reads the NBA.com games page, then decides whether any official game is inside the 20-to-10-minute window before tip. Games in that window share one current US moneyline request. The historical endpoint is refused.",
        "",
        "A run outside the window appends a skip row and does not call the odds provider. A 401, 403, or 429 stops the cluster. A transport failure or a 5xx response may be retried twice in that same run. Quota remaining below 1 credit skips the request. A game that already has an in-window sportsbook row is not requested again.",
        "",
        "Cloud Scheduler and GitHub Actions are not used. A local launch agent is described in `docs/NBA_COLLECTION_OPERATIONS.md`. That document is the record of whether the agent is loaded. Game coverage and official finals are in `docs/NBA_GAME_LIFECYCLE.md`.",
        "",
        "Final scores are a new `outcome` row keyed by the official game id. Repeating the command with the same score is a duplicate. Postponed, canceled, suspended, unresolved, and conflicting results are separate statuses. Pregame probabilities and prices stay on their original rows.",
        "",
        "## Current log",
        "",
        f"Official games with at least one stored row: {len(games)}.",
        f"Collection runs: {len(runs)}. Provider requests: {requests}. HTTP 200 responses: {successes}. Credits consumed (`x-requests-last` sum): {credits}. Historical calls: {sum(run.historical_endpoint_called for run in runs)}.",
        f"Skipped runs: {len(skips)}.",
        f"Model rows: {kinds.get('model', 0)}. Valid in-window sportsbook rows: {valid_books}. Valid in-window Kalshi rows: {valid_kalshi}. Matched pregame comparisons: {comparisons}.",
        f"Final outcomes stored: {len(finals)}. Games without a final outcome row: {len(missing_final)}.",
        f"Games missing an Elo prediction: {', '.join(missing_model) if missing_model else 'none'}.",
        f"Bookmakers stored: {', '.join(books) if books else 'none'}.",
        "",
        "Observation statuses:",
        "",
    ]
    for status, count in sorted(statuses.items()):
        lines.append(f"- `{status}`: {count}")
    if not statuses:
        lines.append("- none")
    lines.extend(["", "Alerts from the current log:", ""])
    if found:
        for item in found[:40]:
            lines.append(f"- `{item}`")
        if len(found) > 40:
            lines.append(f"- {len(found) - 40} more")
    else:
        lines.append("- none")
    lines.extend(
        [
            "",
            "## Remaining risks",
            "",
            "- The NBA.com games page is the identity source because the league CDN schedule returns HTTP 403. A page change can stop identity before any odds call.",
            "- The odds commence time has been 10 minutes after `gameTimeUtc`. The join requires both teams and exactly one event inside that gap. A second event is rejected rather than guessed.",
            "- A local launch agent runs every five minutes while the Mac is awake. It does not replay ticks missed during sleep. One collected cluster does not make automatic collection reliable.",
            "- Kalshi contracts that do not name both teams are stored as unmatched. They are not turned into sportsbook probabilities.",
            "- Official finals come from the NBA.com games page and are matched by official game id. A passed tipoff is not treated as a final score.",
            "- The free-plan quota is finite. The collector will not start a request when the last recorded remaining balance is below 1.",
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    main()
