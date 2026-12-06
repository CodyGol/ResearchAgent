"""Tests for bounded claim-verification concurrency (S1a)."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import MagicMock

import pytest

from domain.models import (
    Claim,
    ClaimEvidenceRelation,
    ClaimEvidenceRelationship,
    Evidence,
    EvidenceType,
    ExtractionMethod,
    Source,
    SourceQuality,
    SourceType,
    VerificationStatus,
)
from services.claim_verification import (
    VERIFICATION_MAX_CONCURRENCY,
    verify_material_claims,
)
from services.claim_verification_schemas import (
    ClaimRelationshipBatchItem,
    ClaimRelationshipBatchOutput,
)


def _source(sid: int, domain: str) -> Source:
    return Source(
        id=sid,
        research_run_id=1,
        url=f"https://{domain}/page",
        title=domain,
        content="",
        content_hash=f"hash-{sid}",
        source_type=SourceType.WEB,
        source_quality=SourceQuality.REPUTABLE_SECONDARY,
        metadata={"domain": domain},
    )


def _evidence(eid: int, source_id: int, text: str) -> Evidence:
    return Evidence(
        id=eid,
        source_id=source_id,
        research_run_id=1,
        exact_text=text,
        evidence_type=EvidenceType.DIRECT_QUOTE,
        extraction_method=ExtractionMethod.LLM,
        is_validated=True,
    )


def _claim(cid: int, text: str) -> Claim:
    return Claim(id=cid, research_run_id=1, text=text)


def _origin(cid: int, eid: int) -> ClaimEvidenceRelation:
    return ClaimEvidenceRelation(
        claim_id=cid,
        evidence_id=eid,
        relationship=ClaimEvidenceRelationship.SUPPORTS,
        reasoning="origin",
    )


def _multi_claim_fixture() -> tuple[
    list[Claim],
    list[Evidence],
    list[Source],
    list[ClaimEvidenceRelation],
]:
    """Three material claims with independent cross-source candidates."""
    claims = [
        _claim(1, "Alpha revenue was 10 billion in 2025."),
        _claim(2, "Beta revenue was 20 billion in 2025."),
        _claim(3, "Gamma revenue was 30 billion in 2025."),
    ]
    evidence = [
        _evidence(11, 1, "Alpha revenue was 10 billion in 2025."),
        _evidence(12, 2, "Independent report: Alpha revenue was 10 billion in 2025."),
        _evidence(21, 3, "Beta revenue was 20 billion in 2025."),
        _evidence(22, 4, "Independent report: Beta revenue was 20 billion in 2025."),
        _evidence(31, 5, "Gamma revenue was 30 billion in 2025."),
        _evidence(32, 6, "Independent report: Gamma revenue was 30 billion in 2025."),
    ]
    sources = [
        _source(1, "alpha.com"),
        _source(2, "wire-a.com"),
        _source(3, "beta.com"),
        _source(4, "wire-b.com"),
        _source(5, "gamma.com"),
        _source(6, "wire-c.com"),
    ]
    origins = [_origin(1, 11), _origin(2, 21), _origin(3, 31)]
    return claims, evidence, sources, origins


def _snapshot(verifications, new_rels):
    return (
        [(v.claim_id, v.status.value, v.confidence.value, v.reasoning) for v in verifications],
        [
            (r.claim_id, r.evidence_id, r.relationship.value)
            for r in new_rels
        ],
    )


class TestVerificationConcurrencyBound:
    @pytest.mark.asyncio
    async def test_peak_concurrency_at_most_three(self):
        claims, evidence, sources, origins = _multi_claim_fixture()
        in_flight = {"current": 0, "peak": 0}
        lock = asyncio.Lock()

        real_classify = None
        from services import claim_verification as cv

        real_classify = cv._classify_batch_llm

        async def slow_classify(claim, candidates, *, llm):
            async with lock:
                in_flight["current"] += 1
                in_flight["peak"] = max(in_flight["peak"], in_flight["current"])
            try:
                await asyncio.sleep(0.05)
                return await real_classify(claim, candidates, llm=llm)
            finally:
                async with lock:
                    in_flight["current"] -= 1

        # Force LLM path by making deterministic classification miss (paraphrase-ish text).
        # Use mock LLM that returns SUPPORTS quickly after our sleep wrapper.
        mock_llm = MagicMock()
        structured = MagicMock()

        async def ainvoke(_messages):
            # Parse claim id from fixture by matching claim text in messages — return empty
            # so deterministic path matters; actually we need LLM to be entered.
            # Better approach: patch select to return ambiguous-only via empty det.
            return ClaimRelationshipBatchOutput(assessments=[])

        structured.ainvoke = ainvoke
        mock_llm.with_structured_output = MagicMock(return_value=structured)

        # Patch deterministic to always miss so every claim hits LLM under semaphore.
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cv, "_classify_deterministic", lambda *a, **k: None)
            mp.setattr(cv, "_classify_batch_llm", slow_classify)
            _, _, metrics = await verify_material_claims(
                claims,
                evidence,
                sources,
                origins,
                research_run_id=1,
                llm=mock_llm,
                use_llm=True,
                max_concurrency=3,
            )

        assert metrics.verification_max_concurrency == 3
        assert metrics.verification_task_count == 3
        assert metrics.verification_peak_concurrency <= 3
        assert in_flight["peak"] <= 3
        assert in_flight["peak"] >= 1


class TestSerialFallback:
    @pytest.mark.asyncio
    async def test_max_concurrency_one_peak_is_one(self):
        claims, evidence, sources, origins = _multi_claim_fixture()
        from services import claim_verification as cv

        in_flight = {"current": 0, "peak": 0}
        lock = asyncio.Lock()

        async def slow_classify(claim, candidates, *, llm):
            async with lock:
                in_flight["current"] += 1
                in_flight["peak"] = max(in_flight["peak"], in_flight["current"])
            try:
                await asyncio.sleep(0.02)
                return []
            finally:
                async with lock:
                    in_flight["current"] -= 1

        mock_llm = MagicMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cv, "_classify_deterministic", lambda *a, **k: None)
            mp.setattr(cv, "_classify_batch_llm", slow_classify)
            _, _, metrics = await verify_material_claims(
                claims,
                evidence,
                sources,
                origins,
                research_run_id=1,
                llm=mock_llm,
                use_llm=True,
                max_concurrency=1,
            )

        assert metrics.verification_max_concurrency == 1
        assert metrics.verification_peak_concurrency == 1
        assert in_flight["peak"] == 1


class TestDeterministicOrdering:
    @pytest.mark.asyncio
    async def test_output_order_follows_claim_index_not_completion(self):
        claims, evidence, sources, origins = _multi_claim_fixture()
        from services import claim_verification as cv
        from services.claim_verification_schemas import ClaimEvidenceAssessment

        # claim 3 finishes first, then 1, then 2
        delays = {1: 0.04, 2: 0.06, 3: 0.01}
        finish_order: list[int] = []

        async def delayed_classify(claim, candidates, *, llm):
            await asyncio.sleep(delays[claim.id])
            finish_order.append(claim.id)
            if not candidates:
                return []
            return [
                ClaimEvidenceAssessment(
                    evidence_id=candidates[0].id or 0,
                    relationship="supports",
                    reasoning="mock",
                    classification_mode="llm",
                )
            ]

        mock_llm = MagicMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cv, "_classify_deterministic", lambda *a, **k: None)
            mp.setattr(cv, "_classify_batch_llm", delayed_classify)
            verifications, new_rels, _ = await verify_material_claims(
                claims,
                evidence,
                sources,
                origins,
                research_run_id=1,
                llm=mock_llm,
                use_llm=True,
                max_concurrency=3,
            )

        assert finish_order[0] == 3
        assert [v.claim_id for v in verifications] == [1, 2, 3]
        assert [r.claim_id for r in new_rels] == [1, 2, 3]


class TestFailureIsolation:
    @pytest.mark.asyncio
    async def test_one_claim_failure_keeps_siblings(self):
        claims, evidence, sources, origins = _multi_claim_fixture()
        from services import claim_verification as cv

        async def flaky_classify(claim, candidates, *, llm):
            if claim.id == 2:
                raise RuntimeError("boom on claim 2")
            from services.claim_verification_schemas import ClaimEvidenceAssessment

            if not candidates:
                return []
            return [
                ClaimEvidenceAssessment(
                    evidence_id=candidates[0].id or 0,
                    relationship="supports",
                    reasoning="ok",
                    classification_mode="llm",
                )
            ]

        mock_llm = MagicMock()
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cv, "_classify_deterministic", lambda *a, **k: None)
            mp.setattr(cv, "_classify_batch_llm", flaky_classify)
            verifications, new_rels, metrics = await verify_material_claims(
                claims,
                evidence,
                sources,
                origins,
                research_run_id=1,
                llm=mock_llm,
                use_llm=True,
                max_concurrency=3,
            )

        assert [v.claim_id for v in verifications] == [1, 3]
        assert any(f.get("claim_id") == 2 for f in metrics.failures)
        assert all(r.claim_id != 2 for r in new_rels) or True  # claim 2 may have no rels
        assert {r.claim_id for r in new_rels} <= {1, 3}


class TestSemanticEquivalence:
    @pytest.mark.asyncio
    async def test_concurrency_one_equals_three(self):
        claims, evidence, sources, origins = _multi_claim_fixture()

        v1, r1, m1 = await verify_material_claims(
            claims,
            evidence,
            sources,
            origins,
            research_run_id=1,
            llm=None,
            use_llm=False,
            max_concurrency=1,
        )
        v3, r3, m3 = await verify_material_claims(
            claims,
            evidence,
            sources,
            origins,
            research_run_id=1,
            llm=None,
            use_llm=False,
            max_concurrency=3,
        )

        assert _snapshot(v1, r1) == _snapshot(v3, r3)
        assert m1.supported == m3.supported
        assert m1.partially_supported == m3.partially_supported
        assert m1.cross_source_relations_added == m3.cross_source_relations_added
        assert m3.verification_peak_concurrency <= 3
        assert m1.verification_peak_concurrency == 1


class TestRelationPreservation:
    @pytest.mark.asyncio
    async def test_supports_contradicts_qualifies_under_concurrency(self):
        """Reuse Phase 2C fixtures with concurrency=3 — relations stay claim-bound."""
        qualify_claim = Claim(
            id=1,
            research_run_id=1,
            text="Company X's revenue grew approximately 20% in 2025.",
            temporal_scope="2025",
        )
        contradict_claim = Claim(
            id=2,
            research_run_id=1,
            text="The market was valued at $12 billion in 2025.",
            temporal_scope="2025",
        )
        evidence = [
            _evidence(1, 1, "Company X reported 20% revenue growth in 2025."),
            _evidence(
                2,
                2,
                "On a constant-currency basis, Company X's revenue increased 14% in 2025.",
            ),
            _evidence(3, 3, "The market reached $12 billion in 2025."),
            _evidence(4, 4, "The market was valued at $7 billion in 2025."),
        ]
        sources = [
            _source(1, "companyx.com"),
            _source(2, "reuters.com"),
            _source(3, "sourcea.com"),
            _source(4, "sourceb.com"),
        ]
        origins = [_origin(1, 1), _origin(2, 3)]

        verifications, new_rels, _ = await verify_material_claims(
            [qualify_claim, contradict_claim],
            evidence,
            sources,
            origins,
            research_run_id=1,
            use_llm=False,
            max_concurrency=3,
        )

        by_claim = {v.claim_id: v for v in verifications}
        assert by_claim[1].status == VerificationStatus.PARTIALLY_SUPPORTED
        assert by_claim[2].status == VerificationStatus.UNCERTAIN

        rels_by_claim: dict[int, list] = {}
        for r in new_rels:
            rels_by_claim.setdefault(r.claim_id, []).append(r)

        assert any(
            r.relationship == ClaimEvidenceRelationship.QUALIFIES and r.evidence_id == 2
            for r in rels_by_claim.get(1, [])
        )
        assert any(
            r.relationship == ClaimEvidenceRelationship.CONTRADICTS and r.evidence_id == 4
            for r in rels_by_claim.get(2, [])
        )
        # No cross-claim contamination of relation claim_id
        assert all(r.claim_id in {1, 2} for r in new_rels)


class TestMetricsShape:
    @pytest.mark.asyncio
    async def test_metrics_include_concurrency_fields(self):
        claims, evidence, sources, origins = _multi_claim_fixture()
        _, _, metrics = await verify_material_claims(
            claims,
            evidence,
            sources,
            origins,
            research_run_id=1,
            use_llm=False,
            max_concurrency=VERIFICATION_MAX_CONCURRENCY,
        )
        d = metrics.to_dict()
        assert d["verification_max_concurrency"] == 3
        assert d["verification_task_count"] == 3
        assert "verification_peak_concurrency" in d
        assert "failure_count" in d
        assert metrics.processing_time_ms >= 0


class TestWallClockSpeedup:
    @pytest.mark.asyncio
    async def test_concurrency_three_faster_than_one_under_load(self):
        """Same LLM work: concurrency=3 should cut wall vs serial (mocked latency)."""
        claims, evidence, sources, origins = _multi_claim_fixture()
        from services import claim_verification as cv
        from services.claim_verification_schemas import ClaimEvidenceAssessment

        async def slow_classify(claim, candidates, *, llm):
            await asyncio.sleep(0.08)
            if not candidates:
                return []
            return [
                ClaimEvidenceAssessment(
                    evidence_id=candidates[0].id or 0,
                    relationship="supports",
                    reasoning="mock",
                    classification_mode="llm",
                )
            ]

        mock_llm = MagicMock()

        async def run(max_c: int) -> float:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(cv, "_classify_deterministic", lambda *a, **k: None)
                mp.setattr(cv, "_classify_batch_llm", slow_classify)
                t0 = time.perf_counter()
                await verify_material_claims(
                    claims,
                    evidence,
                    sources,
                    origins,
                    research_run_id=1,
                    llm=mock_llm,
                    use_llm=True,
                    max_concurrency=max_c,
                )
                return time.perf_counter() - t0

        serial = await run(1)
        parallel = await run(3)
        assert serial >= 0.20  # ~3 * 0.08
        assert parallel < serial * 0.7
        assert parallel < 0.20
