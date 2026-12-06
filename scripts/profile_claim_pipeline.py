"""S1f — claim pipeline decomposition profiler (measurement only).

Runs representative Cases A–D and optional concurrency sensitivity (c=1/3/5)
without changing production defaults.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("LANGSMITH_TRACING", "false")

from graph import create_graph, create_run_config
from services.decision_brief import _collect_referenced_claim_ids
from services.latency_profile import build_latency_report
from services.pipeline_init import create_initial_state, finalize_from_state

_KS_BUCKETS = ("known", "likely", "disputed", "unknown", "contradicted", "unverifiable")

CASES: dict[str, tuple[str, str]] = {
    "A": (
        "Should we use OpenAI or Anthropic for an enterprise support agent "
        "if cost is our most important consideration?",
        "artifacts/benchmarks/latency_profile_s1f_case_a.json",
    ),
    "B": (
        "What are the core signals in OpenTelemetry and how do traces relate to spans?",
        "artifacts/benchmarks/latency_profile_s1f_case_b.json",
    ),
    "C": (
        "Deep research: compare obscure open-source OLAP engines Firebolt alternatives "
        "for sub-second dashboarding on 10TB Parquet with strict cost caps — "
        "recommend only if evidence is sufficient.",
        "artifacts/benchmarks/latency_profile_s1f_case_c.json",
    ),
    "D": (
        "Should a US startup pick AWS, GCP, or Azure for a new containerized web app "
        "if cost predictability and managed Kubernetes support matter most?",
        "artifacts/benchmarks/latency_profile_s1f_case_d.json",
    ),
}


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return ordered[int(k)]
    return ordered[f] + (ordered[c] - ordered[f]) * (k - f)


def _task_stats(profiles: list[dict[str, Any]], key: str) -> dict[str, Any]:
    vals = [float(p[key]) for p in profiles if p.get(key) is not None and float(p[key]) > 0]
    return {
        "n": len(vals),
        "p50_ms": round(_percentile(vals, 50) or 0, 2) if vals else None,
        "p90_ms": round(_percentile(vals, 90) or 0, 2) if vals else None,
        "max_ms": round(max(vals), 2) if vals else None,
        "median_ms": round(median(vals), 2) if vals else None,
        "sum_ms": round(sum(vals), 2) if vals else 0.0,
    }


def _as_dict(obj: Any) -> dict | None:
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return None


def _claim_relevance(final_state: dict[str, Any]) -> dict[str, Any]:
    claims = final_state.get("validated_claims") or []
    material = final_state.get("material_claims") or []
    claim_ids = {c.id for c in claims if getattr(c, "id", None) is not None}
    material_ids = {c.id for c in material if getattr(c, "id", None) is not None}

    verification = final_state.get("verification_results") or []
    verified_ids: set[int] = set()
    for vr in verification:
        cid = getattr(vr, "claim_id", None)
        if cid is None and isinstance(vr, dict):
            cid = vr.get("claim_id")
        if cid is not None:
            verified_ids.add(int(cid))

    oe = _as_dict(final_state.get("option_evaluation"))
    synth = _as_dict(final_state.get("decision_synthesis")) or {}
    ks = _as_dict(final_state.get("knowledge_state"))
    referenced = _collect_referenced_claim_ids(oe, synth)
    ks_ids: set[int] = set()
    if ks:
        for bucket in _KS_BUCKETS:
            for entry in ks.get(bucket) or []:
                if isinstance(entry, dict) and entry.get("claim_id") is not None:
                    ks_ids.add(int(entry["claim_id"]))

    report = final_state.get("report")
    writer_claim_ids: set[int] = set()
    if isinstance(report, dict):
        for key in ("claim_ids", "cited_claim_ids", "supporting_claim_ids"):
            for cid in report.get(key) or []:
                writer_claim_ids.add(int(cid))
        # Heuristic: scan nested citation blocks if present
        for section in report.get("sections") or []:
            if isinstance(section, dict):
                for cid in section.get("claim_ids") or []:
                    writer_claim_ids.add(int(cid))

    n_accepted = len(claim_ids) if claim_ids else len(claims)
    return {
        "accepted_claims": n_accepted,
        "material_claims": len(material_ids) if material_ids else len(material),
        "verified_claims": len(verified_ids),
        "knowledge_state_claims": len(ks_ids),
        "option_eval_or_synthesis_referenced": len(referenced),
        "writer_referenced_heuristic": len(writer_claim_ids),
        "fraction_material": (
            round(len(material_ids) / n_accepted, 3) if n_accepted else None
        ),
        "fraction_decision_referenced": (
            round(len(referenced) / n_accepted, 3) if n_accepted else None
        ),
        "fraction_ks": (
            round(len(ks_ids) / n_accepted, 3) if n_accepted else None
        ),
    }


def _decompose(claim_metrics: dict[str, Any] | None, cost: dict[str, Any] | None) -> dict[str, Any]:
    cm = claim_metrics or {}
    cost = cost or {}
    profiles = list(cm.get("claim_task_profiles") or cost.get("claim_task_profiles") or [])
    extract_wall = float(
        cm.get("claim_extract_wall_ms")
        or cost.get("claim_extract_wall_ms")
        or 0
    )
    validate_wall = float(
        cm.get("claim_validation_wall_ms")
        or cost.get("claim_validation_wall_ms")
        or 0
    )
    serial_ms = float(
        cm.get("claim_serial_accept_ms") or cost.get("claim_serial_accept_ms") or 0
    )
    stage_wall = float(cm.get("processing_time_ms") or 0)
    raw = int(cm.get("candidate_claims_generated") or cost.get("candidate_claims") or 0)
    after_filter = int(
        cm.get("claim_candidates_after_filter")
        or cost.get("claim_candidates_after_filter")
        or 0
    )
    leaders = int(
        cm.get("claim_exact_dedup_leaders") or cost.get("claim_exact_dedup_leaders") or 0
    )
    followers = int(
        cm.get("claim_exact_dedup_followers")
        or cost.get("claim_exact_dedup_followers")
        or 0
    )
    val_rejected = int(
        cm.get("claim_validation_rejected")
        or cost.get("claim_validation_rejected")
        or 0
    )
    accepted = int(cm.get("claims_accepted") or 0)
    extract_calls = int(
        cm.get("extraction_llm_calls") or cost.get("extraction_llm_calls") or 0
    )
    val_calls = int(
        cm.get("llm_validation_calls") or cost.get("llm_validation_calls") or 0
    )
    evidence_n = int(cm.get("evidence_items_processed") or 0)
    extract_cum = _task_stats(profiles, "extract_latency_ms")["sum_ms"]
    validate_cum = _task_stats(profiles, "validation_latency_ms")["sum_ms"]

    def share(part: float) -> float | None:
        if stage_wall <= 0:
            return None
        return round(100.0 * part / stage_wall, 1)

    return {
        "evidence_inputs": evidence_n,
        "extract_llm_calls": extract_calls,
        "raw_candidates": raw,
        "after_filter": after_filter,
        "deterministic_filtered": max(0, raw - after_filter),
        "exact_leaders": leaders,
        "exact_followers": followers,
        "prevalidate_hits": int(
            cm.get("claim_prevalidate_exact_dedup_hits")
            or cost.get("claim_prevalidate_exact_dedup_hits")
            or 0
        ),
        "validation_llm_calls": val_calls,
        "validation_batches": int(
            cm.get("validation_batches") or cost.get("validation_batches") or 0
        ),
        "validation_rejected": val_rejected,
        "accepted": accepted,
        "rejected_total": int(cm.get("claims_rejected") or 0),
        "rejected_deterministic": int(cm.get("claims_rejected_deterministic") or 0),
        "rejected_relevance": int(cm.get("claims_rejected_relevance") or 0),
        "rejected_unsupported": int(cm.get("claims_rejected_unsupported") or 0),
        "stage_wall_ms": stage_wall,
        "extract_wall_ms": extract_wall,
        "validate_wall_ms": validate_wall,
        "serial_accept_ms": serial_ms,
        "extract_wall_share_pct": share(extract_wall),
        "validate_wall_share_pct": share(validate_wall),
        "serial_share_pct": share(serial_ms),
        "extract_cum_task_ms": extract_cum,
        "validate_cum_task_ms": validate_cum,
        "extract_peak_concurrency": cm.get("claim_extract_peak_concurrency")
        or cost.get("claim_extract_peak_concurrency"),
        "validate_peak_concurrency": cm.get("claim_validation_peak_concurrency")
        or cost.get("claim_validation_peak_concurrency"),
        "max_concurrency": cm.get("claim_processing_max_concurrency")
        or cost.get("claim_processing_max_concurrency"),
        "peak_concurrency": cm.get("claim_processing_peak_concurrency")
        or cost.get("claim_processing_peak_concurrency"),
        "extract_task_latency": _task_stats(profiles, "extract_latency_ms"),
        "validation_task_latency": _task_stats(profiles, "validation_latency_ms"),
        "approx_extract_waves": (
            math.ceil(extract_calls / max(1, int(cm.get("claim_processing_max_concurrency") or 3)))
            if extract_calls
            else 0
        ),
        "failures": cm.get("failures") or [],
        "task_profiles": profiles,
    }


def _print_case(case_id: str, report: dict[str, Any]) -> None:
    d = report["claim_decomposition"]
    print("=" * 72)
    print(f"CASE {case_id} claim decomposition")
    print("=" * 72)
    print(f"wall={report['wall_clock_s']}s claim_stage={d['stage_wall_ms']/1000:.2f}s")
    print(
        f"extract_wall={d['extract_wall_ms']/1000:.2f}s "
        f"validate_wall={d['validate_wall_ms']/1000:.2f}s "
        f"serial={d['serial_accept_ms']/1000:.3f}s"
    )
    print(
        f"evidence={d['evidence_inputs']} raw={d['raw_candidates']} "
        f"after_filter={d['after_filter']} leaders={d['exact_leaders']} "
        f"followers={d['exact_followers']} val_calls={d['validation_llm_calls']} "
        f"accepted={d['accepted']}"
    )
    print(
        f"extract latency p50/p90/max="
        f"{d['extract_task_latency']['p50_ms']}/"
        f"{d['extract_task_latency']['p90_ms']}/"
        f"{d['extract_task_latency']['max_ms']} ms"
    )
    print(
        f"validation latency p50/p90/max="
        f"{d['validation_task_latency']['p50_ms']}/"
        f"{d['validation_task_latency']['p90_ms']}/"
        f"{d['validation_task_latency']['max_ms']} ms"
    )
    print(f"peak concurrency extract/validate="
          f"{d['extract_peak_concurrency']}/{d['validate_peak_concurrency']} "
          f"(max={d['max_concurrency']})")
    print(f"claim relevance: {report.get('claim_relevance')}")
    print()


async def run_case(case_id: str, *, concurrency: int | None = None) -> dict[str, Any]:
    query, out_path = CASES[case_id]
    if concurrency is not None:
        os.environ["CLAIM_PROCESSING_MAX_CONCURRENCY"] = str(concurrency)
        out_path = out_path.replace(".json", f"_c{concurrency}.json")
        # Force settings reload for this process
        from config import settings

        object.__setattr__(settings, "claim_processing_max_concurrency", concurrency)

    graph = create_graph().compile()
    run_config = create_run_config()
    state, ctx = await create_initial_state(query)
    t0 = time.perf_counter()
    final_state = await graph.ainvoke(state, config=run_config)
    await finalize_from_state(final_state, ctx)
    wall_ms = (time.perf_counter() - t0) * 1000

    report = build_latency_report(final_state, wall_clock_ms=wall_ms)
    report["wall_clock_ms"] = round(wall_ms, 2)
    report["wall_clock_s"] = round(wall_ms / 1000, 2)
    report["case_id"] = case_id
    report["concurrency_override"] = concurrency
    report["cost_metrics"] = final_state.get("cost_metrics")
    report["incremental_metrics"] = final_state.get("incremental_metrics")
    report["claim_metrics"] = final_state.get("claim_metrics")
    report["evidence_metrics"] = final_state.get("evidence_metrics")
    report["verification_metrics"] = final_state.get("verification_metrics")
    report["iteration_count"] = final_state.get("iteration_count")
    report["sources_count"] = len(final_state.get("normalized_sources") or [])
    report["evidence_count"] = len(final_state.get("validated_evidence") or [])
    report["claims_count"] = len(final_state.get("validated_claims") or [])
    report["material_claims_count"] = len(final_state.get("material_claims") or [])
    report["claim_decomposition"] = _decompose(
        final_state.get("claim_metrics"), final_state.get("cost_metrics")
    )
    report["claim_relevance"] = _claim_relevance(final_state)
    report["critic_iterations"] = report.get("critic_iterations") or []

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    report["artifact"] = out_path
    _print_case(case_id, report)
    print(f"-> {out_path}")
    return report


async def run_concurrency_sensitivity(case_id: str = "B") -> list[dict[str, Any]]:
    """Equal-work concurrency sweep on a cheaper case (default B)."""
    results = []
    for c in (1, 3, 5):
        print(f"\n### Concurrency sensitivity c={c} case={case_id}")
        try:
            results.append(await run_case(case_id, concurrency=c))
        except Exception as e:
            print(f"c={c} FAILED: {e}")
            results.append({"case_id": case_id, "concurrency_override": c, "error": str(e)})
    summary_path = Path("artifacts/benchmarks/s1f_claim_concurrency_sensitivity.json")
    summary_path.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print(f"sensitivity summary -> {summary_path}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="S1f claim pipeline profiler")
    parser.add_argument("--cases", default="A,B,D", help="Comma-separated case ids")
    parser.add_argument(
        "--include-c",
        action="store_true",
        help="Also run expensive Critic Case C",
    )
    parser.add_argument(
        "--concurrency-sweep",
        action="store_true",
        help="Run c=1/3/5 on Case B (or --sweep-case)",
    )
    parser.add_argument("--sweep-case", default="B")
    args = parser.parse_args()

    async def _main() -> None:
        if args.concurrency_sweep:
            await run_concurrency_sensitivity(args.sweep_case)
            return
        case_ids = [c.strip().upper() for c in args.cases.split(",") if c.strip()]
        if args.include_c and "C" not in case_ids:
            case_ids.append("C")
        for cid in case_ids:
            if cid not in CASES:
                raise SystemExit(f"Unknown case {cid}")
            await run_case(cid)

    asyncio.run(_main())


if __name__ == "__main__":
    main()
