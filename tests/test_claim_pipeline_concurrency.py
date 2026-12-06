"""Tests for bounded claim-pipeline concurrency (Optimization 1)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from domain.models import Evidence, EvidenceType, ExtractionMethod
from services.claim_pipeline import (
    CLAIM_PROCESSING_MAX_CONCURRENCY,
    process_evidence_for_claims,
)
from services.claim_schemas import CandidateClaimItem, ClaimExtractionOutput


def _evidence(eid: int, text: str) -> Evidence:
    return Evidence(
        id=eid,
        source_id=eid,
        research_run_id=1,
        exact_text=text,
        evidence_type=EvidenceType.DIRECT_QUOTE,
        extraction_method=ExtractionMethod.LLM,
        is_validated=True,
    )


def _candidate(text: str, importance: str = "high") -> CandidateClaimItem:
    return CandidateClaimItem(
        claim_text=text,
        claim_type="factual",
        importance=importance,
        support_basis="direct",
    )


def _extraction_llm(by_evidence_id: dict[int, list[CandidateClaimItem]]) -> MagicMock:
    mock = MagicMock()
    structured = MagicMock()

    async def ainvoke(messages):
        content = messages[-1]["content"] if messages else ""
        for eid, claims in by_evidence_id.items():
            if f"Evidence ID: {eid}" in content:
                return ClaimExtractionOutput(claims=claims)
        # Fallback
        first = next(iter(by_evidence_id.values()))
        return ClaimExtractionOutput(claims=first)

    structured.ainvoke = ainvoke
    mock.with_structured_output = MagicMock(return_value=structured)
    return mock


class TestStableOrderingUnderOutOfOrderCompletion:
    @pytest.mark.asyncio
    async def test_accept_order_follows_evidence_index_not_completion(self):
        delays = {1: 0.05, 2: 0.005, 3: 0.02}
        finish_order: list[int] = []

        by_id = {
            1: [_candidate("Claim from evidence one about revenue growth.")],
            2: [_candidate("Claim from evidence two about revenue growth.")],
            3: [_candidate("Claim from evidence three about revenue growth.")],
        }
        texts = {
            1: "Claim from evidence one about revenue growth.",
            2: "Claim from evidence two about revenue growth.",
            3: "Claim from evidence three about revenue growth.",
        }
        evidence = [_evidence(i, texts[i]) for i in (1, 2, 3)]

        mock = MagicMock()
        structured = MagicMock()

        async def ainvoke(messages):
            content = messages[-1]["content"] if messages else ""
            eid = None
            for candidate_id in (1, 2, 3):
                if f"Evidence ID: {candidate_id}" in content:
                    eid = candidate_id
                    break
            assert eid is not None
            await asyncio.sleep(delays[eid])
            finish_order.append(eid)
            return ClaimExtractionOutput(claims=by_id[eid])

        structured.ainvoke = ainvoke
        mock.with_structured_output = MagicMock(return_value=structured)

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, relations, metrics = await process_evidence_for_claims(
                evidence,
                "What is the revenue outlook?",
                research_run_id=1,
                llm=mock,
                use_llm_validation=False,
            )

        assert finish_order[0] == 2
        assert set(finish_order) == {1, 2, 3}
        assert [c.text for c in claims] == [
            "Claim from evidence one about revenue growth.",
            "Claim from evidence two about revenue growth.",
            "Claim from evidence three about revenue growth.",
        ]
        assert [r.evidence_id for r in relations] == [1, 2, 3]
        assert metrics.claim_processing_peak_concurrency <= CLAIM_PROCESSING_MAX_CONCURRENCY


class TestSemanticEquivalenceOrdering:
    @pytest.mark.asyncio
    async def test_concurrent_matches_serial_max_concurrency_one(self):
        by_id = {
            1: [_candidate("Alpha fact is stated clearly in evidence.")],
            2: [_candidate("Beta fact is stated clearly in evidence.")],
        }
        evidence = [
            _evidence(1, "Alpha fact is stated clearly in evidence."),
            _evidence(2, "Beta fact is stated clearly in evidence."),
        ]
        llm = _extraction_llm(by_id)

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims_conc, mat_conc, rel_conc, _ = await process_evidence_for_claims(
                evidence,
                "What facts are known?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                max_concurrency=3,
            )
            claims_ser, mat_ser, rel_ser, _ = await process_evidence_for_claims(
                evidence,
                "What facts are known?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                max_concurrency=1,
            )

        assert [c.text for c in claims_conc] == [c.text for c in claims_ser]
        assert [c.text for c in mat_conc] == [c.text for c in mat_ser]
        assert [(r.claim_id, r.evidence_id) for r in rel_conc] == [
            (r.claim_id, r.evidence_id) for r in rel_ser
        ]


class TestFailureSemantics:
    @pytest.mark.asyncio
    async def test_one_extraction_failure_does_not_abort_others(self):
        evidence = [
            _evidence(1, "First evidence text is present here."),
            _evidence(2, "Second evidence text is present here."),
        ]

        mock = MagicMock()
        structured = MagicMock()

        async def ainvoke(messages):
            content = messages[-1]["content"] if messages else ""
            if "Evidence ID: 1" in content:
                raise ValueError("boom")
            return ClaimExtractionOutput(
                claims=[_candidate("Second evidence text is present here.")]
            )

        structured.ainvoke = ainvoke
        mock.with_structured_output = MagicMock(return_value=structured)

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, relations, metrics = await process_evidence_for_claims(
                evidence,
                "What is stated?",
                research_run_id=1,
                llm=mock,
                use_llm_validation=False,
            )

        assert metrics.extraction_failures == 1
        assert len(claims) == 1
        assert relations[0].evidence_id == 2

    @pytest.mark.asyncio
    async def test_validation_batch_failure_falls_back_deterministically(self):
        evidence = [
            _evidence(
                1,
                "Revenue grew 10 percent in 2024 according to the filing.",
            )
        ]
        llm = _extraction_llm({
            1: [
                _candidate("Revenue grew 10 percent in 2024 according to the filing."),
                _candidate("Revenue grew 10 percent in 2024 according to the filing again."),
            ]
        })

        with (
            patch("db.evidence_repositories.is_persistence_enabled", return_value=False),
            patch(
                "services.claim_pipeline.validate_claims_batch",
                new=AsyncMock(side_effect=RuntimeError("validator down")),
            ),
        ):
            claims, _, _, metrics = await process_evidence_for_claims(
                evidence,
                "How did revenue change?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=True,
                use_batch_validation=True,
            )

        assert metrics.validation_failures == 1
        # Batch failure → empty batch_results → deterministic fallback per candidate.
        assert metrics.claims_accepted >= 1 or metrics.claims_rejected_unsupported >= 1
        assert isinstance(claims, list)


class TestSemaphoreBound:
    @pytest.mark.asyncio
    async def test_peak_concurrency_never_exceeds_three(self):
        evidence = [
            _evidence(i, f"Evidence number {i} contains a clear factual statement.")
            for i in range(1, 8)
        ]
        by_id = {
            i: [_candidate(f"Evidence number {i} contains a clear factual statement.")]
            for i in range(1, 8)
        }

        in_flight = {"current": 0, "peak": 0}
        mock = MagicMock()
        structured = MagicMock()

        async def ainvoke(messages):
            content = messages[-1]["content"] if messages else ""
            eid = next(i for i in range(1, 8) if f"Evidence ID: {i}" in content)
            in_flight["current"] += 1
            in_flight["peak"] = max(in_flight["peak"], in_flight["current"])
            await asyncio.sleep(0.02)
            in_flight["current"] -= 1
            return ClaimExtractionOutput(claims=by_id[eid])

        structured.ainvoke = ainvoke
        mock.with_structured_output = MagicMock(return_value=structured)

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            _, _, _, metrics = await process_evidence_for_claims(
                evidence,
                "What statements exist?",
                research_run_id=1,
                llm=mock,
                use_llm_validation=False,
                max_concurrency=3,
            )

        assert in_flight["peak"] <= 3
        assert metrics.claim_processing_peak_concurrency <= 3
        assert metrics.claim_processing_max_concurrency == 3
        assert metrics.extraction_llm_calls == 7


class TestSerialDedupUnderConcurrency:
    @pytest.mark.asyncio
    async def test_duplicate_candidates_resolve_during_serial_accept(self):
        text = "Max Verstappen won the 2023 Formula One World Championship."
        evidence = [
            _evidence(1, text),
            _evidence(2, text),
        ]
        llm = _extraction_llm({
            1: [_candidate(text)],
            2: [_candidate(text)],
        })

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, relations, metrics = await process_evidence_for_claims(
                evidence,
                "Who won the 2023 Formula 1 World Championship?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
            )

        assert len(claims) == 1
        assert len(relations) == 2
        assert relations[0].claim_id == relations[1].claim_id
        assert metrics.duplicate_claims_merged >= 1
