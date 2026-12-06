"""S1.5 multi-case latency profiler with cost_metrics dump."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("LANGSMITH_TRACING", "false")

from graph import create_graph, create_run_config
from services.latency_profile import build_latency_report
from services.pipeline_init import create_initial_state, finalize_from_state


CASES = {
    "B": (
        "What are the core signals in OpenTelemetry and how do traces relate to spans?",
        "artifacts/benchmarks/latency_profile_post_s1_case_b.json",
    ),
    "C": (
        "Deep research: compare obscure open-source OLAP engines Firebolt alternatives "
        "for sub-second dashboarding on 10TB Parquet with strict cost caps — "
        "recommend only if evidence is sufficient.",
        "artifacts/benchmarks/latency_profile_post_s1_case_c.json",
    ),
    "D": (
        "Should a US startup pick AWS, GCP, or Azure for a new containerized web app "
        "if cost predictability and managed Kubernetes support matter most?",
        "artifacts/benchmarks/latency_profile_post_s1_case_d.json",
    ),
}


async def run_one(case_id: str) -> dict:
    query, out_path = CASES[case_id]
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
    report["cost_metrics"] = final_state.get("cost_metrics")
    report["incremental_metrics"] = final_state.get("incremental_metrics")
    report["evidence_metrics"] = final_state.get("evidence_metrics")
    report["claim_metrics"] = final_state.get("claim_metrics")
    report["verification_metrics"] = final_state.get("verification_metrics")
    report["critique"] = (
        final_state["critique"].model_dump(mode="json")
        if final_state.get("critique") and hasattr(final_state["critique"], "model_dump")
        else final_state.get("critique")
    )
    report["decision_synthesis_status"] = (
        (final_state.get("decision_synthesis") or {}).get("status")
        if isinstance(final_state.get("decision_synthesis"), dict)
        else None
    )
    report["iteration_count"] = final_state.get("iteration_count")
    report["sources_count"] = len(final_state.get("normalized_sources") or [])
    report["evidence_count"] = len(final_state.get("validated_evidence") or [])
    report["claims_count"] = len(final_state.get("validated_claims") or [])
    report["material_claims_count"] = len(final_state.get("material_claims") or [])
    Path(out_path).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"CASE {case_id} wall={report['wall_clock_s']}s iters={report['iteration_count']} "
          f"sources={report['sources_count']} evidence={report['evidence_count']} "
          f"claims={report['claims_count']} -> {out_path}")
    for row in report.get("stage_table", [])[:8]:
        print(f"  {row['stage']}: {row['time_s']:.2f}s ({row['pct_of_total']:.1f}%)")
    return report


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", choices=sorted(CASES.keys()) + ["all"])
    args = parser.parse_args()
    ids = list(CASES.keys()) if "all" in args.cases else args.cases
    for cid in ids:
        await run_one(cid)


if __name__ == "__main__":
    asyncio.run(main())
