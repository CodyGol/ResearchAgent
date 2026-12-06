"""Cross-source claim verification node."""

import logging

from langchain_anthropic import ChatAnthropic

from config import settings
from services.claim_verification import verify_material_claims
from services.incremental_refine import (
    IncrementalMetrics,
    detect_affected_claim_ids,
    is_incremental_refine_enabled,
    merge_claim_relations,
    merge_verification_results,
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


async def claim_verifier_node(state: AgentState) -> AgentState:
    """
    Verify material claims against cross-source validated evidence.

    Preserves origin SUPPORTS from claim extraction; adds cross-source links.
    When INCREMENTAL_REFINE is on, only new + affected claims are re-verified.
    """
    material_claims = state.get("material_claims") or []
    evidence = state.get("validated_evidence") or []
    sources = state.get("normalized_sources") or []
    origin_relations = state.get("claim_evidence_relations") or []
    run_id = state.get("research_run_id")

    if run_id is None or not material_claims:
        state["verification_results"] = []
        state["verification_metrics"] = {
            "material_claims_processed": 0,
            "skipped": True,
        }
        state["current_node"] = "critic"
        return state

    iteration = state.get("iteration_count", 0)
    existing_verifications = list(state.get("verification_results") or [])
    new_evidence_ids = set(state.get("incremental_new_evidence_ids") or [])
    new_claim_ids = set(state.get("incremental_new_claim_ids") or [])
    provenance_touched = set(
        state.get("incremental_provenance_touched_claim_ids") or []
    )
    incr_on = (
        is_incremental_refine_enabled()
        and iteration > 0
        and bool(existing_verifications or new_claim_ids or new_evidence_ids)
    )

    if incr_on:
        new_evidence = [
            e for e in evidence if e.id is not None and e.id in new_evidence_ids
        ]
        affected = detect_affected_claim_ids(
            material_claims=material_claims,
            new_claim_ids=new_claim_ids,
            provenance_touched_ids=provenance_touched,
            new_evidence=new_evidence,
            all_evidence=evidence,
            sources=sources,
            origin_relations=origin_relations,
        )

        new_claims = [c for c in material_claims if c.id in new_claim_ids]
        affected_existing = [
            c
            for c in material_claims
            if c.id is not None and c.id in affected and c.id not in new_claim_ids
        ]
        skipped = [
            c
            for c in material_claims
            if c.id is not None and c.id not in affected
        ]

        all_new_relations = []
        updated_verifs = []
        metrics_parts = []

        if new_claims:
            # New claims: candidates vs ALL evidence
            v_new, r_new, m_new = await verify_material_claims(
                new_claims,
                evidence,
                sources,
                origin_relations,
                run_id,
                llm=_get_llm(),
                use_llm=True,
            )
            updated_verifs.extend(v_new)
            all_new_relations.extend(r_new)
            metrics_parts.append(m_new)

        if affected_existing:
            # Existing affected: candidates vs NEW evidence only; aggregate over all relations
            v_aff, r_aff, m_aff = await verify_material_claims(
                affected_existing,
                evidence,
                sources,
                origin_relations,
                run_id,
                llm=_get_llm(),
                use_llm=True,
                candidate_evidence=new_evidence,
            )
            updated_verifs.extend(v_aff)
            all_new_relations.extend(r_aff)
            metrics_parts.append(m_aff)

        # Merge metrics
        from services.claim_verification import ClaimVerificationMetrics

        metrics = ClaimVerificationMetrics()
        if metrics_parts:
            metrics.verification_max_concurrency = metrics_parts[
                0
            ].verification_max_concurrency
            metrics.verification_peak_concurrency = max(
                m.verification_peak_concurrency for m in metrics_parts
            )
            for m in metrics_parts:
                metrics.material_claims_processed += m.material_claims_processed
                metrics.cross_source_relations_added += m.cross_source_relations_added
                metrics.deterministic_supports += m.deterministic_supports
                metrics.deterministic_contradicts += m.deterministic_contradicts
                metrics.deterministic_qualifies += m.deterministic_qualifies
                metrics.llm_classifications += m.llm_classifications
                metrics.llm_batches += m.llm_batches
                metrics.supported += m.supported
                metrics.partially_supported += m.partially_supported
                metrics.contradicted += m.contradicted
                metrics.uncertain += m.uncertain
                metrics.unverifiable += m.unverifiable
                metrics.insufficient_evidence += m.insufficient_evidence
                metrics.verification_task_count += m.verification_task_count
                metrics.failures.extend(m.failures)
                metrics.processing_time_ms += m.processing_time_ms
        else:
            metrics.material_claims_processed = 0
            metrics.verification_task_count = 0

        material_ids = [c.id for c in material_claims if c.id is not None]
        verifications = merge_verification_results(
            existing_verifications,
            updated_verifs,
            material_claim_ids=material_ids,
        )
        all_relations = merge_claim_relations(origin_relations, all_new_relations)

        incr = IncrementalMetrics(
            incremental_processing_enabled=True,
            research_iteration=iteration,
            claims_verified_new=len(new_claims),
            claims_reverified_affected=len(affected_existing),
            claims_verification_skipped_unchanged=len(skipped),
            verification_relations_new=len(all_new_relations),
        )
        prior = dict(state.get("incremental_metrics") or {})
        prior.update({
            "claims_verified_new": incr.claims_verified_new,
            "claims_reverified_affected": incr.claims_reverified_affected,
            "claims_verification_skipped_unchanged": (
                incr.claims_verification_skipped_unchanged
            ),
            "verification_relations_new": incr.verification_relations_new,
        })
        state["incremental_metrics"] = prior
        state["cost_metrics"] = update_cost_with_incremental(
            state.get("cost_metrics"), incr
        )

        logger.info(
            "Claim verifier (incremental): verified_new=%d reverified=%d skipped=%d "
            "new_relations=%d",
            len(new_claims),
            len(affected_existing),
            len(skipped),
            len(all_new_relations),
        )
    else:
        verifications, new_relations, metrics = await verify_material_claims(
            material_claims,
            evidence,
            sources,
            origin_relations,
            run_id,
            llm=_get_llm(),
            use_llm=True,
        )
        all_relations = list(origin_relations) + new_relations
        all_new_relations = new_relations

    if state.get("is_run_persisted", False):
        from db.evidence_repositories import (
            VerificationRepository,
            get_claim_repo,
            is_persistence_enabled,
        )

        if is_persistence_enabled():
            try:
                if incr_on:
                    persist_rels = all_new_relations
                    to_save_verifs = updated_verifs
                else:
                    persist_rels = all_new_relations
                    to_save_verifs = verifications

                if persist_rels:
                    claim_repo = get_claim_repo()
                    saved_rels = await claim_repo.save_claim_evidence(persist_rels)
                    if incr_on:
                        all_relations = merge_claim_relations(
                            origin_relations, saved_rels
                        )
                    else:
                        all_relations = list(origin_relations) + saved_rels
                vrepo = VerificationRepository()
                if to_save_verifs:
                    saved_v = await vrepo.save_verifications(to_save_verifs)
                    if incr_on:
                        material_ids = [
                            c.id for c in material_claims if c.id is not None
                        ]
                        verifications = merge_verification_results(
                            existing_verifications,
                            saved_v,
                            material_claim_ids=material_ids,
                        )
                    else:
                        verifications = saved_v
            except Exception as e:
                logger.warning("Failed to persist verification results: %s", e)
                metrics.failures.append({
                    "failure_type": "persistence_error",
                    "error": str(e),
                })

    state["verification_results"] = verifications
    state["claim_evidence_relations"] = all_relations
    state["verification_metrics"] = metrics.to_dict()

    cost = state.get("cost_metrics") or {}
    cost.update({
        "verification_batches": cost.get("verification_batches", 0) + metrics.llm_batches,
        "cross_source_relations": metrics.cross_source_relations_added,
        "claims_supported": metrics.supported,
        "claims_partially_supported": metrics.partially_supported,
        "claims_contradicted": metrics.contradicted,
        "claims_uncertain": metrics.uncertain,
        "verification_max_concurrency": metrics.verification_max_concurrency,
        "verification_peak_concurrency": max(
            cost.get("verification_peak_concurrency", 0),
            metrics.verification_peak_concurrency,
        ),
        "verification_task_count": cost.get("verification_task_count", 0)
        + metrics.verification_task_count,
        "verification_failure_count": len(metrics.failures),
    })
    state["cost_metrics"] = cost
    state["current_node"] = "critic"

    logger.info(
        "Claim verifier: %d material claims, %d cross-source relations, "
        "%d supported, %d partial, %d uncertain, peak_concurrency=%d/%d (%.0fms)",
        metrics.material_claims_processed,
        metrics.cross_source_relations_added,
        metrics.supported,
        metrics.partially_supported,
        metrics.uncertain,
        metrics.verification_peak_concurrency,
        metrics.verification_max_concurrency,
        metrics.processing_time_ms,
    )

    return state
