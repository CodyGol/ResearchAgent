"""Regenerate the NBA identity map and the chronological validation report.

Reads the recorded extracts only. It does not call a schedule, odds, or market API.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from services.nba.diagnostics import build_validation_report
from services.nba.identity import load_official_schedule, map_identities
from services.nba.results import load_result_file

ROOT = Path(__file__).resolve().parents[1]
HISTORICAL = ROOT / "data" / "nba" / "bref_completed_games.json"
OFFICIAL = ROOT / "data" / "nba" / "official_schedule_2025_26.json"
MAP_PATH = ROOT / "data" / "nba" / "game_identity_map.json"
REPORT_PATH = ROOT / "artifacts" / "nba" / "validation_report.json"
DOC_PATH = ROOT / "docs" / "NBA_VALIDATION.md"

ODDS_GAPS = [
    "No NBA historical moneyline is stored in this repository.",
    "The Elo replay does not read sportsbook or Kalshi prices.",
    "A fair comparison needs a devigged moneyline captured before tipoff for the same official game id.",
    "The project notes describe The Odds API historical archive as starting 2026-05-13 on a business plan. That archive was not purchased and was not called.",
    "Mapped games still have no stored pre-tip price, so the comparable set is empty.",
]


def main() -> None:
    historical = load_result_file(HISTORICAL).games
    official = load_official_schedule(OFFICIAL)
    mapping = map_identities(historical, official)
    report = build_validation_report(historical)
    linked = {link.source_key for link in mapping.links}
    by_season = Counter(game.season_start_year for game in historical)
    mapped_by_season = Counter(game.season_start_year for game in historical if game.source_key in linked)
    MAP_PATH.write_text(
        json.dumps(
            {
                "source": mapping.source,
                "retrieved_at": mapping.retrieved_at,
                "summary": mapping.model_dump(mode="json", exclude={"links"}),
                "mapped_by_season": {str(year): mapped_by_season[year] for year in sorted(by_season)},
                "historical_by_season": {str(year): by_season[year] for year in sorted(by_season)},
                "official_rejection_reasons": dict(Counter(item.reason for item in official.rejections)),
                "links": [link.model_dump(mode="json") for link in mapping.links],
            },
            indent=2,
        )
        + "\n"
    )
    payload = {
        "identity": mapping.model_dump(mode="json", exclude={"links"}),
        "mapped_by_season": {str(year): mapped_by_season[year] for year in sorted(by_season)},
        "historical_by_season": {str(year): by_season[year] for year in sorted(by_season)},
        "official_rejection_reasons": dict(Counter(item.reason for item in official.rejections)),
        "validation": report.model_dump(mode="json"),
        "odds_inventory": {"stored_nba_moneylines": 0, "comparable_games": 0, "provider_called": False, "gaps": ODDS_GAPS},
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2) + "\n")
    DOC_PATH.write_text(_markdown(payload))
    print(report.champion.model_id, "mapped", mapping.mapped, "of", mapping.historical_games)


def _period_paragraph(validation: dict[str, object]) -> str:
    scores = {item["period"]: item for item in validation["baseline"]}
    validation_score = scores["validation"]
    test_score = scores["test"]
    separated = validation_score["brier_high"] < test_score["brier_low"]
    relation = "do not overlap" if separated else "overlap"
    early = next(item for item in validation["slices"] if item["period"] == "test" and item["slice_name"] == "early_season")
    return (
        f"The 2026-27 test Brier is {test_score['brier']:.4f} and the validation Brier is {validation_score['brier']:.4f}. "
        f"Their intervals {relation}. "
        f"The test is not a thin-history sample: {test_score['games']} scored games come after a prior season. "
        f"{early['games']} of those games are still in the first 20 team-games of the new season. "
        f"Mean home probability on the test is {test_score['mean_predicted']:.3f} against an observed rate of {test_score['observed']:.3f} "
        f"({test_score['observed_low']:.3f}–{test_score['observed_high']:.3f}). "
        f"Equal strength is scored at {validation['equal_strength_home_probability']:.3f} under the baseline home-court value."
    )


def _bucket_paragraph(buckets: list[dict[str, object]]) -> str:
    def one(period: str, name: str) -> dict[str, object]:
        return next(item for item in buckets if item["period"] == period and item["bucket"] == name)

    validation_bucket = one("validation", "0.4-0.5")
    test_bucket = one("test", "0.4-0.5")
    outside = [
        item["bucket"]
        for item in buckets
        if item["period"] == "test" and item["mean_inside_interval"] is False
    ]
    outside_text = ", ".join(outside) if outside else "none"
    return (
        f"Validation bucket 0.4–0.5 has {validation_bucket['games']} games, "
        f"mean {validation_bucket['mean_predicted']:.3f}, observed {validation_bucket['observed']:.3f}, "
        f"and the mean is {'inside' if validation_bucket['mean_inside_interval'] else 'outside'} the observed interval. "
        f"The same test bucket has {test_bucket['games']} games, "
        f"mean {test_bucket['mean_predicted']:.3f}, observed {test_bucket['observed']:.3f}, "
        f"and the mean is {'inside' if test_bucket['mean_inside_interval'] else 'outside'} the observed interval. "
        f"Test buckets whose mean falls outside the observed interval: {outside_text}."
    )


def _markdown(payload: dict[str, object]) -> str:
    identity = payload["identity"]
    validation = payload["validation"]
    champion = validation["champion"]
    lines = [
        "# NBA validation",
        "",
        "This report is produced by `scripts/validate_nba_model.py` from the recorded game files. It does not call a provider.",
        "",
        f"Champion: `{champion['model_id']}`. Production constants remain `{champion['production_model']}`.",
        champion["reason"],
        "",
        "## Identity",
        "",
        "Basketball-reference keys join to official NBA game ids only when the home team, the away team, and the league date agree, and the official game code repeats those three fields. Team names are not a join key. The UTC date is not a join key. A postponed official row is not a candidate. Two official rows for the same teams and league date map nothing.",
        "",
        f"Source: `{identity['source']}`. Retrieved `{identity['retrieved_at']}`.",
        "The public schedule CDN returned HTTP 403. `stats.nba.com` scheduleleaguev2 returned no bytes before the timeout. The 2026-27 mobile schedule URL returned HTTP 403. The 2025-26 mobile schedule is the official-id source that responded. Its regular-season status codes were still `1` (scheduled), including games that had already been played, so this crosswalk is not a score confirmation.",
        "",
        "| | Games |",
        "| --- | ---: |",
        f"| Historical games | {identity['historical_games']} |",
        f"| Mapped | {identity['mapped']} |",
        f"| Unmapped | {identity['unmapped']} |",
        f"| Ambiguous | {identity['ambiguous']} |",
        f"| Rejected official rows | {identity['rejected_official_rows']} |",
        f"| Postponed official rows excluded | {identity['official_postponed_excluded']} |",
        "",
        f"Field agreement on mapped rows is {identity['field_agreement']} of {identity['mapped']}. That checks home, away, league date, and game code. It does not check scores.",
        f"Mapped rows whose source status is not final: {identity['mapped_nonfinal']}.",
        f"Mapped rows whose official UTC date differs from the league date: {identity['utc_date_differs']}. Joining those league dates to the UTC date field would miss {identity['utc_join_would_differ']}.",
        "",
        "Unmapped reasons:",
        "",
    ]
    for reason, count in sorted(identity["unmapped_reasons"].items()):
        lines.append(f"- `{reason}`: {count}")
    lines.extend(["", "Historical games by season, then mapped games by season:", ""])
    for year, count in payload["historical_by_season"].items():
        lines.append(f"- {year}: {count} historical, {payload['mapped_by_season'].get(year, 0)} mapped")
    lines.extend(["", "Rejected official rows:", ""])
    for reason, count in sorted(payload["official_rejection_reasons"].items()):
        lines.append(f"- `{reason}`: {count}")
    lines.extend(
        [
            "",
            "Rejected rows use tricodes outside the 30-team registry. They are not assigned an NBA team by name.",
            "",
            "## Elo periods",
            "",
            "Training is the first 60 percent of the 2025-26 season. Validation is the rest of that season, including the games after the regular-season schedule file ends. The 2026-27 games are the untouched test. No Elo setting and no calibration coefficient is chosen from the test.",
            "",
            f"Validation starts {validation['validation_starts']}. The test starts {validation['test_starts']}.",
            f"Scored games: train {validation['train_games']}, validation {validation['validation_games']}, test {validation['test_games']}.",
            f"Equal-strength home probability under the baseline home-court value is {validation['equal_strength_home_probability']:.4f}.",
            "",
            "| Period | Games | Brier | Brier interval | Log loss | Mean probability | Observed | Observed interval |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for score in validation["baseline"]:
        lines.append(
            "| {period} | {games} | {brier:.4f} | {low:.4f}–{high:.4f} | {loss:.4f} | {pred:.3f} | {obs:.3f} | {olow:.3f}–{ohigh:.3f} |".format(
                period=score["period"],
                games=score["games"],
                brier=score["brier"],
                low=score["brier_low"],
                high=score["brier_high"],
                loss=score["log_loss"],
                pred=score["mean_predicted"],
                obs=score["observed"],
                olow=score["observed_low"],
                ohigh=score["observed_high"],
            )
        )
    lines.extend(["", "Rating spread entering each season:", ""])
    for start in validation["season_starts"]:
        lines.append(
            f"- {start['season_start_year']}: {start['teams']} stored teams, mean {start['rating_mean']:.1f}, standard deviation {start['rating_std']:.1f}"
        )
    lines.extend(
        [
            "",
            _period_paragraph(validation),
            "",
            _bucket_paragraph(validation["buckets"]),
            "",
            "### Validation-only Elo settings",
            "",
            "Each row changes one baseline setting. A row can beat the baseline only when it scores the same validation games and improves both Brier score and log loss. None of these rows is applied to the test. Sending more than the single precommitted calibration to the test would use that period for selection.",
            "",
            "| Setting | Games | Brier | Log loss | Beats baseline |",
            "| --- | ---: | ---: | ---: | --- |",
        ]
    )
    for item in validation["variants"]:
        lines.append(
            f"| {item['name']} | {item['games']} | {item['brier']:.4f} | {item['log_loss']:.4f} | {item['beats_baseline']} |"
        )
    lines.extend(["", "### Calibration", "", "| Method | Attempted | Validation Brier | Validation log loss | Beats baseline | Sent to test |", "| --- | --- | ---: | ---: | --- | --- |"])
    for item in validation["calibration"]:
        if item["validation"] is None:
            lines.append(f"| {item['method']} | {item['attempted']} |  |  | {item['beats_baseline']} | {item['sent_to_test']} |")
        else:
            lines.append(
                "| {method} | {attempted} | {brier:.4f} | {loss:.4f} | {beats} | {sent} |".format(
                    method=item["method"],
                    attempted=item["attempted"],
                    brier=item["validation"]["brier"],
                    loss=item["validation"]["log_loss"],
                    beats=item["beats_baseline"],
                    sent=item["sent_to_test"],
                )
            )
    confirmation = validation["test_confirmation"]
    if confirmation is not None:
        lines.extend(
            [
                "",
                f"Untouched test for `{confirmation['method']}`: Brier {confirmation['brier']:.4f}, log loss {confirmation['log_loss']:.4f}, {confirmation['games']} games.",
                "Raw Elo on that same test is the test row in the period table. The calibration is retained only when both test numbers are lower.",
            ]
        )
    lines.extend(["", "### Test probability buckets", "", "| Bucket | Games | Mean probability | Observed | Error | Observed interval | Mean inside interval |", "| --- | ---: | ---: | ---: | ---: | ---: | --- |"])
    for bucket in validation["buckets"]:
        if bucket["period"] != "test":
            continue
        lines.append(
            "| {bucket} | {games} | {pred:.3f} | {obs:.3f} | {err:.3f} | {low:.3f}–{high:.3f} | {inside} |".format(
                bucket=bucket["bucket"],
                games=bucket["games"],
                pred=bucket["mean_predicted"],
                obs=bucket["observed"],
                err=bucket["calibration_error"],
                low=bucket["observed_low"],
                high=bucket["observed_high"],
                inside=bucket["mean_inside_interval"],
            )
        )
    lines.extend(["", "### Robustness slices", "", "These slices describe the baseline. They were not used to pick a model.", "", "| Period | Slice | Games | Brier | Mean probability | Observed | Observed interval |", "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
    for item in validation["slices"]:
        if item["slice_name"][0].isdigit():
            continue
        lines.append(
            "| {period} | {name} | {games} | {brier:.4f} | {pred:.3f} | {obs:.3f} | {low:.3f}–{high:.3f} |".format(
                period=item["period"],
                name=item["slice_name"],
                games=item["games"],
                brier=item["brier"],
                pred=item["mean_predicted"],
                obs=item["observed"],
                low=item["observed_low"],
                high=item["observed_high"],
            )
        )
    lines.extend(["", "Findings:", ""])
    for finding in validation["findings"]:
        lines.append(f"- {finding}")
    lines.extend(["", "## Market benchmark", ""])
    for gap in payload["odds_inventory"]["gaps"]:
        lines.append(f"- {gap}")
    lines.extend(
        [
            "",
            "The comparison record keeps `home_model_probability` separate from `home_no_vig_probability`. A row is comparable only when the game has an official id and the quote was captured before tipoff. No such quote is stored. There is no measured advantage over sportsbooks.",
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    main()
