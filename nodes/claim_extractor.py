"""Claim extractor node: extract atomic claims from validated evidence."""

import logging

from langchain_anthropic import ChatAnthropic

from config import settings
from services.claim_pipeline import process_evidence_for_claims
from services.incremental_refine import (
    IncrementalMetrics,
    is_incremental_refine_enabled,
    update_cost_with_incremental,
)
from state import AgentState

logger = logging.getLogger(__name__)


def _get_llm():
    return ChatAnthropic(
        model=settings.model_name,
        api_key=settings.anthropic_api_key,
        temperature=0.0,
    )


async def claim_extractor_node(state: AgentState) -> AgentState:
    """
    Extract, validate, deduplicate, and persist claims from validated evidence.

    Uses complexity-based claim depth and batch validation.
    When INCREMENTAL_REFINE is on, processes only newly extracted evidence and
    seeds the Deduplicator from existing accepted claims (S1b-aware).
    """
    evidence = state.get("validated_evidence") or []
    run_id = state.get("research_run_id")
    query = state.get("user_query", "")
    sources = state.get("normalized_sources") or []

    classification = state.get("query_classification") or {}
    budget = classification.get("research_budget", {})
    claim_depth = budget.get("claim_depth", "moderate")

    if run_id is None:
        logger.warning("No research_run_id — skipping claim extraction")
        state["validated_claims"] = []
        state["material_claims"] = []
        state["claim_evidence_relations"] = []
        state["claim_metrics"] = None
        state["current_node"] = "claim_verifier"
        return state

    if not evidence:
        logger.info("No validated evidence available for claim extraction")
        state["validated_claims"] = []
        state["material_claims"] = []
        state["claim_evidence_relations"] = []
        state["claim_metrics"] = {
            "evidence_items_processed": 0,
            "claims_accepted": 0,
        }
        state["current_node"] = "claim_verifier"
        return state

    iteration = state.get("iteration_count", 0)
    existing_claims = list(state.get("validated_claims") or [])
    existing_relations = list(state.get("claim_evidence_relations") or [])
    new_evidence_ids = set(state.get("incremental_new_evidence_ids") or [])
    incr_on = (
        is_incremental_refine_enabled()
        and iteration > 0
        and bool(existing_claims)
    )

    evidence_for_claims = evidence
    if incr_on:
        if new_evidence_ids:
            evidence_for_claims = [
                e for e in evidence if e.id is not None and e.id in new_evidence_ids
            ]
        else:
            # No new evidence — skip claim LLM work; preserve state
            state["incremental_new_claim_ids"] = []
            state["incremental_provenance_touched_claim_ids"] = []
            incr = IncrementalMetrics(
                incremental_processing_enabled=True,
                research_iteration=iteration,
                claims_total=len(existing_claims),
                claims_new=0,
                claims_merged_existing=0,
            )
            prior = dict(state.get("incremental_metrics") or {})
            prior.update(incr.to_dict())
            # Preserve evidence/source counters already set
            for k, v in (state.get("incremental_metrics") or {}).items():
                if k.startswith("sources_") or k.startswith("evidence_"):
                    prior[k] = v
            state["incremental_metrics"] = prior
            state["claim_metrics"] = {
                "evidence_items_processed": 0,
                "claims_accepted": 0,
                "unique_claims_persisted": len(existing_claims),
                "material_claims_count": len(state.get("material_claims") or []),
                "incremental_skipped": True,
            }
            state["current_node"] = "claim_verifier"
            logger.info(
                "Claim extractor (incremental): no new evidence; preserved %d claims",
                len(existing_claims),
            )
            return state

    claims, material_claims, relations, metrics = await process_evidence_for_claims(
        validated_evidence=evidence_for_claims,
        research_question=query,
        research_run_id=run_id,
        is_persisted=state.get("is_run_persisted", False),
        sources=sources,
        llm=_get_llm(),
        model_name=settings.model_name,
        use_llm_validation=True,
        claim_depth=claim_depth,
        use_batch_validation=True,
        max_concurrency=settings.claim_processing_max_concurrency,
        existing_claims=existing_claims if incr_on else None,
        existing_relations=existing_relations if incr_on else None,
    )

    state["validated_claims"] = claims
    state["material_claims"] = material_claims
    state["claim_evidence_relations"] = relations
    state["claim_metrics"] = metrics.to_dict()
    state["incremental_new_claim_ids"] = list(metrics.new_claim_ids)
    state["incremental_provenance_touched_claim_ids"] = list(
        metrics.provenance_touched_claim_ids
    )

    if incr_on:
        prior = dict(state.get("incremental_metrics") or {})
        prior["claims_total"] = len(claims)
        prior["claims_new"] = metrics.claims_new
        prior["claims_merged_existing"] = metrics.claims_merged_existing
        prior["incremental_processing_enabled"] = True
        prior["research_iteration"] = iteration
        state["incremental_metrics"] = prior
        state["cost_metrics"] = update_cost_with_incremental(
            state.get("cost_metrics"),
            IncrementalMetrics(
                incremental_processing_enabled=True,
                research_iteration=iteration,
                claims_new=metrics.claims_new,
                claims_merged_existing=metrics.claims_merged_existing,
            ),
        )

    cost = state.get("cost_metrics") or {}
    cost.update({
        "candidate_claims": metrics.candidate_claims_generated,
        "material_claims": metrics.material_claims_count,
        "deterministic_rejects": metrics.claims_rejected_deterministic,
        "relevance_rejects": metrics.claims_rejected_relevance,
        "extraction_llm_calls": cost.get("extraction_llm_calls", 0)
        + metrics.extraction_llm_calls,
        "llm_validation_calls": cost.get("llm_validation_calls", 0)
        + metrics.llm_validation_calls,
        "validation_batches": cost.get("validation_batches", 0)
        + metrics.validation_batches,
        "claim_processing_max_concurrency": metrics.claim_processing_max_concurrency,
        "claim_processing_peak_concurrency": metrics.claim_processing_peak_concurrency,
        "claim_extract_wall_ms": cost.get("claim_extract_wall_ms", 0)
        + metrics.claim_extract_wall_ms,
        "claim_validation_wall_ms": cost.get("claim_validation_wall_ms", 0)
        + metrics.claim_validation_wall_ms,
        "claim_serial_accept_ms": cost.get("claim_serial_accept_ms", 0)
        + metrics.claim_serial_accept_ms,
        "claim_extract_peak_concurrency": max(
            cost.get("claim_extract_peak_concurrency", 0),
            metrics.claim_extract_peak_concurrency,
        ),
        "claim_validation_peak_concurrency": max(
            cost.get("claim_validation_peak_concurrency", 0),
            metrics.claim_validation_peak_concurrency,
        ),
        "claim_candidates_after_filter": cost.get("claim_candidates_after_filter", 0)
        + metrics.claim_candidates_after_filter,
        "claim_exact_dedup_leaders": cost.get("claim_exact_dedup_leaders", 0)
        + metrics.claim_exact_dedup_leaders,
        "claim_exact_dedup_followers": cost.get("claim_exact_dedup_followers", 0)
        + metrics.claim_exact_dedup_followers,
        "claim_validation_rejected": cost.get("claim_validation_rejected", 0)
        + metrics.claim_validation_rejected,
        "claim_task_profiles": (
            list(cost.get("claim_task_profiles") or []) + list(metrics.claim_task_profiles)
        ),
        "claim_prevalidate_exact_dedup_hits": cost.get(
            "claim_prevalidate_exact_dedup_hits", 0
        )
        + metrics.claim_prevalidate_exact_dedup_hits,
        "claim_validation_calls_avoided": cost.get("claim_validation_calls_avoided", 0)
        + metrics.claim_validation_calls_avoided,
        "claim_provenance_merges": cost.get("claim_provenance_merges", 0)
        + metrics.claim_provenance_merges,
    })
    state["cost_metrics"] = cost

    state["current_node"] = "claim_verifier"

    logger.info(
        "Claim extractor: %d unique (%d material) from %d evidence "
        "(%d rejected, %d LLM calls, %d batches, prevalidate_hits=%d)%s",
        metrics.unique_claims_persisted,
        metrics.material_claims_count,
        metrics.evidence_items_processed,
        metrics.claims_rejected,
        metrics.llm_validation_calls,
        metrics.validation_batches,
        metrics.claim_prevalidate_exact_dedup_hits,
        " [incremental]" if incr_on else "",
    )

    return state
