"""Evidence extractor node: extract and validate evidence from sources."""

import logging

from services.evidence_context import assign_evidence_ids
from services.evidence_pipeline import process_sources_for_evidence
from services.incremental_refine import (
    IncrementalMetrics,
    ensure_evidence_stable_ids,
    is_incremental_refine_enabled,
    merge_evidence,
    source_identity_key,
    update_cost_with_incremental,
)
from services.research_sufficiency import prioritize_sources
from state import AgentState

logger = logging.getLogger(__name__)


async def evidence_extractor_node(state: AgentState) -> AgentState:
    """
    Extract, validate, and persist evidence from normalized sources.

    Respects evidence budget caps for simple questions.
    When INCREMENTAL_REFINE is on and iteration > 0, extracts only new/changed sources
    and merges into existing validated_evidence.
    """
    sources = state.get("normalized_sources") or []
    run_id = state.get("research_run_id")
    query = state.get("user_query", "")

    classification = state.get("query_classification") or {}
    budget = classification.get("research_budget", {})
    max_evidence = budget.get("max_evidence_items")
    prioritize_auth = budget.get("prioritize_authoritative", False)

    if run_id is None:
        logger.warning("No research_run_id — skipping evidence extraction")
        state["validated_evidence"] = []
        state["evidence_metrics"] = None
        state["current_node"] = "claim_extractor"
        return state

    if not sources:
        logger.info("No sources available for evidence extraction")
        state["validated_evidence"] = []
        state["evidence_metrics"] = {"sources_processed": 0, "validated_count": 0}
        state["current_node"] = "claim_extractor"
        return state

    if prioritize_auth:
        sources = prioritize_sources(sources, authoritative_first=True)

    iteration = state.get("iteration_count", 0)
    existing_evidence = list(state.get("validated_evidence") or [])
    processed_keys = set(state.get("processed_source_keys") or [])
    incr_on = (
        is_incremental_refine_enabled()
        and iteration > 0
        and bool(existing_evidence or processed_keys)
    )

    sources_to_process = sources
    skipped_count = 0
    if incr_on:
        delta_keys = state.get("incremental_sources_to_process_keys")
        if delta_keys is not None:
            delta_key_set = set(delta_keys)
            sources_to_process = [
                s for s in sources if source_identity_key(s) in delta_key_set
            ]
            skipped_count = len(sources) - len(sources_to_process)
        else:
            # Fallback: process sources whose identity key is not yet processed
            sources_to_process = [
                s for s in sources if source_identity_key(s) not in processed_keys
            ]
            skipped_count = len(sources) - len(sources_to_process)

    if incr_on and not sources_to_process:
        # No new sources — reuse existing evidence entirely
        validated = assign_evidence_ids(ensure_evidence_stable_ids(existing_evidence))
        if max_evidence and len(validated) > max_evidence:
            validated = validated[:max_evidence]
        state["validated_evidence"] = validated
        state["evidence_metrics"] = {
            "sources_processed": 0,
            "validated_count": len(validated),
            "incremental_skipped_all": True,
        }
        state["incremental_new_evidence_ids"] = []
        incr = IncrementalMetrics(
            incremental_processing_enabled=True,
            research_iteration=iteration,
            sources_total=len(sources),
            sources_skipped_existing=skipped_count,
            evidence_total=len(validated),
            evidence_new=0,
            evidence_reused=len(validated),
        )
        prior = state.get("incremental_metrics") or {}
        incr.sources_new = int(prior.get("sources_new", 0) or 0)
        incr.sources_reprocess = int(prior.get("sources_reprocess", 0) or 0)
        state["incremental_metrics"] = incr.to_dict()
        state["cost_metrics"] = update_cost_with_incremental(
            state.get("cost_metrics"), incr
        )
        cost = state.get("cost_metrics") or {}
        cost["evidence_items"] = len(validated)
        state["cost_metrics"] = cost
        state["current_node"] = "claim_extractor"
        logger.info(
            "Evidence extractor (incremental): skipped all %d sources; reused %d evidence",
            skipped_count,
            len(validated),
        )
        return state

    newly_extracted, metrics = await process_sources_for_evidence(
        sources=sources_to_process,
        research_question=query,
        research_run_id=run_id,
        is_persisted=state.get("is_run_persisted", False),
    )

    if incr_on:
        merged, truly_new = merge_evidence(existing_evidence, newly_extracted)
        validated = assign_evidence_ids(ensure_evidence_stable_ids(merged))
        new_ids = [e.id for e in truly_new if e.id is not None]
        id_set = set(new_ids)
        state["incremental_new_evidence_ids"] = [
            e.id for e in validated if e.id in id_set
        ]
        reused = len(validated) - len(truly_new)
        incr = IncrementalMetrics(
            incremental_processing_enabled=True,
            research_iteration=iteration,
            sources_total=len(sources),
            sources_new=len(sources_to_process),
            sources_skipped_existing=skipped_count,
            evidence_total=len(validated),
            evidence_new=len(truly_new),
            evidence_reused=reused,
        )
        prior = state.get("incremental_metrics") or {}
        if prior.get("sources_new") is not None:
            incr.sources_new = int(prior.get("sources_new", incr.sources_new) or 0)
            incr.sources_reprocess = int(prior.get("sources_reprocess", 0) or 0)
            incr.sources_skipped_existing = int(
                prior.get("sources_skipped_existing", skipped_count) or skipped_count
            )
        state["incremental_metrics"] = incr.to_dict()
        state["cost_metrics"] = update_cost_with_incremental(
            state.get("cost_metrics"), incr
        )
    else:
        validated = assign_evidence_ids(ensure_evidence_stable_ids(newly_extracted))
        state["incremental_new_evidence_ids"] = [
            e.id for e in validated if e.id is not None
        ]

    # Cap evidence items per budget
    if max_evidence and len(validated) > max_evidence:
        validated = validated[:max_evidence]
        metrics.validated_count = len(validated)

    # Track processed source keys (union)
    new_processed = set(processed_keys)
    for s in sources_to_process:
        new_processed.add(source_identity_key(s))
    # On full (non-incremental) pass, all current sources are processed
    if not incr_on:
        new_processed = {source_identity_key(s) for s in sources}
    state["processed_source_keys"] = sorted(new_processed)

    state["validated_evidence"] = validated
    state["evidence_metrics"] = metrics.to_dict()
    state["current_node"] = "claim_extractor"

    cost = state.get("cost_metrics") or {}
    cost["evidence_items"] = len(validated)
    cost["evidence_max_concurrency"] = metrics.evidence_max_concurrency
    cost["evidence_peak_concurrency"] = metrics.evidence_peak_concurrency
    cost["evidence_source_task_count"] = metrics.evidence_source_task_count
    cost["evidence_failure_count"] = len(metrics.failures)
    cost["evidence_extraction_wall_ms"] = metrics.processing_time_ms
    state["cost_metrics"] = cost

    logger.info(
        "Evidence extractor: %d validated from %d sources (%d rejected)%s "
        "peak_concurrency=%d/%d",
        metrics.validated_count,
        metrics.sources_processed,
        metrics.rejected_count,
        f" [incremental skipped={skipped_count}]" if incr_on else "",
        metrics.evidence_peak_concurrency,
        metrics.evidence_max_concurrency,
    )

    return state
