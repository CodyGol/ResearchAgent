"""Evidence extraction pipeline: extract → validate → deduplicate → persist.

S1e: source-level extract/validate runs under a bounded semaphore; fingerprint
dedup, ordering, and persistence remain serial by original source index.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from domain.models import Evidence, ExtractionMethod, Source
from services.evidence_extractor import extract_candidates_from_source, map_evidence_type
from services.evidence_validator import extract_context, validate_evidence_text
from services.source_normalizer import normalize_claim_text

logger = logging.getLogger(__name__)

# Default when settings are unavailable (tests may pass max_concurrency explicitly).
EVIDENCE_MAX_CONCURRENCY = 3


@dataclass
class EvidenceExtractionMetrics:
    """Observability metrics for a single evidence extraction pass."""

    sources_processed: int = 0
    sources_with_evidence: int = 0
    candidate_count: int = 0
    validated_count: int = 0
    rejected_count: int = 0
    duplicate_count: int = 0
    extraction_failures: int = 0
    validation_failures: int = 0
    processing_time_ms: float = 0.0
    model_name: str = ""
    evidence_max_concurrency: int = EVIDENCE_MAX_CONCURRENCY
    evidence_peak_concurrency: int = 0
    evidence_source_task_count: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sources_processed": self.sources_processed,
            "sources_with_evidence": self.sources_with_evidence,
            "candidate_count": self.candidate_count,
            "validated_count": self.validated_count,
            "rejected_count": self.rejected_count,
            "duplicate_count": self.duplicate_count,
            "extraction_failures": self.extraction_failures,
            "validation_failures": self.validation_failures,
            "processing_time_ms": self.processing_time_ms,
            "model_name": self.model_name,
            "evidence_max_concurrency": self.evidence_max_concurrency,
            "evidence_peak_concurrency": self.evidence_peak_concurrency,
            "evidence_source_task_count": self.evidence_source_task_count,
            "failure_count": len(self.failures),
        }


@dataclass
class _SourceEvidenceWorkResult:
    """Immutable per-source compute result (no shared-state mutation)."""

    source_index: int
    source_id: int
    evidence: list[Evidence] = field(default_factory=list)
    candidate_count: int = 0
    rejected_count: int = 0
    validation_failures: int = 0
    duplicate_count: int = 0
    extraction_failure: bool = False
    empty_content: bool = False
    failures: list[dict[str, Any]] = field(default_factory=list)


def _evidence_fingerprint(source_id: int, normalized_text: str) -> str:
    return hashlib.sha256(f"{source_id}:{normalized_text}".encode()).hexdigest()


def _ensure_source_ids(sources: list[Source]) -> list[Source]:
    """Assign temporary IDs to sources that lack database IDs (transient runs)."""
    result = []
    for i, source in enumerate(sources):
        if source.id is None:
            source = source.model_copy(update={"id": -(i + 1)})
        result.append(source)
    return result


def _default_max_concurrency() -> int:
    try:
        from config import settings

        return int(settings.evidence_max_concurrency)
    except Exception:
        return EVIDENCE_MAX_CONCURRENCY


async def _process_one_source(
    source_index: int,
    source: Source,
    *,
    research_question: str,
    research_run_id: int,
    llm: Any | None,
    semaphore: asyncio.Semaphore,
    in_flight: dict[str, int],
) -> _SourceEvidenceWorkResult:
    """
    Concurrent-safe unit: extract → verbatim-validate → local Evidence list.

    Does NOT mutate shared fingerprint sets, metrics, or persistence.
    """
    assert source.id is not None
    work = _SourceEvidenceWorkResult(source_index=source_index, source_id=source.id)

    async with semaphore:
        in_flight["current"] += 1
        in_flight["peak"] = max(in_flight["peak"], in_flight["current"])
        try:
            if not source.content or not source.content.strip():
                work.empty_content = True
                work.failures.append({
                    "source_id": source.id,
                    "source_url": source.url,
                    "failure_type": "empty_content",
                    "error": "Source has no content to extract from",
                })
                return work

            try:
                candidates = await extract_candidates_from_source(
                    source, research_question, llm=llm
                )
            except Exception as e:
                work.extraction_failure = True
                work.failures.append({
                    "source_id": source.id,
                    "source_url": source.url,
                    "failure_type": "extraction_error",
                    "error": str(e),
                })
                logger.warning(
                    "Evidence extraction failed for source %s (%s): %s",
                    source.id,
                    source.url,
                    e,
                )
                return work

            work.candidate_count = len(candidates)
            local_seen: set[str] = set()

            for candidate in candidates:
                validation = validate_evidence_text(candidate.text, source.content)

                if not validation.is_valid:
                    work.rejected_count += 1
                    work.validation_failures += 1
                    work.failures.append({
                        "source_id": source.id,
                        "source_url": source.url,
                        "failure_type": "validation_rejected",
                        "candidate_text": candidate.text[:120],
                        "match_type": validation.match_type.value,
                        "reason": validation.reason,
                    })
                    logger.info(
                        "Rejected fabricated/invalid evidence from %s: %s",
                        source.url,
                        validation.reason,
                    )
                    continue

                norm_text = (
                    validation.normalized_text
                    or normalize_claim_text(candidate.text)
                )
                fingerprint = _evidence_fingerprint(source.id, norm_text)
                if fingerprint in local_seen:
                    work.duplicate_count += 1
                    continue
                local_seen.add(fingerprint)

                context_before, context_after = extract_context(
                    candidate.text, source.content, context_chars=80
                )

                work.evidence.append(
                    Evidence(
                        source_id=source.id,
                        research_run_id=research_run_id,
                        exact_text=candidate.text,
                        normalized_text=norm_text,
                        locator=candidate.locator,
                        context_before=context_before,
                        context_after=context_after,
                        evidence_type=map_evidence_type(candidate.evidence_type),
                        extraction_method=ExtractionMethod.LLM,
                        match_type=validation.match_type,
                        is_validated=True,
                        metadata={
                            "relevance": candidate.relevance,
                            "llm_context": candidate.context,
                            "content_scope": "search_snippet",
                            "fingerprint": fingerprint,
                            "match_ratio": validation.match_ratio,
                            "validation_reason": validation.reason,
                            "source_url": source.url,
                            "source_title": source.title,
                        },
                    )
                )

            return work
        finally:
            in_flight["current"] -= 1


def _merge_work_into_metrics(
    metrics: EvidenceExtractionMetrics,
    work: _SourceEvidenceWorkResult,
) -> None:
    metrics.sources_processed += 1
    metrics.candidate_count += work.candidate_count
    metrics.rejected_count += work.rejected_count
    metrics.validation_failures += work.validation_failures
    metrics.duplicate_count += work.duplicate_count
    metrics.failures.extend(work.failures)
    if work.extraction_failure:
        metrics.extraction_failures += 1
    if work.evidence:
        metrics.sources_with_evidence += 1


async def process_sources_for_evidence(
    sources: list[Source],
    research_question: str,
    research_run_id: int,
    *,
    is_persisted: bool = False,
    llm: Any | None = None,
    model_name: str = "",
    max_concurrency: int | None = None,
) -> tuple[list[Evidence], EvidenceExtractionMetrics]:
    """
    Extract, validate, deduplicate, and persist evidence from sources.

    Per-source LLM extract + verbatim validation run under a bounded semaphore.
    Fingerprint dedup and Evidence ordering remain serial by original source index.

    Individual source failures do not abort the run.
    """
    from config import settings
    from db.evidence_repositories import get_evidence_repo, is_persistence_enabled

    start = time.monotonic()
    concurrency = max(
        1,
        int(
            max_concurrency
            if max_concurrency is not None
            else _default_max_concurrency()
        ),
    )
    metrics = EvidenceExtractionMetrics(
        model_name=model_name or settings.model_name,
        evidence_max_concurrency=concurrency,
    )

    sources = _ensure_source_ids(sources)
    work_items: list[tuple[int, Source]] = [
        (idx, source)
        for idx, source in enumerate(sources)
        if source.id is not None
    ]
    metrics.evidence_source_task_count = len(work_items)

    if not work_items:
        metrics.processing_time_ms = round((time.monotonic() - start) * 1000, 2)
        return [], metrics

    semaphore = asyncio.Semaphore(concurrency)
    in_flight = {"current": 0, "peak": 0}

    async def _run(idx: int, source: Source) -> _SourceEvidenceWorkResult:
        return await _process_one_source(
            idx,
            source,
            research_question=research_question,
            research_run_id=research_run_id,
            llm=llm,
            semaphore=semaphore,
            in_flight=in_flight,
        )

    work_results = await asyncio.gather(
        *[_run(idx, source) for idx, source in work_items]
    )
    metrics.evidence_peak_concurrency = in_flight["peak"]

    # Deterministic merge: original source order, not completion order.
    ordered = sorted(work_results, key=lambda r: r.source_index)
    validated: list[Evidence] = []
    seen_fingerprints: set[str] = set()

    for work in ordered:
        _merge_work_into_metrics(metrics, work)
        for evidence in work.evidence:
            fingerprint = evidence.metadata.get("fingerprint") or _evidence_fingerprint(
                evidence.source_id,
                evidence.normalized_text or evidence.exact_text,
            )
            if fingerprint in seen_fingerprints:
                metrics.duplicate_count += 1
                continue
            seen_fingerprints.add(fingerprint)
            validated.append(evidence)
            metrics.validated_count += 1

    # --- Persistence (serial) ---
    if validated and is_persistence_enabled() and is_persisted:
        try:
            repo = get_evidence_repo()
            validated = await repo.save_evidence(validated)
            logger.info(
                "Persisted %d evidence records for run %s",
                len(validated),
                research_run_id,
            )
        except Exception as e:
            logger.warning("Failed to persist evidence: %s", e)
            metrics.failures.append({
                "failure_type": "persistence_error",
                "error": str(e),
            })

    metrics.processing_time_ms = round((time.monotonic() - start) * 1000, 2)

    logger.info(
        "Evidence extraction complete: %d validated, %d rejected, %d duplicates, "
        "%d extraction failures, peak_concurrency=%d/%d (%.0fms)",
        metrics.validated_count,
        metrics.rejected_count,
        metrics.duplicate_count,
        metrics.extraction_failures,
        metrics.evidence_peak_concurrency,
        metrics.evidence_max_concurrency,
        metrics.processing_time_ms,
    )

    return validated, metrics
