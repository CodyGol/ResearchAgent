"""Claim extraction pipeline: extract → validate → normalize → deduplicate → persist."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from domain.models import (
    Claim,
    ClaimEvidenceRelation,
    ClaimEvidenceRelationship,
    ClaimImportance,
    ClaimSupportBasis,
    ClaimType,
    Evidence,
    Source,
)
from services.claim_deduplicator import ClaimDeduplicator
from services.claim_extractor import extract_claims_from_evidence
from services.claim_normalizer import claim_fingerprint, normalize_claim_for_dedup
from services.claim_relevance import (
    ClaimRelevance,
    assess_claim_relevance,
    is_material_claim,
    should_validate_expensively,
)
from services.claim_schemas import CandidateClaimItem
from services.claim_validator import (
    ClaimValidationResult,
    validate_claim_support_deterministic,
    validate_claims_batch,
)
from utils.observability import trace_llm_call

logger = logging.getLogger(__name__)

CLAIM_PROCESSING_MAX_CONCURRENCY = 3

_CLAIM_TYPE_MAP: dict[str, ClaimType] = {
    "factual": ClaimType.FACTUAL,
    "statistical": ClaimType.STATISTICAL,
    "comparative": ClaimType.COMPARATIVE,
    "causal": ClaimType.CAUSAL,
    "predictive": ClaimType.PREDICTIVE,
    "analytical": ClaimType.ANALYTICAL,
    "opinion": ClaimType.OPINION,
    "definitional": ClaimType.DEFINITIONAL,
}


@dataclass
class _PendingRelation:
    fingerprint: str
    evidence_id: int
    reasoning: str


@dataclass
class _PendingCandidate:
    index: int
    candidate: CandidateClaimItem
    relevance: ClaimRelevance


@dataclass
class _ValidatedCandidateResult:
    """LLM-validated (or deterministic-accepted) candidate ready for serial accept."""

    candidate: CandidateClaimItem
    validation: ClaimValidationResult
    relevance: ClaimRelevance


@dataclass
class _EvidenceWorkResult:
    """Per-evidence worker output — extract + cheap filter only (no shared mutation)."""

    evidence_index: int
    evidence_id: int
    candidate_claims_generated: int = 0
    pending_candidates: list[_PendingCandidate] = field(default_factory=list)
    validated_candidates: list[_ValidatedCandidateResult] = field(default_factory=list)
    claims_rejected: int = 0
    claims_rejected_unsupported: int = 0
    claims_rejected_non_direct: int = 0
    claims_rejected_deterministic: int = 0
    claims_rejected_relevance: int = 0
    extraction_failures: int = 0
    validation_failures: int = 0
    extraction_llm_calls: int = 0
    llm_validation_calls: int = 0
    validation_batches: int = 0
    llm_validation_rejected: int = 0
    extract_latency_ms: float = 0.0
    validation_latency_ms: float = 0.0
    failures: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ClaimExtractionMetrics:
    """Observability metrics for claim extraction pass."""

    evidence_items_processed: int = 0
    candidate_claims_generated: int = 0
    claims_accepted: int = 0
    claims_rejected: int = 0
    claims_rejected_unsupported: int = 0
    claims_rejected_non_direct: int = 0
    claims_rejected_deterministic: int = 0
    claims_rejected_relevance: int = 0
    duplicate_claims_merged: int = 0
    unique_claims_persisted: int = 0
    material_claims_count: int = 0
    importance_high: int = 0
    importance_medium: int = 0
    importance_low: int = 0
    extraction_failures: int = 0
    validation_failures: int = 0
    extraction_llm_calls: int = 0
    llm_validation_calls: int = 0
    validation_batches: int = 0
    evidence_with_zero_claims: int = 0
    claim_processing_max_concurrency: int = CLAIM_PROCESSING_MAX_CONCURRENCY
    claim_processing_peak_concurrency: int = 0
    claim_prevalidate_exact_dedup_enabled: bool = True
    claim_prevalidate_exact_dedup_hits: int = 0
    claim_validation_calls_avoided: int = 0
    claim_provenance_merges: int = 0
    claims_new: int = 0
    claims_merged_existing: int = 0
    new_claim_ids: list[int] = field(default_factory=list)
    provenance_touched_claim_ids: list[int] = field(default_factory=list)
    # S1f decomposition (observability only — no behavioral change)
    claim_candidates_after_filter: int = 0
    claim_exact_dedup_leaders: int = 0
    claim_exact_dedup_followers: int = 0
    claim_extract_wall_ms: float = 0.0
    claim_validation_wall_ms: float = 0.0
    claim_serial_accept_ms: float = 0.0
    claim_extract_peak_concurrency: int = 0
    claim_validation_peak_concurrency: int = 0
    claim_validation_rejected: int = 0
    claim_task_profiles: list[dict[str, Any]] = field(default_factory=list)
    processing_time_ms: float = 0.0
    model_name: str = ""
    failures: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        claims_per_evidence = (
            round(self.claims_accepted / self.evidence_items_processed, 2)
            if self.evidence_items_processed
            else 0.0
        )
        return {
            "evidence_items_processed": self.evidence_items_processed,
            "candidate_claims_generated": self.candidate_claims_generated,
            "claims_accepted": self.claims_accepted,
            "claims_rejected": self.claims_rejected,
            "claims_rejected_unsupported": self.claims_rejected_unsupported,
            "claims_rejected_non_direct": self.claims_rejected_non_direct,
            "claims_rejected_deterministic": self.claims_rejected_deterministic,
            "claims_rejected_relevance": self.claims_rejected_relevance,
            "duplicate_claims_merged": self.duplicate_claims_merged,
            "unique_claims_persisted": self.unique_claims_persisted,
            "material_claims_count": self.material_claims_count,
            "importance_high": self.importance_high,
            "importance_medium": self.importance_medium,
            "importance_low": self.importance_low,
            "extraction_failures": self.extraction_failures,
            "validation_failures": self.validation_failures,
            "extraction_llm_calls": self.extraction_llm_calls,
            "llm_validation_calls": self.llm_validation_calls,
            "validation_batches": self.validation_batches,
            "evidence_with_zero_claims": self.evidence_with_zero_claims,
            "claim_processing_max_concurrency": self.claim_processing_max_concurrency,
            "claim_processing_peak_concurrency": self.claim_processing_peak_concurrency,
            "claim_prevalidate_exact_dedup_enabled": self.claim_prevalidate_exact_dedup_enabled,
            "claim_prevalidate_exact_dedup_hits": self.claim_prevalidate_exact_dedup_hits,
            "claim_validation_calls_avoided": self.claim_validation_calls_avoided,
            "claim_provenance_merges": self.claim_provenance_merges,
            "claims_new": self.claims_new,
            "claims_merged_existing": self.claims_merged_existing,
            "new_claim_ids": list(self.new_claim_ids),
            "provenance_touched_claim_ids": list(self.provenance_touched_claim_ids),
            "claim_candidates_after_filter": self.claim_candidates_after_filter,
            "claim_exact_dedup_leaders": self.claim_exact_dedup_leaders,
            "claim_exact_dedup_followers": self.claim_exact_dedup_followers,
            "claim_extract_wall_ms": self.claim_extract_wall_ms,
            "claim_validation_wall_ms": self.claim_validation_wall_ms,
            "claim_serial_accept_ms": self.claim_serial_accept_ms,
            "claim_extract_peak_concurrency": self.claim_extract_peak_concurrency,
            "claim_validation_peak_concurrency": self.claim_validation_peak_concurrency,
            "claim_validation_rejected": self.claim_validation_rejected,
            "claim_task_profiles": list(self.claim_task_profiles),
            "claims_per_evidence_item": claims_per_evidence,
            "processing_time_ms": self.processing_time_ms,
            "model_name": self.model_name,
            "failure_count": len(self.failures),
            "failures": list(self.failures),
        }


def _map_claim_type(raw: str) -> ClaimType:
    return _CLAIM_TYPE_MAP.get(raw.lower().strip(), ClaimType.FACTUAL)


def _map_importance(raw: str) -> ClaimImportance:
    try:
        return ClaimImportance(raw.lower().strip())
    except ValueError:
        return ClaimImportance.MEDIUM


def _ensure_evidence_ids(evidence_list: list[Evidence]) -> list[Evidence]:
    result = []
    for i, ev in enumerate(evidence_list):
        if ev.id is None:
            ev = ev.model_copy(update={"id": -(i + 1)})
        result.append(ev)
    return result


def _candidate_to_claim(
    candidate: CandidateClaimItem,
    research_run_id: int,
    *,
    fingerprint: str,
    normalized_key: str,
    validation_reason: str,
    relevance: ClaimRelevance,
    is_material: bool,
) -> Claim:
    return Claim(
        research_run_id=research_run_id,
        text=candidate.claim_text.strip(),
        claim_type=_map_claim_type(candidate.claim_type),
        temporal_scope=candidate.temporal_scope,
        geographic_scope=candidate.geographic_scope,
        raw_value=candidate.raw_value,
        unit=candidate.unit,
        currency=candidate.currency,
        qualifiers=candidate.qualifiers,
        metadata={
            "importance": _map_importance(candidate.importance).value,
            "support_basis": candidate.support_basis.lower(),
            "entities": candidate.entities,
            "fingerprint": fingerprint,
            "normalized_key": normalized_key,
            "validation_reason": validation_reason,
            "relevance": relevance.value,
            "is_material": is_material,
        },
    )


def _accept_claim(
    candidate: CandidateClaimItem,
    validation: ClaimValidationResult,
    relevance: ClaimRelevance,
    *,
    research_run_id: int,
    evidence_id: int,
    deduplicator: ClaimDeduplicator,
    claims_by_fingerprint: dict[str, Claim],
    pending_relations: list[_PendingRelation],
    metrics: ClaimExtractionMetrics,
    seeded_fingerprints: set[str] | None = None,
) -> None:
    normalized_key = normalize_claim_for_dedup(
        candidate.claim_text,
        candidate.temporal_scope,
        candidate.geographic_scope,
    )
    fingerprint = claim_fingerprint(research_run_id, normalized_key)
    material = is_material_claim(relevance)
    seeded = seeded_fingerprints or set()

    with trace_llm_call("claim_deduplicator", "deduplicate_claim"):
        existing = deduplicator.find_canonical(
            candidate.claim_text,
            temporal_scope=candidate.temporal_scope,
            geographic_scope=candidate.geographic_scope,
            fingerprint=fingerprint,
        )

    if existing is not None:
        deduplicator.record_merge()
        metrics.duplicate_claims_merged += 1
        metrics.claim_provenance_merges += 1
        existing_fp = existing.metadata.get("fingerprint", fingerprint)
        if existing_fp in seeded or fingerprint in seeded:
            metrics.claims_merged_existing += 1
            if existing.id is not None:
                if existing.id not in metrics.provenance_touched_claim_ids:
                    metrics.provenance_touched_claim_ids.append(existing.id)
        pending_relations.append(
            _PendingRelation(
                fingerprint=existing_fp,
                evidence_id=evidence_id,
                reasoning=validation.reason,
            )
        )
    else:
        claim = _candidate_to_claim(
            candidate,
            research_run_id,
            fingerprint=fingerprint,
            normalized_key=normalized_key,
            validation_reason=validation.reason,
            relevance=relevance,
            is_material=material,
        )
        claims_by_fingerprint[fingerprint] = claim
        deduplicator.register(fingerprint, claim)
        pending_relations.append(
            _PendingRelation(
                fingerprint=fingerprint,
                evidence_id=evidence_id,
                reasoning=validation.reason,
            )
        )

    metrics.claims_accepted += 1
    if material:
        metrics.material_claims_count += 1
    _increment_importance(metrics, candidate.importance)


def _cheap_filter_candidates(
    candidates: list[CandidateClaimItem],
    evidence: Evidence,
    evidence_id: int,
    research_question: str,
    claim_depth: str,
    result: _EvidenceWorkResult,
) -> list[_PendingCandidate]:
    """Deterministic + relevance pre-filter (existing semantics)."""
    pending_for_batch: list[_PendingCandidate] = []
    for local_idx, candidate in enumerate(candidates, start=1):
        basis = candidate.support_basis.lower().strip()
        if basis != ClaimSupportBasis.DIRECT.value:
            result.claims_rejected += 1
            result.claims_rejected_non_direct += 1
            result.failures.append({
                "evidence_id": evidence_id,
                "failure_type": "non_direct_claim",
                "claim_text": candidate.claim_text[:120],
                "support_basis": basis,
            })
            continue

        det = validate_claim_support_deterministic(
            candidate.claim_text,
            evidence.exact_text,
            support_basis=candidate.support_basis,
        )
        if not det.is_supported:
            result.claims_rejected += 1
            result.claims_rejected_deterministic += 1
            result.claims_rejected_unsupported += 1
            result.failures.append({
                "evidence_id": evidence_id,
                "failure_type": "deterministic_reject",
                "claim_text": candidate.claim_text[:120],
                "reason": det.reason,
            })
            continue

        relevance = assess_claim_relevance(
            candidate, research_question, claim_depth=claim_depth
        )
        if not should_validate_expensively(relevance, claim_depth):
            result.claims_rejected += 1
            result.claims_rejected_relevance += 1
            result.failures.append({
                "evidence_id": evidence_id,
                "failure_type": "relevance_reject",
                "claim_text": candidate.claim_text[:120],
                "relevance": relevance.value,
            })
            continue

        pending_for_batch.append(
            _PendingCandidate(index=local_idx, candidate=candidate, relevance=relevance)
        )
    return pending_for_batch


async def _validate_pending_candidates(
    pending_for_batch: list[_PendingCandidate],
    evidence: Evidence,
    evidence_id: int,
    *,
    llm: Any | None,
    use_llm_validation: bool,
    use_batch_validation: bool,
    result: _EvidenceWorkResult,
) -> list[_ValidatedCandidateResult]:
    """Existing validation semantics; returns validated candidates only."""
    validated: list[_ValidatedCandidateResult] = []
    if not pending_for_batch:
        return validated

    if use_llm_validation and llm is not None:
        if use_batch_validation and len(pending_for_batch) > 1:
            result.validation_batches += 1
            result.llm_validation_calls += 1
            try:
                # Nested outer wrap removed — validate_claims_batch traces itself.
                batch_results = await validate_claims_batch(
                    [
                        (p.index, p.candidate.claim_text)
                        for p in pending_for_batch
                    ],
                    evidence.exact_text,
                    llm=llm,
                )
            except Exception as e:
                result.validation_failures += 1
                result.failures.append({
                    "evidence_id": evidence_id,
                    "failure_type": "batch_validation_error",
                    "error": str(e),
                })
                batch_results = {}
        else:
            batch_results = {}
            for p in pending_for_batch:
                result.llm_validation_calls += 1
                try:
                    from services.claim_validator import validate_claim_support

                    # Nested outer wrap removed — validate_claim_support traces itself.
                    batch_result = await validate_claim_support(
                        p.candidate.claim_text,
                        evidence.exact_text,
                        support_basis=p.candidate.support_basis,
                        llm=llm,
                        use_llm=True,
                    )
                    batch_results[p.index] = batch_result
                except Exception as e:
                    result.validation_failures += 1
                    from domain.models import ClaimSupportStatus

                    batch_results[p.index] = ClaimValidationResult(
                        is_supported=False,
                        status=ClaimSupportStatus.NOT_SUPPORTED_BY_ORIGIN_EVIDENCE,
                        reason=str(e),
                    )

        for p in pending_for_batch:
            validation = batch_results.get(p.index)
            if validation is None:
                validation = validate_claim_support_deterministic(
                    p.candidate.claim_text, evidence.exact_text
                )

            if not validation.is_supported:
                result.claims_rejected += 1
                result.claims_rejected_unsupported += 1
                result.llm_validation_rejected += 1
                result.failures.append({
                    "evidence_id": evidence_id,
                    "failure_type": "unsupported_claim",
                    "claim_text": p.candidate.claim_text[:120],
                    "reason": validation.reason,
                })
                continue

            validated.append(
                _ValidatedCandidateResult(
                    candidate=p.candidate,
                    validation=validation,
                    relevance=p.relevance,
                )
            )
    else:
        for p in pending_for_batch:
            det_ok = validate_claim_support_deterministic(
                p.candidate.claim_text, evidence.exact_text
            )
            validated.append(
                _ValidatedCandidateResult(
                    candidate=p.candidate,
                    validation=det_ok,
                    relevance=p.relevance,
                )
            )

    return validated


async def _process_evidence_unit(
    evidence_index: int,
    evidence: Evidence,
    research_question: str,
    *,
    source: Source | None,
    llm: Any | None,
    claim_depth: str,
    use_llm_validation: bool,
    use_batch_validation: bool,
    semaphore: asyncio.Semaphore,
    in_flight: dict[str, int],
) -> _EvidenceWorkResult:
    """
    Concurrent-safe unit: extract → cheap filters.

    LLM validation and accept/dedup happen after exact-dedup planning (S1b).
    """
    evidence_id = evidence.id
    assert evidence_id is not None
    result = _EvidenceWorkResult(evidence_index=evidence_index, evidence_id=evidence_id)

    async with semaphore:
        in_flight["current"] += 1
        in_flight["peak"] = max(in_flight["peak"], in_flight["current"])
        extract_t0 = time.monotonic()
        try:
            try:
                candidates = await extract_claims_from_evidence(
                    evidence,
                    research_question,
                    source=source,
                    llm=llm,
                    claim_depth=claim_depth,
                )
                result.extraction_llm_calls = 1
            except Exception as e:
                result.extraction_failures = 1
                result.failures.append({
                    "evidence_id": evidence_id,
                    "failure_type": "extraction_error",
                    "error": str(e),
                })
                logger.warning(
                    "Claim extraction failed for evidence %s: %s", evidence_id, e
                )
                return result

            result.candidate_claims_generated = len(candidates)
            result.pending_candidates = _cheap_filter_candidates(
                candidates,
                evidence,
                evidence_id,
                research_question,
                claim_depth,
                result,
            )
            return result
        finally:
            result.extract_latency_ms = (time.monotonic() - extract_t0) * 1000
            in_flight["current"] -= 1


def _exact_key_for_candidate(candidate: CandidateClaimItem) -> str:
    return normalize_claim_for_dedup(
        candidate.claim_text,
        candidate.temporal_scope,
        candidate.geographic_scope,
    )


def _prevalidate_skip_validation() -> ClaimValidationResult:
    from domain.models import ClaimSupportStatus

    return ClaimValidationResult(
        is_supported=True,
        status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
        reason="exact_prevalidate_dedup: reused accepted claim validation",
    )


@dataclass
class _PlannedCandidate:
    work_index: int
    evidence_id: int
    pending: _PendingCandidate
    exact_key: str
    is_leader: bool


def _plan_exact_dedup_roles(
    ordered_results: list[_EvidenceWorkResult],
    *,
    enabled: bool,
    seeded_exact_keys: set[str] | None = None,
) -> list[_PlannedCandidate]:
    """
    First exact-normalized occurrence is the leader (must validate).
    Later exact matches are followers (may skip validation if leader accepted).

    seeded_exact_keys: exact keys already accepted in prior iterations (S1c + S1b).
    Candidates matching a seeded key are followers (skip validation when enabled).
    """
    planned: list[_PlannedCandidate] = []
    seen_keys: set[str] = set(seeded_exact_keys or ())
    for work in ordered_results:
        for pending in work.pending_candidates:
            key = _exact_key_for_candidate(pending.candidate)
            is_leader = True
            if enabled and key in seen_keys:
                is_leader = False
            else:
                seen_keys.add(key)
            planned.append(
                _PlannedCandidate(
                    work_index=work.evidence_index,
                    evidence_id=work.evidence_id,
                    pending=pending,
                    exact_key=key,
                    is_leader=is_leader,
                )
            )
    return planned


def _merge_work_result_into_metrics(
    metrics: ClaimExtractionMetrics,
    work: _EvidenceWorkResult,
) -> None:
    metrics.evidence_items_processed += 1
    metrics.candidate_claims_generated += work.candidate_claims_generated
    metrics.claims_rejected += work.claims_rejected
    metrics.claims_rejected_unsupported += work.claims_rejected_unsupported
    metrics.claims_rejected_non_direct += work.claims_rejected_non_direct
    metrics.claims_rejected_deterministic += work.claims_rejected_deterministic
    metrics.claims_rejected_relevance += work.claims_rejected_relevance
    metrics.extraction_failures += work.extraction_failures
    metrics.validation_failures += work.validation_failures
    metrics.extraction_llm_calls += work.extraction_llm_calls
    metrics.llm_validation_calls += work.llm_validation_calls
    metrics.validation_batches += work.validation_batches
    metrics.failures.extend(work.failures)


async def process_evidence_for_claims(
    validated_evidence: list[Evidence],
    research_question: str,
    research_run_id: int,
    *,
    is_persisted: bool = False,
    sources: list[Source] | None = None,
    llm: Any | None = None,
    model_name: str = "",
    use_llm_validation: bool = True,
    claim_depth: str = "moderate",
    use_batch_validation: bool = True,
    max_concurrency: int = CLAIM_PROCESSING_MAX_CONCURRENCY,
    prevalidate_exact_dedup: bool | None = None,
    existing_claims: list[Claim] | None = None,
    existing_relations: list[ClaimEvidenceRelation] | None = None,
) -> tuple[list[Claim], list[Claim], list[ClaimEvidenceRelation], ClaimExtractionMetrics]:
    """
    Extract, validate, deduplicate, and persist claims from validated evidence.

    Phase 1 (parallel): extract → cheap filter
    Phase 2: plan exact-dedup leaders/followers
    Phase 3 (parallel): LLM-validate leaders only
    Phase 4 (serial): accept leaders; merge follower provenance when leader accepted

    When existing_claims is provided (S1c), the Deduplicator is seeded and IDs are
    preserved; only newly created claims are persisted.

    Returns (all_claims, material_claims, relations, metrics).
    """
    from config import settings
    from db.evidence_repositories import get_claim_repo, is_persistence_enabled

    start = time.monotonic()
    dedup_enabled = (
        settings.claim_prevalidate_exact_dedup
        if prevalidate_exact_dedup is None
        else bool(prevalidate_exact_dedup)
    )
    metrics = ClaimExtractionMetrics(
        model_name=model_name or settings.model_name,
        claim_processing_max_concurrency=max_concurrency,
        claim_prevalidate_exact_dedup_enabled=dedup_enabled,
    )
    deduplicator = ClaimDeduplicator()
    claims_by_fingerprint: dict[str, Claim] = {}
    pending_relations: list[_PendingRelation] = []
    prior_claims = list(existing_claims or [])
    prior_relations = list(existing_relations or [])
    seeded_fingerprints: set[str] = set()
    seeded_exact_keys: set[str] = set()

    for claim in prior_claims:
        fp = claim.metadata.get("fingerprint")
        if not fp:
            continue
        seeded_fingerprints.add(fp)
        claims_by_fingerprint[fp] = claim
        deduplicator.register(fp, claim)
        seeded_exact_keys.add(
            normalize_claim_for_dedup(
                claim.text, claim.temporal_scope, claim.geographic_scope
            )
        )

    sources_by_id: dict[int, Source] = {}
    if sources:
        for source in sources:
            if source.id is not None:
                sources_by_id[source.id] = source

    validated_evidence = _ensure_evidence_ids(validated_evidence)

    work_items: list[tuple[int, Evidence]] = [
        (idx, evidence)
        for idx, evidence in enumerate(validated_evidence)
        if evidence.id is not None
    ]
    evidence_by_id = {ev.id: ev for _, ev in work_items if ev.id is not None}

    semaphore = asyncio.Semaphore(max_concurrency)
    extract_in_flight = {"current": 0, "peak": 0}
    validate_in_flight = {"current": 0, "peak": 0}

    async def _run_extract(idx: int, evidence: Evidence) -> _EvidenceWorkResult:
        return await _process_evidence_unit(
            idx,
            evidence,
            research_question,
            source=sources_by_id.get(evidence.source_id),
            llm=llm,
            claim_depth=claim_depth,
            use_llm_validation=use_llm_validation,
            use_batch_validation=use_batch_validation,
            semaphore=semaphore,
            in_flight=extract_in_flight,
        )

    # Phase 1: bounded concurrent extract + cheap filter.
    extract_t0 = time.monotonic()
    work_results = await asyncio.gather(
        *[_run_extract(idx, evidence) for idx, evidence in work_items]
    )
    metrics.claim_extract_wall_ms = round((time.monotonic() - extract_t0) * 1000, 2)
    metrics.claim_extract_peak_concurrency = extract_in_flight["peak"]
    ordered_results = sorted(work_results, key=lambda r: r.evidence_index)

    # Phase 2: exact-dedup roles (exact key only — never Jaccard).
    planned = _plan_exact_dedup_roles(
        ordered_results,
        enabled=dedup_enabled,
        seeded_exact_keys=seeded_exact_keys if dedup_enabled else None,
    )
    leaders_by_work: dict[int, list[_PendingCandidate]] = {}
    for item in planned:
        if item.is_leader:
            leaders_by_work.setdefault(item.work_index, []).append(item.pending)
            metrics.claim_exact_dedup_leaders += 1
        else:
            metrics.claim_exact_dedup_followers += 1

    metrics.claim_candidates_after_filter = sum(
        len(w.pending_candidates) for w in ordered_results
    )

    # Phase 3: parallel LLM validation for leaders only.
    async def _validate_leaders(work: _EvidenceWorkResult) -> None:
        leaders = leaders_by_work.get(work.evidence_index) or []
        if not leaders:
            return
        evidence = evidence_by_id.get(work.evidence_id)
        if evidence is None:
            return
        async with semaphore:
            validate_in_flight["current"] += 1
            validate_in_flight["peak"] = max(
                validate_in_flight["peak"], validate_in_flight["current"]
            )
            validate_t0 = time.monotonic()
            try:
                work.validated_candidates = await _validate_pending_candidates(
                    leaders,
                    evidence,
                    work.evidence_id,
                    llm=llm,
                    use_llm_validation=use_llm_validation,
                    use_batch_validation=use_batch_validation,
                    result=work,
                )
            finally:
                work.validation_latency_ms = (
                    time.monotonic() - validate_t0
                ) * 1000
                validate_in_flight["current"] -= 1

    validate_t0 = time.monotonic()
    await asyncio.gather(*[_validate_leaders(w) for w in ordered_results])
    metrics.claim_validation_wall_ms = round(
        (time.monotonic() - validate_t0) * 1000, 2
    )
    metrics.claim_validation_peak_concurrency = validate_in_flight["peak"]
    metrics.claim_processing_peak_concurrency = max(
        extract_in_flight["peak"], validate_in_flight["peak"]
    )
    metrics.claim_validation_rejected = sum(
        w.llm_validation_rejected for w in ordered_results
    )

    # Phase 4: serial accept + follower provenance merge.
    accept_t0 = time.monotonic()
    accepted_exact_keys: set[str] = set(seeded_exact_keys)
    for work in ordered_results:
        _merge_work_result_into_metrics(metrics, work)
        claims_from_evidence = 0
        evidence = evidence_by_id.get(work.evidence_id)
        work_plan = [p for p in planned if p.work_index == work.evidence_index]

        for item in work_plan:
            pending = item.pending
            key = item.exact_key

            if item.is_leader:
                matched = next(
                    (
                        v
                        for v in work.validated_candidates
                        if _exact_key_for_candidate(v.candidate) == key
                    ),
                    None,
                )
                if matched is None:
                    continue
                _accept_claim(
                    matched.candidate,
                    matched.validation,
                    matched.relevance,
                    research_run_id=research_run_id,
                    evidence_id=work.evidence_id,
                    deduplicator=deduplicator,
                    claims_by_fingerprint=claims_by_fingerprint,
                    pending_relations=pending_relations,
                    metrics=metrics,
                    seeded_fingerprints=seeded_fingerprints,
                )
                accepted_exact_keys.add(key)
                claims_from_evidence += 1
                continue

            # Follower: skip LLM only when an exact-equivalent claim was accepted.
            if dedup_enabled and key in accepted_exact_keys:
                metrics.claim_prevalidate_exact_dedup_hits += 1
                metrics.claim_validation_calls_avoided += 1
                _accept_claim(
                    pending.candidate,
                    _prevalidate_skip_validation(),
                    pending.relevance,
                    research_run_id=research_run_id,
                    evidence_id=work.evidence_id,
                    deduplicator=deduplicator,
                    claims_by_fingerprint=claims_by_fingerprint,
                    pending_relations=pending_relations,
                    metrics=metrics,
                    seeded_fingerprints=seeded_fingerprints,
                )
                claims_from_evidence += 1
                continue

            # Leader failed: validate this follower against its own evidence.
            if evidence is None:
                continue
            fallback_work = _EvidenceWorkResult(
                evidence_index=work.evidence_index,
                evidence_id=work.evidence_id,
            )
            fallback_validated = await _validate_pending_candidates(
                [pending],
                evidence,
                work.evidence_id,
                llm=llm,
                use_llm_validation=use_llm_validation,
                use_batch_validation=False,
                result=fallback_work,
            )
            metrics.llm_validation_calls += fallback_work.llm_validation_calls
            metrics.validation_batches += fallback_work.validation_batches
            metrics.validation_failures += fallback_work.validation_failures
            metrics.claims_rejected += fallback_work.claims_rejected
            metrics.claims_rejected_unsupported += (
                fallback_work.claims_rejected_unsupported
            )
            metrics.failures.extend(fallback_work.failures)
            for matched in fallback_validated:
                _accept_claim(
                    matched.candidate,
                    matched.validation,
                    matched.relevance,
                    research_run_id=research_run_id,
                    evidence_id=work.evidence_id,
                    deduplicator=deduplicator,
                    claims_by_fingerprint=claims_by_fingerprint,
                    pending_relations=pending_relations,
                    metrics=metrics,
                    seeded_fingerprints=seeded_fingerprints,
                )
                accepted_exact_keys.add(key)
                claims_from_evidence += 1

        if claims_from_evidence == 0:
            metrics.evidence_with_zero_claims += 1

        evidence_obj = evidence_by_id.get(work.evidence_id)
        metrics.claim_task_profiles.append(
            {
                "evidence_id": work.evidence_id,
                "source_id": (
                    evidence_obj.source_id if evidence_obj is not None else None
                ),
                "extract_latency_ms": round(work.extract_latency_ms, 2),
                "validation_latency_ms": round(work.validation_latency_ms, 2),
                "raw_candidates": work.candidate_claims_generated,
                "post_filter_candidates": len(work.pending_candidates),
                "leader_count": len(leaders_by_work.get(work.evidence_index) or []),
                "validation_accepted": len(work.validated_candidates),
                "extraction_llm_calls": work.extraction_llm_calls,
                "llm_validation_calls": work.llm_validation_calls,
                "accepted_from_evidence": claims_from_evidence,
            }
        )

    metrics.claim_serial_accept_ms = round(
        (time.monotonic() - accept_t0) * 1000, 2
    )

    unique_claims = list(claims_by_fingerprint.values())
    material_claims = [
        c for c in unique_claims if c.metadata.get("is_material", False)
    ]
    relations: list[ClaimEvidenceRelation] = []
    new_fingerprints = [
        fp for fp in claims_by_fingerprint if fp not in seeded_fingerprints
    ]

    if unique_claims and is_persistence_enabled() and is_persisted:
        try:
            with trace_llm_call("claim_repository", "persist_claim"):
                repo = get_claim_repo()
                # Persist only newly created claims (idempotent across refine loops).
                claims_to_save = [
                    claims_by_fingerprint[fp] for fp in new_fingerprints
                ]
                fp_to_id: dict[str, int] = {}
                for claim in prior_claims:
                    fp = claim.metadata.get("fingerprint")
                    if fp and claim.id is not None:
                        fp_to_id[fp] = claim.id

                if claims_to_save:
                    saved_claims = await repo.save_claims(claims_to_save)
                    for saved in saved_claims:
                        fp = saved.metadata.get("fingerprint")
                        if fp and saved.id is not None:
                            fp_to_id[fp] = saved.id
                            claims_by_fingerprint[fp] = saved
                else:
                    saved_claims = []

                relation_records = []
                for pending in pending_relations:
                    claim_id = fp_to_id.get(pending.fingerprint)
                    if claim_id is None:
                        continue
                    relation_records.append(
                        ClaimEvidenceRelation(
                            claim_id=claim_id,
                            evidence_id=pending.evidence_id,
                            relationship=ClaimEvidenceRelationship.SUPPORTS,
                            reasoning=pending.reasoning,
                        )
                    )

                new_rels: list[ClaimEvidenceRelation] = []
                if relation_records:
                    with trace_llm_call("claim_repository", "persist_claim_evidence"):
                        new_rels = await repo.save_claim_evidence(relation_records)

                unique_claims = list(claims_by_fingerprint.values())
                material_claims = [
                    c for c in unique_claims if c.metadata.get("is_material", False)
                ]
                from services.incremental_refine import merge_claim_relations

                relations = merge_claim_relations(prior_relations, new_rels)
        except Exception as e:
            logger.warning("Failed to persist claims: %s", e)
            metrics.failures.append({
                "failure_type": "persistence_error",
                "error": str(e),
            })
    else:
        used_ids = {c.id for c in prior_claims if c.id is not None}
        fp_to_id: dict[str, int] = {}
        for fp, claim in list(claims_by_fingerprint.items()):
            if claim.id is not None:
                fp_to_id[fp] = claim.id
                used_ids.add(claim.id)
                continue
            # New claim without id — assign stable temp id
            nid = -1
            while nid in used_ids or nid == 0:
                nid -= 1
            used_ids.add(nid)
            claim = claim.model_copy(update={"id": nid})
            claims_by_fingerprint[fp] = claim
            fp_to_id[fp] = nid

        unique_claims = list(claims_by_fingerprint.values())
        material_claims = [
            c for c in unique_claims if c.metadata.get("is_material", False)
        ]

        new_rels = []
        for pending in pending_relations:
            claim_id = fp_to_id.get(pending.fingerprint)
            if claim_id is None:
                continue
            new_rels.append(
                ClaimEvidenceRelation(
                    claim_id=claim_id,
                    evidence_id=pending.evidence_id,
                    relationship=ClaimEvidenceRelationship.SUPPORTS,
                    reasoning=pending.reasoning,
                )
            )
        from services.incremental_refine import merge_claim_relations

        relations = merge_claim_relations(prior_relations, new_rels)

    # Finalize new-claim tracking after IDs are assigned.
    metrics.new_claim_ids = []
    for fp in new_fingerprints:
        claim = claims_by_fingerprint.get(fp)
        if claim is not None and claim.id is not None:
            metrics.new_claim_ids.append(claim.id)
    metrics.claims_new = len(metrics.new_claim_ids)

    # Recompute material count from final unique set (avoid double-count on merges).
    metrics.unique_claims_persisted = len(unique_claims)
    metrics.material_claims_count = len(material_claims)
    metrics.processing_time_ms = round((time.monotonic() - start) * 1000, 2)

    logger.info(
        "Claim extraction complete: %d accepted (%d material), %d rejected, "
        "%d merged, %d unique, %d extract LLM, %d validation LLM, %d batches, "
        "prevalidate_hits=%d avoided=%d, peak_concurrency=%d/%d (%.0fms)",
        metrics.claims_accepted,
        metrics.material_claims_count,
        metrics.claims_rejected,
        metrics.duplicate_claims_merged,
        metrics.unique_claims_persisted,
        metrics.extraction_llm_calls,
        metrics.llm_validation_calls,
        metrics.validation_batches,
        metrics.claim_prevalidate_exact_dedup_hits,
        metrics.claim_validation_calls_avoided,
        metrics.claim_processing_peak_concurrency,
        metrics.claim_processing_max_concurrency,
        metrics.processing_time_ms,
    )

    return unique_claims, material_claims, relations, metrics


def _increment_importance(metrics: ClaimExtractionMetrics, raw: str) -> None:
    importance = _map_importance(raw)
    if importance == ClaimImportance.HIGH:
        metrics.importance_high += 1
    elif importance == ClaimImportance.LOW:
        metrics.importance_low += 1
    else:
        metrics.importance_medium += 1
