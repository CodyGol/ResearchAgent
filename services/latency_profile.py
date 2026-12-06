"""Pipeline latency profiling — measurement only, no behavior changes."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

_search_category: ContextVar[str] = ContextVar("latency_search_category", default="planner_search")
_active_profile: ContextVar[LatencyProfile | None] = ContextVar("latency_active_profile", default=None)

F = TypeVar("F", bound=Callable[..., Any])


@dataclass
class LatencyProfile:
    """Accumulates wall-clock timings for a single pipeline run."""

    total_ms: float = 0.0
    run_started_at: float = field(default_factory=time.perf_counter)
    node_ms: dict[str, float] = field(default_factory=dict)
    node_calls: dict[str, int] = field(default_factory=dict)
    node_ms_by_iteration: dict[int, dict[str, float]] = field(default_factory=dict)
    researcher_ms: dict[str, float] = field(default_factory=dict)
    search_ms: dict[str, float] = field(default_factory=dict)
    search_calls: dict[str, int] = field(default_factory=dict)
    search_results: dict[str, int] = field(default_factory=dict)
    llm_ms: dict[str, float] = field(default_factory=dict)
    llm_calls: dict[str, int] = field(default_factory=dict)
    llm_ms_by_node: dict[str, float] = field(default_factory=dict)
    llm_calls_by_node: dict[str, int] = field(default_factory=dict)
    flags: dict[str, Any] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def mark_run_complete(self) -> None:
        self.total_ms = round((time.perf_counter() - self.run_started_at) * 1000, 2)

    def record_node(self, node: str, duration_ms: float, *, iteration: int = 0) -> None:
        with self._lock:
            key = node
            self.node_ms[key] = round(self.node_ms.get(key, 0.0) + duration_ms, 2)
            self.node_calls[key] = self.node_calls.get(key, 0) + 1
            per_iter = self.node_ms_by_iteration.setdefault(iteration, {})
            per_iter[key] = round(per_iter.get(key, 0.0) + duration_ms, 2)

    def record_researcher_stage(self, stage: str, duration_ms: float) -> None:
        with self._lock:
            self.researcher_ms[stage] = round(self.researcher_ms.get(stage, 0.0) + duration_ms, 2)

    def record_search(self, category: str, duration_ms: float, *, results: int = 0) -> None:
        with self._lock:
            self.search_ms[category] = round(self.search_ms.get(category, 0.0) + duration_ms, 2)
            self.search_calls[category] = self.search_calls.get(category, 0) + 1
            self.search_results[category] = self.search_results.get(category, 0) + results

    def record_llm(self, node: str, operation: str, duration_ms: float) -> None:
        with self._lock:
            op_key = f"{node}.{operation}"
            self.llm_ms[op_key] = round(self.llm_ms.get(op_key, 0.0) + duration_ms, 2)
            self.llm_calls[op_key] = self.llm_calls.get(op_key, 0) + 1
            self.llm_ms_by_node[node] = round(self.llm_ms_by_node.get(node, 0.0) + duration_ms, 2)
            self.llm_calls_by_node[node] = self.llm_calls_by_node.get(node, 0) + 1

    def set_flag(self, key: str, value: Any) -> None:
        with self._lock:
            self.flags[key] = value

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_ms": self.total_ms,
            "node_ms": dict(self.node_ms),
            "node_calls": dict(self.node_calls),
            "node_ms_by_iteration": {
                str(k): dict(v) for k, v in self.node_ms_by_iteration.items()
            },
            "researcher_ms": dict(self.researcher_ms),
            "search_ms": dict(self.search_ms),
            "search_calls": dict(self.search_calls),
            "search_results": dict(self.search_results),
            "llm_ms": dict(self.llm_ms),
            "llm_calls": dict(self.llm_calls),
            "llm_ms_by_node": dict(self.llm_ms_by_node),
            "llm_calls_by_node": dict(self.llm_calls_by_node),
            "flags": dict(self.flags),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> LatencyProfile:
        if not data:
            return cls()
        profile = cls(
            total_ms=float(data.get("total_ms", 0.0)),
            node_ms=dict(data.get("node_ms", {})),
            node_calls=dict(data.get("node_calls", {})),
            researcher_ms=dict(data.get("researcher_ms", {})),
            search_ms=dict(data.get("search_ms", {})),
            search_calls=dict(data.get("search_calls", {})),
            search_results=dict(data.get("search_results", {})),
            llm_ms=dict(data.get("llm_ms", {})),
            llm_calls=dict(data.get("llm_calls", {})),
            llm_ms_by_node=dict(data.get("llm_ms_by_node", {})),
            llm_calls_by_node=dict(data.get("llm_calls_by_node", {})),
            flags=dict(data.get("flags", {})),
        )
        raw_iters = data.get("node_ms_by_iteration") or {}
        profile.node_ms_by_iteration = {
            int(k): dict(v) for k, v in raw_iters.items()
        }
        return profile


def bind_profile_from_state(state: dict[str, Any]) -> LatencyProfile:
    profile = LatencyProfile.from_dict(state.get("latency_profile"))
    _active_profile.set(profile)
    return profile


def sync_profile_to_state(state: dict[str, Any], profile: LatencyProfile) -> None:
    state["latency_profile"] = profile.to_dict()


def get_active_profile() -> LatencyProfile | None:
    return _active_profile.get()


def record_llm_if_active(node: str, operation: str, duration_ms: float) -> None:
    profile = get_active_profile()
    if profile is not None:
        profile.record_llm(node, operation, duration_ms)


def record_search_if_active(duration_ms: float, *, results: int = 0) -> None:
    profile = get_active_profile()
    if profile is not None:
        profile.record_search(_search_category.get(), duration_ms, results=results)


@contextmanager
def search_timing_context(category: str):
    token: Token = _search_category.set(category)
    try:
        yield
    finally:
        _search_category.reset(token)


@contextmanager
def stage_timer(profile: LatencyProfile, bucket: str, *, researcher: bool = False):
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed_ms = (time.perf_counter() - start) * 1000
        if researcher:
            profile.record_researcher_stage(bucket, elapsed_ms)
        else:
            profile.record_node(bucket, elapsed_ms)


def wrap_node(node_fn: F, node_name: str) -> F:
    """Wrap a graph node to record wall-clock latency without changing semantics."""

    async def wrapped(state: dict[str, Any]) -> dict[str, Any]:
        bind_profile_from_state(state)
        iteration = int(state.get("iteration_count") or 0)
        start = time.perf_counter()
        result = await node_fn(state)
        profile = get_active_profile() or bind_profile_from_state(state)
        profile.record_node(node_name, (time.perf_counter() - start) * 1000, iteration=iteration)
        sync_profile_to_state(result, profile)
        return result

    return wrapped  # type: ignore[return-value]


def enrich_from_state_metrics(profile: LatencyProfile, state: dict[str, Any]) -> None:
    """Merge existing per-stage metrics already captured in pipeline state."""
    frame_metrics = state.get("decision_frame_metrics") or {}
    if frame_metrics.get("framing_time_ms"):
        profile.flags["decision_framing_reported_ms"] = frame_metrics["framing_time_ms"]

    oe_metrics = state.get("option_evaluation_metrics") or {}
    if oe_metrics.get("evaluation_time_ms"):
        profile.flags["option_evaluation_reported_ms"] = oe_metrics["evaluation_time_ms"]

    ds_metrics = state.get("decision_synthesis_metrics") or {}
    if ds_metrics.get("synthesis_time_ms"):
        profile.flags["decision_synthesis_reported_ms"] = ds_metrics["synthesis_time_ms"]

    evidence_metrics = state.get("evidence_metrics") or {}
    if evidence_metrics.get("processing_time_ms"):
        profile.flags["evidence_extraction_reported_ms"] = evidence_metrics["processing_time_ms"]
    if evidence_metrics.get("evidence_max_concurrency") is not None:
        profile.flags["evidence_max_concurrency"] = evidence_metrics[
            "evidence_max_concurrency"
        ]
    if evidence_metrics.get("evidence_peak_concurrency") is not None:
        profile.flags["evidence_peak_concurrency"] = evidence_metrics[
            "evidence_peak_concurrency"
        ]
    if evidence_metrics.get("evidence_source_task_count") is not None:
        profile.flags["evidence_source_task_count"] = evidence_metrics[
            "evidence_source_task_count"
        ]
    if evidence_metrics.get("failure_count") is not None:
        profile.flags["evidence_failure_count"] = evidence_metrics["failure_count"]

    claim_metrics = state.get("claim_metrics") or {}
    if claim_metrics.get("processing_time_ms"):
        profile.flags["claim_extraction_reported_ms"] = claim_metrics["processing_time_ms"]
    for key in (
        "claim_extract_wall_ms",
        "claim_validation_wall_ms",
        "claim_serial_accept_ms",
        "claim_extract_peak_concurrency",
        "claim_validation_peak_concurrency",
        "claim_candidates_after_filter",
        "claim_exact_dedup_leaders",
        "claim_exact_dedup_followers",
        "claim_validation_rejected",
        "claim_prevalidate_exact_dedup_hits",
        "claim_validation_calls_avoided",
        "extraction_llm_calls",
        "llm_validation_calls",
        "validation_batches",
        "candidate_claims_generated",
        "claims_accepted",
        "claims_rejected",
        "evidence_items_processed",
        "material_claims_count",
        "claim_processing_max_concurrency",
        "claim_processing_peak_concurrency",
    ):
        if claim_metrics.get(key) is not None:
            profile.flags[f"claim_{key}" if not key.startswith("claim_") else key] = (
                claim_metrics[key]
            )
    if claim_metrics.get("claim_task_profiles") is not None:
        profile.flags["claim_task_profiles"] = claim_metrics["claim_task_profiles"]

    verification_metrics = state.get("verification_metrics") or {}
    if verification_metrics.get("processing_time_ms"):
        profile.flags["claim_verification_reported_ms"] = verification_metrics["processing_time_ms"]
    if verification_metrics.get("verification_max_concurrency") is not None:
        profile.flags["verification_max_concurrency"] = verification_metrics[
            "verification_max_concurrency"
        ]
    if verification_metrics.get("verification_peak_concurrency") is not None:
        profile.flags["verification_peak_concurrency"] = verification_metrics[
            "verification_peak_concurrency"
        ]
    if verification_metrics.get("verification_task_count") is not None:
        profile.flags["verification_task_count"] = verification_metrics[
            "verification_task_count"
        ]
    if verification_metrics.get("failure_count") is not None:
        profile.flags["verification_failure_count"] = verification_metrics["failure_count"]
    if verification_metrics.get("llm_batches") is not None:
        profile.flags["verification_llm_batches"] = verification_metrics["llm_batches"]

    ks = state.get("knowledge_state") or {}
    ks_metrics = ks.get("metrics") or {}
    if ks_metrics.get("derivation_time_ms"):
        profile.flags["knowledge_state_reported_ms"] = ks_metrics["derivation_time_ms"]

    report_metrics = state.get("report_metrics") or {}
    if report_metrics.get("generation_time_ms"):
        profile.flags["writer_reported_ms"] = report_metrics.get("generation_time_ms")

    cost = state.get("cost_metrics") or {}
    if cost.get("decision_coverage_metrics"):
        profile.flags["decision_coverage_metrics"] = cost["decision_coverage_metrics"]
    profile.flags["search_queries_executed"] = cost.get("search_queries_executed")
    profile.flags["iteration_count"] = state.get("iteration_count", 0)
    profile.flags["planner_cache_hit"] = profile.flags.get("planner_cache_hit", False)


def build_latency_report(
    state: dict[str, Any],
    *,
    decision_brief_ms: float = 0.0,
    wall_clock_ms: float | None = None,
) -> dict[str, Any]:
    """Build a ranked latency decomposition report from final pipeline state."""
    profile = LatencyProfile.from_dict(state.get("latency_profile"))
    profile.mark_run_complete()
    enrich_from_state_metrics(profile, state)
    if decision_brief_ms:
        profile.flags["decision_brief_ms"] = round(decision_brief_ms, 2)

    total = wall_clock_ms or max(profile.total_ms, sum(profile.node_ms.values()), 1.0)
    stages = [
        ("router", profile.node_ms.get("router", 0.0), profile.node_calls.get("router", 0)),
        ("decision_framer", profile.node_ms.get("decision_framer", 0.0), profile.node_calls.get("decision_framer", 0)),
        ("planner", profile.node_ms.get("planner", 0.0), profile.node_calls.get("planner", 0)),
        ("researcher", profile.node_ms.get("researcher", 0.0), profile.node_calls.get("researcher", 0)),
        ("evidence_extractor", profile.node_ms.get("evidence_extractor", 0.0), profile.node_calls.get("evidence_extractor", 0)),
        ("claim_extractor", profile.node_ms.get("claim_extractor", 0.0), profile.node_calls.get("claim_extractor", 0)),
        ("claim_verifier", profile.node_ms.get("claim_verifier", 0.0), profile.node_calls.get("claim_verifier", 0)),
        ("critic", profile.node_ms.get("critic", 0.0), profile.node_calls.get("critic", 0)),
        ("knowledge_state", profile.node_ms.get("knowledge_state", 0.0), profile.node_calls.get("knowledge_state", 0)),
        ("option_evaluator", profile.node_ms.get("option_evaluator", 0.0), profile.node_calls.get("option_evaluator", 0)),
        ("decision_synthesizer", profile.node_ms.get("decision_synthesizer", 0.0), profile.node_calls.get("decision_synthesizer", 0)),
        ("writer", profile.node_ms.get("writer", 0.0), profile.node_calls.get("writer", 0)),
    ]
    if decision_brief_ms:
        stages.append(("decision_brief", decision_brief_ms, 1))

    ranked = sorted(stages, key=lambda row: row[1], reverse=True)
    stage_table = [
        {
            "stage": name,
            "time_ms": round(ms, 2),
            "time_s": round(ms / 1000, 2),
            "pct_of_total": round((ms / total) * 100, 1),
            "calls": calls,
        }
        for name, ms, calls in ranked
        if ms > 0 or calls > 0
    ]

    search_table = [
        {
            "category": cat,
            "time_ms": round(profile.search_ms.get(cat, 0.0), 2),
            "calls": profile.search_calls.get(cat, 0),
            "results": profile.search_results.get(cat, 0),
        }
        for cat in sorted(profile.search_ms.keys())
    ]

    llm_by_node = [
        {
            "node": node,
            "time_ms": round(profile.llm_ms_by_node.get(node, 0.0), 2),
            "calls": profile.llm_calls_by_node.get(node, 0),
        }
        for node in sorted(profile.llm_ms_by_node.keys())
    ]
    llm_total_ms = round(sum(profile.llm_ms_by_node.values()), 2)
    search_total_ms = round(sum(profile.search_ms.values()), 2)

    iteration_breakdown = []
    for iteration in sorted(profile.node_ms_by_iteration.keys()):
        iteration_breakdown.append({
            "iteration": iteration,
            "nodes": profile.node_ms_by_iteration[iteration],
        })

    return {
        "query": state.get("user_query"),
        "total_runtime_ms": round(total, 2),
        "total_runtime_s": round(total / 1000, 2),
        "stage_table": stage_table,
        "researcher_breakdown_ms": dict(profile.researcher_ms),
        "search_breakdown": search_table,
        "search_total_ms": search_total_ms,
        "llm_breakdown_by_node": llm_by_node,
        "llm_total_ms": llm_total_ms,
        "llm_breakdown_by_operation": [
            {"operation": op, "time_ms": ms, "calls": profile.llm_calls.get(op, 0)}
            for op, ms in sorted(profile.llm_ms.items(), key=lambda item: item[1], reverse=True)
        ],
        "critic_iterations": iteration_breakdown,
        "flags": profile.flags,
        "raw_profile": profile.to_dict(),
    }
