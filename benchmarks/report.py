"""Benchmark report serialization and human-readable summaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from benchmarks.schema import BenchmarkReport


def save_report_json(report: BenchmarkReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")


def load_report_json(path: Path) -> BenchmarkReport:
    data = json.loads(path.read_text(encoding="utf-8"))
    return BenchmarkReport.model_validate(data)


def format_summary_markdown(report: BenchmarkReport) -> str:
    meta = report.meta
    agg = report.aggregates or {}
    quality = agg.get("quality") or {}
    perf = agg.get("performance") or {}
    coverage = agg.get("coverage") or {}

    lines = [
        f"# ResearchAgent {meta.label}",
        "",
        f"- Timestamp (UTC): {meta.timestamp_utc}",
        f"- Git commit: {meta.git_commit or 'unavailable'}",
        f"- Model: {meta.model_name or 'unavailable'}",
        f"- Tiers: {', '.join(meta.tiers) or 'n/a'}",
        f"- Cases: {coverage.get('total_cases', len(report.cases))}",
        f"- Hard gates: {quality.get('hard_cases_passed', 0)}/{quality.get('hard_cases_total', 0)}",
        f"- Verdict: {report.verdict}",
        "",
        "## Coverage",
        "",
    ]
    by_cat = coverage.get("by_category") or {}
    for cat, count in sorted(by_cat.items()):
        lines.append(f"- {cat}: {count}")

    lines.extend(["", "## Quality (derived only)", ""])

    def pct(key: str) -> str:
        val = quality.get(key)
        if val is None:
            return "unavailable"
        return f"{val * 100:.1f}%"

    lines.extend([
        f"- Evidence integrity:          {pct('evidence_integrity_pass_rate')}",
        f"- Decision Brief lineage:      {pct('decision_brief_lineage_pass_rate')}",
        f"- Required relations:          {pct('required_relation_types_pass_rate')}",
        f"- Decision-status agreement:   {pct('decision_status_agreement_rate')}",
        f"- Recommendation agreement:    {pct('recommendation_agreement_rate')}",
        f"- Knowledge-state agreement:   {pct('knowledge_state_agreement_rate')}",
        f"- Unsupported material claims: {quality.get('unsupported_material_claims_total', 'unavailable')}",
        f"- Abstention hard fails:       {quality.get('abstention_hard_fail_count', 'unavailable')}",
        "",
        "## Performance",
        "",
        f"- Cases with wall time:        {perf.get('case_count_with_wall', 0)}",
        f"- P50 wall:                    {_fmt_s(perf.get('p50_wall_s'))}",
        f"- P95 wall:                    {_fmt_s(perf.get('p95_wall_s'))}",
        f"- Mean wall:                   {_fmt_s(perf.get('mean_wall_s'))}",
        f"- 2-option mean wall:          {_fmt_s(perf.get('two_option_mean_wall_s'))}",
        f"- 2-option Opt1 seed wall:     {_fmt_s(perf.get('two_option_seed_wall_s'))}",
        f"- Opt1 seed claim extract:     {_fmt_s(perf.get('two_option_seed_claim_extractor_s'))}",
        f"- Opt1 seed verification:      {_fmt_s(perf.get('two_option_seed_verification_s'))}",
        f"- Mean claim extraction:       {_fmt_s(perf.get('mean_claim_extractor_s'))}",
        f"- Mean verification:           {_fmt_s(perf.get('mean_verification_s'))}",
        f"- Average cost/run:            unavailable (not instrumented in cost_metrics)",
        f"- Token usage:                 unavailable (not instrumented in cost_metrics)",
        "",
    ])

    if meta.notes:
        lines.append("## Notes")
        lines.append("")
        for note in meta.notes:
            lines.append(f"- {note}")
        lines.append("")

    failed = [c for c in report.cases if not c.skipped and not c.hard_passed]
    if failed:
        lines.append("## Hard failures")
        lines.append("")
        for c in failed:
            bad = [g for g in c.gates if g.severity == "hard" and not g.passed]
            detail = "; ".join(f"{g.name}: {g.detail}" for g in bad) or "unknown"
            lines.append(f"- {c.case.id}: {detail}")
        lines.append("")

    return "\n".join(lines)


def _fmt_s(value: Any) -> str:
    if value is None:
        return "unavailable"
    return f"{float(value):.2f}s"


def save_summary_markdown(report: BenchmarkReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_summary_markdown(report), encoding="utf-8")
