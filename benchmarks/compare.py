"""Baseline vs current comparison and quality-gate policy."""

from __future__ import annotations

from typing import Any

from benchmarks.schema import BenchmarkReport, CaseResult


# Tolerances for soft aggregate comparisons (documented contract).
QUALITY_TOLERANCES = {
    # Hard metrics: any regression fails.
    "evidence_integrity_pass_rate": 0.0,
    "unsupported_material_claims_total": 0.0,
    "abstention_hard_fail_count": 0.0,
    "decision_brief_lineage_pass_rate": 0.0,
    "required_relation_types_pass_rate": 0.0,
    # Soft agreement: allow tiny flakiness on live web (absolute rate delta).
    "decision_status_agreement_rate": 0.05,
    "recommendation_agreement_rate": 0.10,
    "knowledge_state_agreement_rate": 0.10,
}

# Performance deltas are informational unless quality fails.
# A PASS verdict requires quality gates; latency improvement alone is insufficient.
PERFORMANCE_INFO_ONLY = True


def _gate_rates(cases: list[CaseResult]) -> dict[str, Any]:
    hard_names = {
        "evidence_integrity",
        "evidence_provenance",
        "claim_provenance",
        "unsupported_material_claims",
        "required_relation_types",
        "abstention_agreement",
        "decision_brief_lineage",
    }
    soft_names = {
        "decision_status_agreement",
        "recommendation_agreement",
        "knowledge_state_agreement",
    }

    totals: dict[str, list[bool]] = {n: [] for n in hard_names | soft_names}
    unsupported_total = 0
    abstention_hard_fails = 0

    for case in cases:
        if case.skipped:
            continue
        for gate in case.gates:
            if gate.name in totals and gate.available:
                totals[gate.name].append(gate.passed)
            if gate.name == "unsupported_material_claims" and gate.detail.startswith("unsupported="):
                try:
                    unsupported_total += int(gate.detail.split("unsupported=")[1].split()[0])
                except (IndexError, ValueError):
                    pass
            if gate.name == "abstention_agreement" and gate.severity == "hard" and not gate.passed:
                abstention_hard_fails += 1

    def rate(name: str) -> float | None:
        vals = totals.get(name) or []
        if not vals:
            return None
        return round(sum(1 for v in vals if v) / len(vals), 4)

    return {
        "evidence_integrity_pass_rate": rate("evidence_integrity"),
        "decision_brief_lineage_pass_rate": rate("decision_brief_lineage"),
        "required_relation_types_pass_rate": rate("required_relation_types"),
        "decision_status_agreement_rate": rate("decision_status_agreement"),
        "recommendation_agreement_rate": rate("recommendation_agreement"),
        "knowledge_state_agreement_rate": rate("knowledge_state_agreement"),
        "unsupported_material_claims_total": unsupported_total,
        "abstention_hard_fail_count": abstention_hard_fails,
        "hard_cases_passed": sum(1 for c in cases if not c.skipped and c.hard_passed),
        "hard_cases_total": sum(1 for c in cases if not c.skipped),
    }


def _perf_summary(cases: list[CaseResult]) -> dict[str, Any]:
    walls = [c.metrics.wall_time_seconds for c in cases if c.metrics.wall_time_seconds is not None]
    walls_sorted = sorted(walls)

    def percentile(vals: list[float], p: float) -> float | None:
        if not vals:
            return None
        if len(vals) == 1:
            return vals[0]
        idx = int(round((len(vals) - 1) * p))
        return vals[idx]

    claim_ext = [
        c.metrics.stage_latencies_s.get("claim_extractor")
        for c in cases
        if c.metrics.stage_latencies_s.get("claim_extractor") is not None
    ]
    verify = [
        c.metrics.stage_latencies_s.get("claim_verifier")
        for c in cases
        if c.metrics.stage_latencies_s.get("claim_verifier") is not None
    ]
    two_opt = [
        c.metrics.wall_time_seconds
        for c in cases
        if c.case.category.value == "two_option_decision"
        and c.metrics.wall_time_seconds is not None
    ]

    return {
        "case_count_with_wall": len(walls),
        "p50_wall_s": percentile(walls_sorted, 0.5),
        "p95_wall_s": percentile(walls_sorted, 0.95),
        "mean_wall_s": round(sum(walls) / len(walls), 3) if walls else None,
        "mean_claim_extractor_s": round(sum(claim_ext) / len(claim_ext), 3) if claim_ext else None,
        "mean_verification_s": round(sum(verify) / len(verify), 3) if verify else None,
        "two_option_mean_wall_s": round(sum(two_opt) / len(two_opt), 3) if two_opt else None,
        "cost_available": False,
        "token_usage_available": False,
    }


def build_aggregates(cases: list[CaseResult]) -> dict[str, Any]:
    by_category: dict[str, int] = {}
    by_tier: dict[str, int] = {}
    for c in cases:
        by_category[c.case.category.value] = by_category.get(c.case.category.value, 0) + 1
        by_tier[c.case.tier.value] = by_tier.get(c.case.tier.value, 0) + 1

    quality = _gate_rates(cases)
    perf = _perf_summary(cases)
    return {
        "coverage": {"by_category": by_category, "by_tier": by_tier, "total_cases": len(cases)},
        "quality": quality,
        "performance": perf,
    }


