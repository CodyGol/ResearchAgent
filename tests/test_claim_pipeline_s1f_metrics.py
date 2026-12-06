"""S1f instrumentation smoke tests — metrics present, no behavior change."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from domain.models import Evidence, EvidenceType, ExtractionMethod
from services.claim_pipeline import process_evidence_for_claims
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


def _candidate(text: str) -> CandidateClaimItem:
    return CandidateClaimItem(
        claim_text=text,
        claim_type="factual",
        importance="high",
        support_basis="direct",
    )


@pytest.mark.asyncio
async def test_s1f_phase_walls_and_task_profiles_present():
    by_id = {
        1: [_candidate("Alpha revenue grew twenty percent year over year.")],
        2: [_candidate("Beta revenue grew twenty percent year over year.")],
    }
    texts = {
        1: "Alpha revenue grew twenty percent year over year.",
        2: "Beta revenue grew twenty percent year over year.",
    }
    evidence = [_evidence(i, texts[i]) for i in (1, 2)]

    mock = MagicMock()
    structured = MagicMock()

    async def ainvoke(messages):
        content = messages[-1]["content"] if messages else ""
        for eid, claims in by_id.items():
            if f"Evidence ID: {eid}" in content:
                return ClaimExtractionOutput(claims=claims)
        return ClaimExtractionOutput(claims=by_id[1])

    structured.ainvoke = ainvoke
    mock.with_structured_output = MagicMock(return_value=structured)

    with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
        claims, _, _, metrics = await process_evidence_for_claims(
            evidence,
            "What is revenue growth?",
            research_run_id=1,
            llm=mock,
            use_llm_validation=False,
            max_concurrency=2,
        )

    assert len(claims) == 2
    assert metrics.claim_extract_wall_ms >= 0
    assert metrics.claim_validation_wall_ms >= 0
    assert metrics.claim_serial_accept_ms >= 0
    assert metrics.claim_candidates_after_filter >= 1
    assert metrics.claim_exact_dedup_leaders >= 1
    assert metrics.claim_extract_peak_concurrency <= 2
    assert len(metrics.claim_task_profiles) == 2
    d = metrics.to_dict()
    assert "claim_extract_wall_ms" in d
    assert "claim_task_profiles" in d
