"""Run one full decision pipeline query and print latency decomposition."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph import create_graph, create_run_config
from services.decision_brief import build_decision_brief_payload
from services.latency_profile import build_latency_report
from services.pipeline_init import create_initial_state, finalize_from_state

DEFAULT_QUERY = (
    "Should we use OpenAI or Anthropic for an enterprise support agent "
    "if cost is our most important consideration?"
)


def _print_report(report: dict) -> None:
    print("=" * 72)
    print("DECISION PIPELINE LATENCY PROFILE")
    print("=" * 72)
    print(f"Query: {report['query']}")
    print(f"Total runtime: {report['total_runtime_s']}s ({report['total_runtime_ms']} ms)")
    print()
    print("| Stage | Time (s) | % of total | Calls |")
    print("| ----- | -------: | ---------: | ----: |")
    for row in report["stage_table"]:
        print(
            f"| {row['stage']} | {row['time_s']:.2f} | {row['pct_of_total']:.1f}% | {row['calls']} |"
        )
    print()
    print("Researcher sub-stages (ms):")
    for key, value in report.get("researcher_breakdown_ms", {}).items():
        print(f"  - {key}: {value:.2f}")
    print()
    print("Search breakdown:")
    print("| Category | Time (ms) | Calls | Results |")
    print("| -------- | --------: | ----: | ------: |")
    for row in report.get("search_breakdown", []):
        print(
            f"| {row['category']} | {row['time_ms']:.2f} | {row['calls']} | {row['results']} |"
        )
    print(f"Search total: {report.get('search_total_ms', 0):.2f} ms")
    print()
    print("LLM breakdown by node:")
    print("| Node | Time (ms) | Calls |")
    print("| ---- | --------: | ----: |")
    for row in report.get("llm_breakdown_by_node", []):
        print(f"| {row['node']} | {row['time_ms']:.2f} | {row['calls']} |")
    print(f"LLM total: {report.get('llm_total_ms', 0):.2f} ms")
    print()
    print("Critic-loop breakdown:")
    for block in report.get("critic_iterations", []):
        print(f"  iteration {block['iteration']}:")
        for node, ms in sorted(block["nodes"].items(), key=lambda item: item[1], reverse=True):
            print(f"    - {node}: {ms:.2f} ms")
    print()
    flags = report.get("flags", {})
    print("Cache / iteration flags:")
    print(f"  planner_cache_hit: {flags.get('planner_cache_hit', False)}")
    print(f"  iteration_count: {flags.get('iteration_count', 0)}")
    print(f"  search_queries_executed: {flags.get('search_queries_executed')}")
    print()


async def run_profile(query: str, *, save_json: str | None = None) -> dict:
    graph = create_graph().compile()
    run_config = create_run_config()
    state, ctx = await create_initial_state(query)

    wall_start = time.perf_counter()
    final_state = await graph.ainvoke(state, config=run_config)
    await finalize_from_state(final_state, ctx)
    wall_elapsed_ms = (time.perf_counter() - wall_start) * 1000

    brief_start = time.perf_counter()
    try:
        build_decision_brief_payload(final_state)
        brief_ms = (time.perf_counter() - brief_start) * 1000
    except Exception:
        brief_ms = (time.perf_counter() - brief_start) * 1000

    report = build_latency_report(
        final_state,
        decision_brief_ms=brief_ms,
        wall_clock_ms=wall_elapsed_ms,
    )
    report["wall_clock_ms"] = round(wall_elapsed_ms, 2)
    report["wall_clock_s"] = round(wall_elapsed_ms / 1000, 2)

    _print_report(report)
    if save_json:
        out = Path(save_json)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Saved JSON report to {out}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Profile decision pipeline latency")
    parser.add_argument("query", nargs="?", default=DEFAULT_QUERY)
    parser.add_argument("--save-json", default="latency_profile_report.json")
    args = parser.parse_args()
    asyncio.run(run_profile(args.query, save_json=args.save_json))


if __name__ == "__main__":
    main()
