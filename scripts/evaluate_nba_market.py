"""Write the home-court study and the sportsbook comparison gap.

Reads the recorded game files. It does not call an odds or market API, and it
does not rewrite the locked 2026-27 validation report.
"""

from __future__ import annotations

import json
from pathlib import Path

from services.nba.home_court import study_home_court
from services.nba.identity import load_official_schedule, map_identities
from services.nba.market_compare import evaluate_records, odds_gap
from services.nba.results import load_result_file

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "artifacts" / "nba" / "market_comparison.json"
DOC_PATH = ROOT / "docs" / "NBA_MARKET_COMPARISON.md"


def main() -> None:
    historical = load_result_file(ROOT / "data" / "nba" / "bref_completed_games.json").games
    mapping = map_identities(historical, load_official_schedule(ROOT / "data" / "nba" / "official_schedule_2025_26.json"))
    linked = {link.source_key for link in mapping.links}
    mapped = [game for game in historical if game.source_key in linked]
    gap = odds_gap(mapped_games=mapped, unmapped_games=mapping.unmapped, stored_nba_moneylines=0)
    study = study_home_court(historical)
    evaluation = evaluate_records([], calculation_fixture=False)
    payload = {
        "champion": "nba-elo-v1",
        "locked_test_recomputed": False,
        "home_court": study.model_dump(mode="json"),
        "odds_gap": gap.model_dump(mode="json"),
        "evaluation": evaluation.model_dump(mode="json"),
        "records": [],
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2) + "\n")
    DOC_PATH.write_text(_markdown(payload))
    print(study.promoted_version, gap.comparable_games, evaluation.status)


def _markdown(payload: dict[str, object]) -> str:
    study = payload["home_court"]
    gap = payload["odds_gap"]
    evaluation = payload["evaluation"]
    lines = [
        "# NBA market comparison",
        "",
        "Champion remains `nba-elo-v1`. The locked 2026-27 test was not recomputed. No home-court change was promoted.",
        "",
        "## Home-court study",
        "",
        "Settings were scored on the validation portion of 2025-26 only. A setting is promoted only after a later forward window that is not the locked test. That window does not exist yet.",
        "",
        f"Equal-strength home probability at 100 Elo points: {study['equal_strength_home_probability']:.4f}.",
        f"Training mean probability {study['train_mean_predicted']:.3f}, observed {study['train_observed']:.3f}.",
        "",
        "| Version | Home points | Games | Brier | Log loss | Mean probability | Observed | Beats baseline | Promoted |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for item in study["settings"]:
        lines.append(
            f"| {item['version']} | {item['home_points']} | {item['games']} | {item['brier']:.4f} | {item['log_loss']:.4f} | {item['mean_predicted']:.3f} | {item['observed']:.3f} | {item['beats_baseline_on_validation']} | {item['promoted']} |"
        )
    lines.extend(["", "Rating difference is home rating minus away rating, before the home-court term is added.", "", "| Band | Games | Mean rating difference | Mean probability | Observed |", "| --- | ---: | ---: | ---: | ---: |"])
    for band in study["rating_bands"]:
        lines.append(
            f"| {band['band']} | {band['games']} | {band['mean_rating_diff']:.1f} | {band['mean_predicted']:.3f} | {band['observed']:.3f} |"
        )
    pattern = study["team_pattern"]
    lines.extend(
        [
            "",
            f"Teams with at least {pattern['minimum_games']} validation home games: {pattern['teams']}. Overpredicted: {pattern['overpredicted']}. Underpredicted: {pattern['underpredicted']}.",
            "",
            "Findings:",
            "",
        ]
    )
    for finding in study["findings"]:
        lines.append(f"- {finding}")
    lines.extend(
        [
            "",
            "## Historical sportsbook prices",
            "",
            "No historical NBA moneyline was downloaded. The comparison file contains zero records.",
            "",
            f"Mapped games that could receive an official id: {gap['mapped_games']}. Unmapped games excluded: {gap['unmapped_games_excluded']}.",
            f"Distinct 5-minute tip buckets among mapped games: {gap['distinct_tip_buckets']}.",
            f"Documented cost for one US h2h snapshot is 10 credits, so that bucket count is about {gap['estimated_credits_one_region_h2h']} credits. Provider called: {gap['provider_called']}.",
            "",
            f"Request shape, without a key: `{gap['historical_path']}`.",
            "",
        ]
    )
    for finding in gap["findings"]:
        lines.append(f"- {finding}")
    lines.extend(
        [
            "",
            "A stored comparison requires the official game id, a prediction timestamp before tipoff, `nba-elo-v1` home and away probabilities, both moneyline sides, a capture time at or before that prediction, the bookmaker, the proportional no-vig price, and the source. The consensus is the mean of those no-vig home probabilities. The best price is the highest decimal odds on the home side. Closing prices after the prediction cutoff are rejected.",
            "",
            f"Evaluation status: `{evaluation['status']}`. Games: {evaluation['games']}. Elo incremental value is not measured.",
            "",
            "## Disagreement and Kalshi",
            "",
            "There are no model-minus-market segments because there are no comparable games. Outcome frequency would not be a profit even if those segments existed.",
            "",
            "A Kalshi entry needs an executable ask, the size at that ask, a fee, and a slippage amount, plus the independent probability if expected value is required. Those fee and slippage values are not in the order-book snapshot. No order is produced.",
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    main()
