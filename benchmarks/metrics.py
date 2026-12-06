"""Extract measurable metrics from final pipeline state."""

from __future__ import annotations

from typing import Any

from benchmarks.schema import BenchmarkCase, CaseMetrics
from services.latency_profile import LatencyProfile, build_latency_report


_STAGE_KEYS = (
    "router",
    "decision_framer",
    "planner",
    "researcher",
    "evidence_extractor",
    "claim_extractor",
    "claim_verifier",
    "critic",
    "knowledge_state",
    "option_evaluator",
    "decision_synthesizer",
    "writer",
)


def _route_from_state(state: dict[str, Any]) -> str | None:
    qc = state.get("query_classification")
    if isinstance(qc, dict):
        route = qc.get("route")
        return route.value if hasattr(route, "value") else route
    if qc is not None and hasattr(qc, "route"):
        route = qc.route
        return route.value if hasattr(route, "value") else str(route)
    return None


def _decision_fields(state: dict[str, Any]) -> tuple[str | None, str | None]:
    synth = state.get("decision_synthesis")
    if not isinstance(synth, dict):
        return None, None
    status = synth.get("recommendation_status")
    if hasattr(status, "value"):
        status = status.value
    rec = synth.get("recommended_option")
    return (str(status) if status else None), (str(rec) if rec else None)


def extract_case_metrics(
    case: BenchmarkCase,
    state: dict[str, Any] | None,
    *,
    wall_time_seconds: float | None = None,
    error: str | None = None,
) -> CaseMetrics:
    if state is None:
        return CaseMetrics(
            case_id=case.id,
            category=case.category.value,
            mode=case.mode.value,
            wall_time_seconds=wall_time_seconds,
            error=error,
            token_usage_available=False,
            cost_available=False,
        )

    cost = state.get("cost_metrics") or {}
    claim_metrics = state.get("claim_metrics") or {}
    evidence_metrics = state.get("evidence_metrics") or {}
    verification_metrics = state.get("verification_metrics") or {}
    profile = LatencyProfile.from_dict(state.get("latency_profile"))

    stage_latencies: dict[str, float] = {}
    for key in _STAGE_KEYS:
        ms = profile.node_ms.get(key)
        if ms is not None and ms > 0:
            stage_latencies[key] = round(ms / 1000.0, 3)

    # Prefer wall clock; fall back to profile total.
    if wall_time_seconds is None and profile.total_ms:
        wall_time_seconds = round(profile.total_ms / 1000.0, 3)

    llm_total_s = None
    if profile.llm_ms_by_node:
        llm_total_s = round(sum(profile.llm_ms_by_node.values()) / 1000.0, 3)

    search_total_s = None
    if profile.search_ms:
        search_total_s = round(sum(profile.search_ms.values()) / 1000.0, 3)

    raw_claims = claim_metrics.get("candidate_claims_generated")
    if raw_claims is None:
        raw_claims = cost.get("candidate_claims")

    accepted = claim_metrics.get("unique_claims_persisted")
    material = claim_metrics.get("material_claims_count")
    if material is None:
        material = cost.get("material_claims")

    evidence_count = evidence_metrics.get("validated_count")
    if evidence_count is None:
        evidence_count = cost.get("evidence_items")

    source_count = cost.get("canonical_sources")
    if source_count is None:
        sources = state.get("normalized_sources") or []
        source_count = len(sources)

    verification_count = verification_metrics.get("verifications_created")
    if verification_count is None:
        verification_count = len(state.get("verification_results") or [])

    status, recommendation = _decision_fields(state)
    iterations = state.get("iteration_count")
    if iterations is None:
        iterations = profile.flags.get("iteration_count")

    critic_calls = profile.node_calls.get("critic")

    return CaseMetrics(
        case_id=case.id,
        category=case.category.value,
        mode=case.mode.value,
        route=_route_from_state(state),
        research_depth=case.research_depth,
        wall_time_seconds=wall_time_seconds,
        stage_latencies_s=stage_latencies,
        llm_total_s=llm_total_s,
        search_total_s=search_total_s,
        token_usage=None,
        token_usage_available=False,
        cost=None,
        cost_available=False,
        source_count=int(source_count) if source_count is not None else None,
        evidence_count=int(evidence_count) if evidence_count is not None else None,
        raw_claim_count=int(raw_claims) if raw_claims is not None else None,
        accepted_claim_count=int(accepted) if accepted is not None else None,
        dedup_claim_count=int(accepted) if accepted is not None else None,
        material_claim_count=int(material) if material is not None else None,
        llm_validation_calls=(
            int(claim_metrics["llm_validation_calls"])
            if claim_metrics.get("llm_validation_calls") is not None
            else (
                int(cost["llm_validation_calls"])
                if cost.get("llm_validation_calls") is not None
                else None
            )
        ),
        verification_count=int(verification_count) if verification_count is not None else None,
        research_iterations=int(iterations) if iterations is not None else None,
        critic_node_calls=int(critic_calls) if critic_calls is not None else None,
        decision_status=status,
        recommendation=recommendation,
        error=error,
    )


def enrich_report_from_state(state: dict[str, Any]) -> dict[str, Any]:
    """Optional full latency report (for live artifacts)."""
    return build_latency_report(state)
