"""Benchmark runner: fixture smoke + optional live core/full."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from benchmarks import __version__
from benchmarks.compare import apply_quality_verdict, build_aggregates
from benchmarks.evaluators import evaluate_state
from benchmarks.fixtures import load_fixture
from benchmarks.metrics import extract_case_metrics
from benchmarks.schema import (
    BenchmarkCase,
    BenchmarkReport,
    BenchmarkRunMeta,
    BenchmarkTier,
    CaseMode,
    CaseResult,
    GateResult,
)

CASES_PATH = Path(__file__).resolve().parent / "cases" / "phase3c_benchmark.json"
DEFAULT_ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "artifacts" / "benchmarks"


def load_cases(path: Path | None = None) -> list[BenchmarkCase]:
    data = json.loads((path or CASES_PATH).read_text(encoding="utf-8"))
    return [BenchmarkCase.model_validate(item) for item in data]


def _expanded_tiers(tiers: set[BenchmarkTier]) -> set[BenchmarkTier]:
    """core includes smoke; full includes smoke+core."""
    expanded = set(tiers)
    if BenchmarkTier.FULL in tiers:
        expanded |= {BenchmarkTier.SMOKE, BenchmarkTier.CORE, BenchmarkTier.FULL}
    if BenchmarkTier.CORE in tiers:
        expanded |= {BenchmarkTier.SMOKE, BenchmarkTier.CORE}
    return expanded


def filter_cases(
    cases: Iterable[BenchmarkCase],
    *,
    tiers: set[BenchmarkTier] | None = None,
    modes: set[CaseMode] | None = None,
    case_ids: set[str] | None = None,
    categories: set[str] | None = None,
) -> list[BenchmarkCase]:
    allowed_tiers = _expanded_tiers(tiers) if tiers else None
    out: list[BenchmarkCase] = []
    for case in cases:
        if allowed_tiers is not None and case.tier not in allowed_tiers:
            continue
        if modes and case.mode not in modes:
            continue
        if case_ids and case.id not in case_ids:
            continue
        if categories and case.category.value not in categories:
            continue
        out.append(case)
    return out


def _git_commit() -> str | None:
    try:
        return (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=Path(__file__).resolve().parents[1],
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
            or None
        )
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return None


def _model_name() -> str | None:
    try:
        from config import settings

        return settings.model_name
    except Exception:
        return None


def evaluate_fixture_case(case: BenchmarkCase) -> CaseResult:
    if not case.fixture_id:
        return CaseResult(
            case=case,
            metrics=extract_case_metrics(case, None, error="fixture_id missing"),
            hard_passed=False,
            soft_passed=False,
            skipped=True,
            skip_reason="fixture_id missing",
        )
    # Negative-control cases expect hard failure on a named gate.
    expect_fail_gate = None
    for tag in case.tags:
        if tag.startswith("expect_hard_fail:"):
            expect_fail_gate = tag.split(":", 1)[1]

    state = load_fixture(case.fixture_id)
    metrics = extract_case_metrics(case, state)
    gates = evaluate_state(case, state)

    if expect_fail_gate:
        target = next((g for g in gates if g.name == expect_fail_gate), None)
        if target is None:
            hard_passed = False
            gates.append(
                GateResult(
                    name="negative_control",
                    passed=False,
                    severity="hard",
                    detail=f"expected gate {expect_fail_gate} not evaluated",
                )
            )
        else:
            # Invert: success means the named gate failed as expected.
            hard_passed = (not target.passed) and all(
                g.passed for g in gates if g.severity == "hard" and g.name != expect_fail_gate
            )
            gates.append(
                GateResult(
                    name="negative_control",
                    passed=not target.passed,
                    severity="hard",
                    detail=f"expect {expect_fail_gate} to fail; actual_passed={target.passed}",
                )
            )
            # Do not let intentional failures pollute aggregate pass rates.
            target.available = False
            target.detail = f"[negative_control] {target.detail}"
        soft_passed = all(g.passed for g in gates if g.severity == "soft")
        return CaseResult(
            case=case,
            metrics=metrics,
            gates=gates,
            hard_passed=hard_passed,
            soft_passed=soft_passed,
        )

    hard_passed = all(g.passed for g in gates if g.severity == "hard")
    soft_passed = all(g.passed for g in gates if g.severity == "soft")
    return CaseResult(
        case=case,
        metrics=metrics,
        gates=gates,
        hard_passed=hard_passed,
        soft_passed=soft_passed,
    )


async def _run_live_case(case: BenchmarkCase, semaphore: asyncio.Semaphore) -> CaseResult:
    async with semaphore:
        try:
            from graph import create_graph, create_run_config
            from services.pipeline_init import create_initial_state, finalize_from_state
        except Exception as exc:  # pragma: no cover
            return CaseResult(
                case=case,
                metrics=extract_case_metrics(case, None, error=str(exc)),
                skipped=True,
                skip_reason=f"import failure: {exc}",
                hard_passed=False,
            )

        start = time.perf_counter()
        try:
            graph = create_graph().compile()
            config = create_run_config()
            initial_state, ctx = await create_initial_state(case.query)
            final_state = await graph.ainvoke(initial_state, config=config)
            await finalize_from_state(final_state, ctx)
            wall = time.perf_counter() - start
            if final_state.get("error"):
                metrics = extract_case_metrics(
                    case,
                    final_state,
                    wall_time_seconds=wall,
                    error=str(final_state["error"]),
                )
                return CaseResult(
                    case=case,
                    metrics=metrics,
                    hard_passed=False,
                    soft_passed=False,
                )
            metrics = extract_case_metrics(case, final_state, wall_time_seconds=wall)
            gates = evaluate_state(case, final_state)
            return CaseResult(
                case=case,
                metrics=metrics,
                gates=gates,
                hard_passed=all(g.passed for g in gates if g.severity == "hard"),
                soft_passed=all(g.passed for g in gates if g.severity == "soft"),
            )
        except Exception as exc:
            wall = time.perf_counter() - start
            return CaseResult(
                case=case,
                metrics=extract_case_metrics(case, None, wall_time_seconds=wall, error=str(exc)),
                hard_passed=False,
                soft_passed=False,
            )


async def run_benchmark(
    *,
    tiers: set[BenchmarkTier],
    include_live: bool = False,
    max_concurrency: int = 2,
    case_ids: set[str] | None = None,
    label: str = "Phase 3C Baseline",
    notes: list[str] | None = None,
) -> BenchmarkReport:
    all_cases = load_cases()
    selected = filter_cases(all_cases, tiers=tiers, case_ids=case_ids)

    results: list[CaseResult] = []
    live_cases: list[BenchmarkCase] = []

    for case in selected:
        if case.mode == CaseMode.FIXTURE:
            results.append(evaluate_fixture_case(case))
        elif case.mode == CaseMode.LIVE:
            if include_live:
                live_cases.append(case)
            else:
                results.append(
                    CaseResult(
                        case=case,
                        metrics=extract_case_metrics(case, None),
                        skipped=True,
                        skip_reason="live mode disabled (pass --live to execute)",
                        hard_passed=True,
                        soft_passed=True,
                    )
                )

    if live_cases:
        sem = asyncio.Semaphore(max_concurrency)
        live_results = await asyncio.gather(*[_run_live_case(c, sem) for c in live_cases])
        results.extend(live_results)

    # Stable order by case id as in dataset
    order = {c.id: i for i, c in enumerate(selected)}
    results.sort(key=lambda r: order.get(r.case.id, 10_000))

    meta = BenchmarkRunMeta(
        label=label,
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        git_commit=_git_commit(),
        benchmark_version=__version__,
        model_name=_model_name(),
        tiers=sorted(t.value for t in tiers),
        notes=notes or [],
        environment={
            "include_live": include_live,
            "max_concurrency": max_concurrency,
            "token_usage_available": False,
            "cost_available": False,
        },
    )
    report = BenchmarkReport(meta=meta, cases=results, aggregates=build_aggregates(results))
    return apply_quality_verdict(report)


def seed_performance_from_opt1(report: BenchmarkReport, opt1_path: Path) -> BenchmarkReport:
    """
    Attach the frozen Opt1 2-option latency profile as an explicit performance seed.

    Does not invent epistemic scores — only records previously measured stage timings.
    """
    if not opt1_path.exists():
        report.meta.notes.append(f"opt1 profile missing: {opt1_path}")
        return report

    data = json.loads(opt1_path.read_text(encoding="utf-8"))
    stage_map = {
        row["stage"]: row.get("time_s")
        for row in data.get("stage_table") or []
        if isinstance(row, dict) and "stage" in row
    }
    seed = {
        "source": str(opt1_path.name),
        "query": data.get("query"),
        "total_runtime_s": data.get("total_runtime_s"),
        "stage_latencies_s": stage_map,
        "flags": (data.get("flags") or {}),
        "note": (
            "Historical Phase 3C + Opt1 claim-concurrency baseline for the canonical "
            "2-option decision query. Used as performance reference until live core freeze."
        ),
    }
    report.aggregates.setdefault("performance_seeds", {})["two_option_opt1"] = seed
    perf = report.aggregates.setdefault("performance", {})
    if seed.get("total_runtime_s") is not None:
        perf["two_option_seed_wall_s"] = seed["total_runtime_s"]
        perf["two_option_seed_claim_extractor_s"] = stage_map.get("claim_extractor")
        perf["two_option_seed_verification_s"] = stage_map.get("claim_verifier")
    report.meta.notes.append(
        f"Seeded 2-option performance from {opt1_path.name}: "
        f"{seed.get('total_runtime_s')}s wall"
    )
    return report
