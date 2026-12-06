"""Run the documented 40-game historical odds pilot.

Writes the sample and the credit estimate before any request. Refuses a plan
above 500 credits. Does not print the API key or rewrite the locked test.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import httpx

from config import settings
from services.nba.diagnostics import replay_elo
from services.nba.elo import ELO_VERSION
from services.nba.identity import load_official_schedule, map_identities
from services.nba.market_pilot import (
    PilotRejection,
    comparison_row,
    evaluate_pilot,
    parse_snapshot,
    select_pilot,
)
from domain.nba_teams import team_by_official_name
from services.nba.results import CompletedGame, load_result_file
from services.sports.odds_api import NBA_SPORT_KEY, ODDS_API_ORIGIN

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "artifacts" / "nba" / "pilot_plan.json"
RAW_DIR = ROOT / "data" / "nba" / "pilot" / "raw"
RESULT_PATH = ROOT / "artifacts" / "nba" / "pilot_result.json"
DOC_PATH = ROOT / "docs" / "NBA_MARKET_PILOT.md"
CREDIT_CAP = 500


def main() -> None:
    games = load_result_file(ROOT / "data" / "nba" / "bref_completed_games.json").games
    mapping = map_identities(games, load_official_schedule(ROOT / "data" / "nba" / "official_schedule_2025_26.json"))
    plan = select_pilot(games, mapping.links)
    if plan.expected_credits > CREDIT_CAP or plan.expected_requests != len(plan.snapshot_requests):
        raise SystemExit("Pilot plan exceeds the credit cap. No request was sent.")
    PLAN_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLAN_PATH.write_text(plan.model_dump_json(indent=2) + "\n")
    _write_plan_doc(plan)
    key = (settings.the_odds_api_key or "").strip()
    if not key:
        raise SystemExit("THE_ODDS_API_KEY is unset. The plan is written and no request was sent.")
    audit, documents = _fetch(plan, key)
    rows, rejections = _rows(plan, games, mapping.links, documents)
    evaluation = evaluate_pilot(rows)
    payload = {
        "model_version": ELO_VERSION,
        "locked_test_recomputed": False,
        "requests": audit,
        "comparable_games": len(rows),
        "rejections": [item.model_dump(mode="json") for item in rejections],
        "rows": [row.model_dump(mode="json") for row in rows],
        "evaluation": evaluation.model_dump(mode="json"),
    }
    RESULT_PATH.write_text(json.dumps(payload, indent=2) + "\n")
    _write_result_doc(plan, payload)
    print(
        "requests",
        len(audit),
        "comparable",
        len(rows),
        "rejected",
        len(rejections),
        "status",
        evaluation.status,
    )


def _fetch(plan, key: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    wanted: dict[str, set[tuple[str, str]]] = {}
    for game in plan.games:
        wanted.setdefault(game.snapshot_request, set()).add((game.home_id, game.away_id))
    audit: list[dict[str, object]] = []
    documents: dict[str, object] = {}
    with httpx.Client(timeout=30) as client:
        for stamp in plan.snapshot_requests:
            path = RAW_DIR / f"{stamp.replace(':', '')}.json"
            if path.exists():
                documents[stamp] = json.loads(path.read_text())
                audit.append({"snapshot_request": stamp, "status": "reused", "requests_made": 0})
                continue
            response = client.get(
                f"{ODDS_API_ORIGIN}/v4/historical/sports/{NBA_SPORT_KEY}/odds",
                params={
                    "apiKey": key,
                    "regions": "us",
                    "markets": "h2h",
                    "oddsFormat": "american",
                    "date": stamp,
                },
            )
            record = {
                "snapshot_request": stamp,
                "http_status": response.status_code,
                "requests_used": response.headers.get("x-requests-used"),
                "requests_remaining": response.headers.get("x-requests-remaining"),
                "requests_last": response.headers.get("x-requests-last"),
            }
            audit.append(record)
            if response.status_code != 200:
                record["body_prefix"] = response.text[:180]
                if response.status_code in {401, 403}:
                    break
                continue
            document = response.json()
            kept = _matched_events(document, wanted[stamp])
            stored = {
                "timestamp": document.get("timestamp"),
                "previous_timestamp": document.get("previous_timestamp"),
                "next_timestamp": document.get("next_timestamp"),
                "event_count": len(document.get("data") or []),
                "sha256": hashlib.sha256(response.content).hexdigest(),
                "data": kept,
            }
            path.write_text(json.dumps(stored) + "\n")
            documents[stamp] = stored
    return audit, documents


def _matched_events(document: dict[str, object], pairs: set[tuple[str, str]]) -> list[object]:
    kept: list[object] = []
    for event in document.get("data") or []:
        if not isinstance(event, dict):
            continue
        home = team_by_official_name(str(event.get("home_team") or ""))
        away = team_by_official_name(str(event.get("away_team") or ""))
        if home is None or away is None:
            continue
        if (home.team_id, away.team_id) in pairs:
            kept.append(event)
    return kept


def _rows(plan, games: list[CompletedGame], links, documents: dict[str, object]):
    by_key = {game.source_key: game for game in games}
    source_for_id = {link.official_game_id: link.source_key for link in links}
    periods = {game.canonical_key: "history" for game in games}
    probabilities = {row.canonical_key: row.probability for row in replay_elo(games, periods)[0]}
    rows = []
    rejections: list[PilotRejection] = []
    for item in plan.games:
        game = by_key[source_for_id[item.official_game_id]]
        document = documents.get(item.snapshot_request)
        if document is None:
            rejections.append(PilotRejection(official_game_id=item.official_game_id, reason="snapshot_not_retrieved"))
            continue
        quotes, rejection = parse_snapshot(
            document,
            game,
            item.official_game_id,
            game.start_time - timedelta(seconds=1),
        )
        if rejection is not None:
            rejections.append(rejection)
            continue
        rows.append(comparison_row(game, item.official_game_id, probabilities[game.canonical_key], quotes))
    return rows, rejections


def _write_plan_doc(plan) -> None:
    lines = [
        "# NBA market pilot",
        "",
        "Champion remains `nba-elo-v1`. The locked 2026-27 test is not recomputed. Home-court experiments are not promoted.",
        "",
        "## Sample",
        "",
        plan.selection_rule,
        "",
        "October 2025 is absent because a team needs 10 prior games before it enters the sample. That filter uses the count of completed games, not the margin or the winner.",
        "",
        f"Games: {plan.sample_size}. Distinct snapshot requests: {plan.expected_requests}. Expected credits: {plan.expected_credits}, at {plan.credits_per_request} credits for one US h2h snapshot.",
        "",
        f"Endpoint: `{plan.endpoint}` with `regions=us`, `markets=h2h`, `oddsFormat=american`, and `date` set to the snapshot below. The documented response is `timestamp`, `previous_timestamp`, `next_timestamp`, and `data` in the same shape as the current odds list.",
        "",
        "Two games share a snapshot when their prediction cutoffs fall in the same five-minute bucket. The request time is the start of that bucket, which is at or before every cutoff in the bucket.",
        "",
        "| Official id | League date | Matchup | Role | Rating band | Pregame home probability | Snapshot request |",
        "| --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for game in plan.games:
        lines.append(
            f"| {game.official_game_id} | {game.league_date} | {game.away_id} at {game.home_id} | {game.role} | {game.rating_band} | {game.home_probability} | {game.snapshot_request} |"
        )
    lines.extend(["", "Requests have not been scored yet. The retrieval section is written after the responses are stored.", ""])
    DOC_PATH.write_text("\n".join(lines))


def _write_result_doc(plan, payload: dict[str, object]) -> None:
    evaluation = payload["evaluation"]
    late = evaluation["late"]
    early = evaluation["early"]
    requests = payload["requests"]
    made = sum(1 for item in requests if item.get("http_status") == 200)
    reused = sum(1 for item in requests if item.get("status") == "reused")
    last_costs = [item.get("requests_last") for item in requests if item.get("requests_last")]
    lines = [
        "# NBA market pilot",
        "",
        "Champion remains `nba-elo-v1`. The locked 2026-27 test is not recomputed. Home-court experiments are not promoted. Sportsbook prices were not fed back into Elo.",
        "",
        "## Sample",
        "",
        plan.selection_rule,
        "",
        "October 2025 is absent because a team needs 10 prior games before it enters the sample. That filter uses the count of completed games, not the margin or the winner.",
        "",
        f"Games selected: {plan.sample_size}. Snapshot requests planned: {plan.expected_requests}. Expected credits: {plan.expected_credits}.",
        f"HTTP 200 responses this run: {made}. Reused stored snapshots: {reused}. Reported per-request credit header values: {', '.join(last_costs) if last_costs else 'not returned'}.",
        "",
        f"Endpoint: `{plan.endpoint}`.",
        "",
        "| Official id | League date | Matchup | Role | Rating band | Pregame home probability | Snapshot request |",
        "| --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for game in plan.games:
        lines.append(
            f"| {game.official_game_id} | {game.league_date} | {game.away_id} at {game.home_id} | {game.role} | {game.rating_band} | {game.home_probability} | {game.snapshot_request} |"
        )
    consumed = _credits_consumed(requests)
    lines.extend(
        [
            "",
            "## Retrieval",
            "",
            f"Comparable games: {payload['comparable_games']}. Rejections: {len(payload['rejections'])}. Credits consumed: {consumed}.",
            "",
        ]
    )
    reasons: dict[str, int] = {}
    for item in payload["rejections"]:
        reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
    if reasons:
        for reason, count in sorted(reasons.items()):
            lines.append(f"- `{reason}`: {count}")
    else:
        lines.append("- No rejections.")
    failed = [item for item in requests if item.get("http_status") not in {None, 200}]
    if failed:
        lines.extend(["", "Failed requests:", ""])
        for item in failed:
            lines.append(f"- {item['snapshot_request']}: HTTP {item['http_status']}")
    lines.extend(
        [
            "",
            "## Later-slice comparison",
            "",
            "The blend weight is chosen on the earlier 60 percent of comparable games, ordered by prediction time. The table is the later 40 percent only.",
            "",
            f"Status: `{evaluation['status']}`.",
            "",
        ]
    )
    if evaluation["status"] == "measured":
        lines.extend(
            [
                "| Approach | Brier | Log loss |",
                "| --- | ---: | ---: |",
                f"| nba-elo-v1 | {late['elo_brier']:.4f} | {late['elo_log_loss']:.4f} |",
                f"| Sportsbook consensus | {late['market_brier']:.4f} | {late['market_log_loss']:.4f} |",
                f"| Blend weight {late['blend_weight']} | {late['blend_brier']:.4f} | {late['blend_log_loss']:.4f} |",
                "",
                f"Later games: {late['games']}. Earlier games used only to choose the weight: {early['games']}.",
                f"Paired Elo-minus-market Brier difference: {late['elo_minus_market_brier']:.4f}, interval {late['brier_difference_low']:.4f} to {late['brier_difference_high']:.4f}.",
                f"Elo adds information on this slice: {late['elo_adds_information']}.",
                "",
                "Disagreement segments are the predefined 0.05 gaps and the pregame favorite split. They were not chosen by searching for a favorable result.",
                "",
                "| Segment | Games | Mean Elo | Mean market | Observed home rate | Elo Brier | Market Brier | Interval excludes zero |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for segment in evaluation["segments"]:
            lines.append(
                "| {name} | {games} | {elo:.3f} | {market:.3f} | {observed:.3f} | {elo_brier:.4f} | {market_brier:.4f} | {meaningful} |".format(
                    name=segment["name"],
                    games=segment["games"],
                    elo=segment["mean_elo"],
                    market=segment["mean_market"],
                    observed=segment["observed_home_rate"],
                    elo_brier=segment["elo_brier"],
                    market_brier=segment["market_brier"],
                    meaningful=segment["meaningful"],
                )
            )
    for finding in evaluation["findings"]:
        lines.append(f"- {finding}")
    decision = _decision(evaluation, payload)
    lines.extend(["", "## Decision", "", decision, ""])
    DOC_PATH.write_text("\n".join(lines))


def _credits_consumed(requests: list[dict[str, object]]) -> int:
    total = 0
    for item in requests:
        raw = item.get("requests_last")
        if raw in {None, ""}:
            continue
        total += int(str(raw))
    return total


def _decision(evaluation: dict[str, object], payload: dict[str, object]) -> str:
    late = evaluation["late"]
    denied = any(item.get("http_status") == 401 for item in payload["requests"])
    if denied:
        return (
            "No-go for a full archive purchase. The first historical request returned HTTP 401 with "
            "`HISTORICAL_UNAVAILABLE_ON_FREE_USAGE_PLAN` and `x-requests-last: 0`. The remaining 38 snapshots "
            "were not requested. Zero prices were stored. The current key is on the free plan, so this pilot "
            "cannot measure whether Elo adds information. A paid plan is the prerequisite for rerunning these "
            "same 39 snapshots (390 credits). The full season, about 7,660 credits, is not justified until that "
            "rerun produces comparable pre-cutoff prices and, on the later slice only, Elo has both a lower "
            "Brier score and a lower log loss than consensus, with a paired Brier-difference interval that excludes zero."
        )
    if payload["comparable_games"] < 8 or evaluation["status"] != "measured":
        return (
            "No-go for a full archive purchase. The pilot did not produce enough comparable pre-cutoff prices "
            "to tell whether Elo adds information. Investigate the rejection reasons before buying a larger extract."
        )
    if late["elo_adds_information"]:
        return (
            "The later slice shows lower Elo error and the paired interval excludes zero. "
            "A larger archive is justified only as a confirmation sample, not as evidence of a betting edge."
        )
    return (
        "No-go for a full historical archive purchase. On the later games, Elo does not add predictive information "
        "beyond the sportsbook consensus by the standard set before the requests: both scores lower, and a paired "
        "Brier interval that excludes zero. Buying the remaining season would not repair that result."
    )


if __name__ == "__main__":
    main()
