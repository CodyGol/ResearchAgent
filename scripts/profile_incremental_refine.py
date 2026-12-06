"""Controlled A/B microbench for S1c incremental vs full-replay Critic loops.

Compares expensive work on a deterministic two-round fixture (mocked LLM).
Round 0: sources A+B. Round 1: sources A+B+C (C is new).
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

from domain.models import ClaimSupportStatus, Evidence, EvidenceType, ExtractionMethod, Source, SourceQuality, SourceType
from services.claim_pipeline import process_evidence_for_claims
from services.claim_schemas import CandidateClaimItem, ClaimExtractionOutput
from services.claim_validator import ClaimValidationResult
from services.claim_verification import verify_material_claims
from services.incremental_refine import (
    detect_affected_claim_ids,
    merge_evidence,
    merge_sources_preserving_ids,
)


@dataclass
class WorkCounters:
    evidence_source_passes: int = 0
    claim_evidence_items: int = 0
    validation_calls: int = 0
    verify_batches: int = 0
    wall_ms: float = 0.0
    claims: int = 0
    relations: int = 0


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _source(sid: int, url: str, content: str, domain: str) -> Source:
    return Source(
        id=sid,
        research_run_id=1,
        url=url,
        title=url,
        content=content,
        content_hash=_hash(content),
        source_type=SourceType.WEB,
        source_quality=SourceQuality.REPUTABLE_SECONDARY,
        metadata={"domain": domain, "canonical_url": url},
    )


def _evidence(eid: int, sid: int, text: str) -> Evidence:
    return Evidence(
        id=eid,
        source_id=sid,
        research_run_id=1,
        exact_text=text,
        normalized_text=text.lower(),
        evidence_type=EvidenceType.DIRECT_QUOTE,
        extraction_method=ExtractionMethod.LLM,
        is_validated=True,
        metadata={"fingerprint": _hash(f"{sid}:{text.lower()}")},
    )


def _candidate(text: str) -> CandidateClaimItem:
    return CandidateClaimItem(
        claim_text=text,
        claim_type="factual",
        importance="high",
        support_basis="direct",
    )


def _extraction_llm(by_eid: dict[int, list[CandidateClaimItem]]) -> MagicMock:
    mock = MagicMock()
    structured = MagicMock()

    async def ainvoke(messages):
        content = messages[-1]["content"] if messages else ""
        for eid, claims in by_eid.items():
            if f"Evidence ID: {eid}" in content:
                return ClaimExtractionOutput(claims=claims)
        return ClaimExtractionOutput(claims=next(iter(by_eid.values())))

    structured.ainvoke = ainvoke
    mock.with_structured_output = MagicMock(return_value=structured)
    return mock


TEXT_A = "Company X reported revenue of $10 billion in 2024."
TEXT_B = "Company X reported revenue of $10 billion in 2024 according to filings."
TEXT_C = "Company X did not report $10 billion; revenue was $8 billion in 2024."
CLAIM_X = "Company X reported revenue of $10 billion in 2024."
CLAIM_Y = "Company X revenue was $8 billion in 2024."


def _ok_validation(*_a, **_k) -> ClaimValidationResult:
    return ClaimValidationResult(
        is_supported=True,
        status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
        reason="ok",
    )


async def _round(
    *,
    sources: list[Source],
    evidence: list[Evidence],
    existing_claims=None,
    existing_relations=None,
    candidate_evidence=None,
    verify_claims=None,
) -> tuple[WorkCounters, list, list, list]:
    """One evidence→claims→verify pass with mocked LLM validation."""
    c = WorkCounters()
    llm_map = {}
    for ev in evidence:
        if ev.id == 30:
            llm_map[ev.id] = [_candidate(CLAIM_Y)]
        else:
            llm_map[ev.id] = [_candidate(CLAIM_X)]
    llm = _extraction_llm(llm_map)

    val_calls = {"n": 0}

    async def counting_validate_batch(claims, *a, **k):
        val_calls["n"] += len(claims)
        return [_ok_validation() for _ in claims]

    async def counting_validate_one(claim_text, evidence_text, **k):
        val_calls["n"] += 1
        return _ok_validation()

    with (
        patch(
            "services.claim_pipeline.validate_claims_batch",
            new_callable=AsyncMock,
            side_effect=counting_validate_batch,
        ),
        patch(
            "services.claim_validator.validate_claim_support",
            new_callable=AsyncMock,
            side_effect=counting_validate_one,
        ),
    ):
        claims, material, rels, metrics = await process_evidence_for_claims(
            evidence,
            "What was Company X revenue in 2024?",
            research_run_id=1,
            sources=sources,
            llm=llm,
            use_llm_validation=True,
            prevalidate_exact_dedup=True,
            existing_claims=existing_claims,
            existing_relations=existing_relations,
        )

    c.evidence_source_passes = len(sources)  # caller sets for evidence stage
    c.claim_evidence_items = metrics.evidence_items_processed
    c.validation_calls = val_calls["n"]
    # Prefer pipeline metric when available
    if metrics.llm_validation_calls:
        c.validation_calls = metrics.llm_validation_calls

    async def counting_classify(claim, candidates, *, llm):
        from services.claim_verification_schemas import ClaimEvidenceAssessment

        out = []
        for ev in candidates:
            if "$8" in ev.exact_text or "did not" in ev.exact_text.lower():
                out.append(
                    ClaimEvidenceAssessment(
                        evidence_id=ev.id or 0,
                        relationship="contradicts",
                        reasoning="conflict",
                        classification_mode="llm",
                    )
                )
            else:
                out.append(
                    ClaimEvidenceAssessment(
                        evidence_id=ev.id or 0,
                        relationship="supports",
                        reasoning="support",
                        classification_mode="llm",
                    )
                )
        return out

    to_verify = verify_claims if verify_claims is not None else material
    with patch(
        "services.claim_verification._classify_batch_llm",
        side_effect=counting_classify,
    ):
        _verifs, new_rels, vmetrics = await verify_material_claims(
            to_verify,
            # full evidence pool for aggregation
            evidence if candidate_evidence is None else (
                # when delta verify, still need full list for by_id — pass all via sources caller
                evidence
            ),
            sources,
            rels,
            research_run_id=1,
            llm=MagicMock(),
            use_llm=True,
            candidate_evidence=candidate_evidence,
        )

    # Fix: when incremental, evidence for by_id must be full set — handled by caller
    c.verify_batches = vmetrics.llm_batches
    c.claims = len(claims)
    c.relations = len(rels) + len(new_rels)
    return c, claims, material, rels + new_rels


async def run_full_replay_total() -> WorkCounters:
    """
    Full-replay Critic loop: round0 processes A+B; round1 reprocesses A+B+C.
    """
    t0 = time.perf_counter()
    total = WorkCounters()

    s_a = _source(1, "https://a.example/r", TEXT_A, "a.example")
    s_b = _source(2, "https://b.example/r", TEXT_B, "b.example")
    s_c = _source(3, "https://c.example/r", TEXT_C, "c.example")
    ev_a = _evidence(10, 1, TEXT_A)
    ev_b = _evidence(20, 2, TEXT_B)
    ev_c = _evidence(30, 3, TEXT_C)

    # Round 0
    c0, _, _, _ = await _round(
        sources=[s_a, s_b],
        evidence=[ev_a, ev_b],
    )
    total.evidence_source_passes += 2
    total.claim_evidence_items += c0.claim_evidence_items
    total.validation_calls += c0.validation_calls
    total.verify_batches += c0.verify_batches

    # Round 1 full replay
    c1, claims, _, rels = await _round(
        sources=[s_a, s_b, s_c],
        evidence=[ev_a, ev_b, ev_c],
    )
    total.evidence_source_passes += 3
    total.claim_evidence_items += c1.claim_evidence_items
    total.validation_calls += c1.validation_calls
    total.verify_batches += c1.verify_batches
    total.claims = c1.claims
    total.relations = c1.relations
    total.wall_ms = (time.perf_counter() - t0) * 1000
    return total


async def run_incremental_total() -> WorkCounters:
    """
    Incremental: round0 A+B; round1 only C (delta), seeded claims, affected verify.
    """
    t0 = time.perf_counter()
    total = WorkCounters()

    s_a = _source(1, "https://a.example/r", TEXT_A, "a.example")
    s_b = _source(2, "https://b.example/r", TEXT_B, "b.example")
    s_c = _source(3, "https://c.example/r", TEXT_C, "c.example")
    ev_a = _evidence(10, 1, TEXT_A)
    ev_b = _evidence(20, 2, TEXT_B)
    ev_c = _evidence(30, 3, TEXT_C)

    # Round 0
    c0, claims0, material0, rels0 = await _round(
        sources=[s_a, s_b],
        evidence=[ev_a, ev_b],
    )
    total.evidence_source_passes += 2
    total.claim_evidence_items += c0.claim_evidence_items
    total.validation_calls += c0.validation_calls
    total.verify_batches += c0.verify_batches

    # Round 1 delta
    delta = merge_sources_preserving_ids([s_a, s_b], [s_a, s_b, s_c])
    merged_ev, truly_new = merge_evidence([ev_a, ev_b], [ev_c])
    assert len(delta.to_process) == 1
    assert len(truly_new) == 1
    total.evidence_source_passes += len(delta.to_process)

    llm_map = {30: [_candidate(CLAIM_Y)]}
    llm = _extraction_llm(llm_map)
    val_calls = {"n": 0}

    async def counting_validate_one(claim_text, evidence_text, **k):
        val_calls["n"] += 1
        return _ok_validation()

    async def counting_validate_batch(claims, *a, **k):
        val_calls["n"] += len(claims)
        return [_ok_validation() for _ in claims]

    with (
        patch(
            "services.claim_pipeline.validate_claims_batch",
            new_callable=AsyncMock,
            side_effect=counting_validate_batch,
        ),
        patch(
            "services.claim_validator.validate_claim_support",
            new_callable=AsyncMock,
            side_effect=counting_validate_one,
        ),
    ):
        claims1, material1, rels1, m1 = await process_evidence_for_claims(
            truly_new,
            "What was Company X revenue in 2024?",
            research_run_id=1,
            sources=delta.merged,
            llm=llm,
            use_llm_validation=True,
            prevalidate_exact_dedup=True,
            existing_claims=claims0,
            existing_relations=rels0,
        )

    total.claim_evidence_items += m1.evidence_items_processed
    total.validation_calls += m1.llm_validation_calls or val_calls["n"]

    affected = detect_affected_claim_ids(
        material_claims=material1,
        new_claim_ids=set(m1.new_claim_ids),
        provenance_touched_ids=set(m1.provenance_touched_claim_ids),
        new_evidence=truly_new,
        all_evidence=merged_ev,
        sources=delta.merged,
        origin_relations=rels1,
    )
    to_verify = [c for c in material1 if c.id in affected]

    async def counting_classify(claim, candidates, *, llm):
        from services.claim_verification_schemas import ClaimEvidenceAssessment

        out = []
        for ev in candidates:
            if "$8" in ev.exact_text or "did not" in ev.exact_text.lower():
                out.append(
                    ClaimEvidenceAssessment(
                        evidence_id=ev.id or 0,
                        relationship="contradicts",
                        reasoning="conflict",
                        classification_mode="llm",
                    )
                )
        return out

    with patch(
        "services.claim_verification._classify_batch_llm",
        side_effect=counting_classify,
    ):
        _v, new_rels, vmetrics = await verify_material_claims(
            to_verify,
            merged_ev,
            delta.merged,
            rels1,
            research_run_id=1,
            llm=MagicMock(),
            use_llm=True,
            candidate_evidence=truly_new,
        )

    total.verify_batches += vmetrics.llm_batches
    total.claims = len(claims1)
    total.relations = len(rels1) + len(new_rels)
    total.wall_ms = (time.perf_counter() - t0) * 1000
    return total


def _pct(old: float, new: float) -> str:
    if old == 0:
        return "n/a"
    return f"{((new - old) / old) * 100:.1f}%"


async def main() -> None:
    full = await run_full_replay_total()
    incr = await run_incremental_total()

    rows = [
        ("Evidence source passes", full.evidence_source_passes, incr.evidence_source_passes),
        ("Claim extract (ev items)", full.claim_evidence_items, incr.claim_evidence_items),
        ("Validation LLM calls", full.validation_calls, incr.validation_calls),
        ("Verify LLM batches", full.verify_batches, incr.verify_batches),
        ("Wall time (ms)", round(full.wall_ms, 1), round(incr.wall_ms, 1)),
        ("Final claims", full.claims, incr.claims),
        ("Final relations", full.relations, incr.relations),
    ]

    print("S1c controlled A/B — two-round Critic loop (A,B then +C)")
    print("Full replay: round1 reprocesses A+B+C")
    print("Incremental: round1 processes C only + affected verify")
    print()
    print(f"{'Metric':<28} {'Full Replay':>12} {'Incremental':>12} {'Change':>10}")
    print("-" * 66)
    for name, f, i in rows:
        if name.startswith("Final"):
            change = "—"
        else:
            change = _pct(float(f), float(i))
        print(f"{name:<28} {f:>12} {i:>12} {change:>10}")


if __name__ == "__main__":
    asyncio.run(main())