def apply_quality_verdict(report: BenchmarkReport) -> BenchmarkReport:
    quality = report.aggregates.get("quality") or {}
    hard_total = quality.get("hard_cases_total") or 0
    hard_passed = quality.get("hard_cases_passed") or 0
    critical_ok = hard_total > 0 and hard_passed == hard_total
    if hard_total == 0:
        report.verdict = "NO_CASES"
    elif critical_ok:
        report.verdict = "PASS — all hard epistemic gates passed"
    else:
        report.verdict = (
            f"FAIL — hard gates {hard_passed}/{hard_total}; "
            "latency improvements alone cannot pass"
        )
    report.quality_gates = {
        "policy": "No optimization may be declared successful based only on latency.",
        "hard_failures_are_blocking": True,
        "tolerances": QUALITY_TOLERANCES,
        "performance_info_only": PERFORMANCE_INFO_ONLY,
    }
    return report


def _pct_delta(baseline: float | None, current: float | None) -> float | None:
    if baseline is None or current is None or baseline == 0:
        return None
    return round(((current - baseline) / baseline) * 100.0, 2)


def compare_reports(
    baseline: BenchmarkReport,
    current: BenchmarkReport,
    *,
    label: str = "CURRENT vs BASELINE",
) -> dict[str, Any]:
    bq = (baseline.aggregates or {}).get("quality") or {}
    cq = (current.aggregates or {}).get("quality") or {}
    bp = (baseline.aggregates or {}).get("performance") or {}
    cp = (current.aggregates or {}).get("performance") or {}

    quality_rows: list[dict[str, Any]] = []
    regressions: list[str] = []

    def compare_rate(key: str, tolerance: float, *, invert: bool = False) -> None:
        b = bq.get(key)
        c = cq.get(key)
        if b is None or c is None:
            quality_rows.append({"metric": key, "status": "unavailable", "baseline": b, "current": c})
            return
        delta = (b - c) if invert else (c - b)
        # For pass rates, regression if current < baseline - tolerance
        if invert:
            # higher is worse (counts)
            worsened = c > b + tolerance
            status = "regressed" if worsened else "unchanged_or_improved"
        else:
            worsened = c + 1e-9 < (b - tolerance)
            status = "regressed" if worsened else ("unchanged" if abs(c - b) <= tolerance else "improved")
        if worsened:
            regressions.append(key)
        quality_rows.append({
            "metric": key,
            "status": status,
            "baseline": b,
            "current": c,
            "tolerance": tolerance,
        })

    compare_rate("evidence_integrity_pass_rate", QUALITY_TOLERANCES["evidence_integrity_pass_rate"])
    compare_rate("decision_brief_lineage_pass_rate", QUALITY_TOLERANCES["decision_brief_lineage_pass_rate"])
    compare_rate("required_relation_types_pass_rate", QUALITY_TOLERANCES["required_relation_types_pass_rate"])
    compare_rate("decision_status_agreement_rate", QUALITY_TOLERANCES["decision_status_agreement_rate"])
    compare_rate("recommendation_agreement_rate", QUALITY_TOLERANCES["recommendation_agreement_rate"])
    compare_rate("knowledge_state_agreement_rate", QUALITY_TOLERANCES["knowledge_state_agreement_rate"])
    compare_rate(
        "unsupported_material_claims_total",
        QUALITY_TOLERANCES["unsupported_material_claims_total"],
        invert=True,
    )
    compare_rate(
        "abstention_hard_fail_count",
        QUALITY_TOLERANCES["abstention_hard_fail_count"],
        invert=True,
    )

    perf_rows = []
    for key in ("mean_wall_s", "p50_wall_s", "p95_wall_s", "mean_claim_extractor_s", "mean_verification_s", "two_option_mean_wall_s"):
        b = bp.get(key)
        c = cp.get(key)
        perf_rows.append({
            "metric": key,
            "baseline": b,
            "current": c,
            "delta_pct": _pct_delta(b, c),
        })

    quality_pass = len(regressions) == 0 and current.verdict.startswith("PASS")
    if quality_pass:
        verdict = "PASS — no material epistemic regression"
    elif regressions:
        verdict = f"FAIL — epistemic regression in: {', '.join(regressions)}"
    else:
        verdict = f"FAIL — current verdict={current.verdict}"

    return {
        "label": label,
        "quality": quality_rows,
        "performance": perf_rows,
        "regressions": regressions,
        "verdict": verdict,
        "note": "Latency/cost deltas are informational; quality gates decide PASS/FAIL.",
    }


def format_comparison(comparison: dict[str, Any]) -> str:
    lines = [
        comparison.get("label", "Comparison"),
        "",
        "Quality",
        "------",
    ]
    for row in comparison.get("quality") or []:
        status = row.get("status")
        metric = row.get("metric")
        if status == "unavailable":
            lines.append(f"{metric}: unavailable")
        else:
            lines.append(f"{metric}: {status} (baseline={row.get('baseline')}, current={row.get('current')})")

    lines.extend(["", "Performance", "-----------"])
    for row in comparison.get("performance") or []:
        delta = row.get("delta_pct")
        delta_s = "n/a" if delta is None else f"{delta:+.1f}%"
        lines.append(
            f"{row['metric']}: baseline={row.get('baseline')} current={row.get('current')} ({delta_s})"
        )

    lines.extend(["", f"Verdict:", comparison.get("verdict", ""), "", comparison.get("note", "")])
    return "\n".join(lines)
