"""Tests for S1b exact pre-validation claim dedup."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from domain.models import Evidence, EvidenceType, ExtractionMethod, Source, SourceQuality, SourceType
from services.claim_normalizer import normalize_claim_for_dedup
from services.claim_pipeline import process_evidence_for_claims
from services.claim_schemas import CandidateClaimItem, ClaimExtractionOutput
from services.claim_validator import ClaimValidationResult
from domain.models import ClaimSupportStatus


def _evidence(eid: int, text: str, source_id: int | None = None) -> Evidence:
    return Evidence(
        id=eid,
        source_id=source_id or eid,
        research_run_id=1,
        exact_text=text,
        evidence_type=EvidenceType.DIRECT_QUOTE,
        extraction_method=ExtractionMethod.LLM,
        is_validated=True,
    )


def _source(sid: int, domain: str) -> Source:
    return Source(
        id=sid,
        research_run_id=1,
        url=f"https://{domain}/x",
        title=domain,
        content="",
        content_hash=f"h-{sid}",
        source_type=SourceType.WEB,
        source_quality=SourceQuality.REPUTABLE_SECONDARY,
        metadata={"domain": domain},
    )


def _candidate(text: str, **kwargs) -> CandidateClaimItem:
    return CandidateClaimItem(
        claim_text=text,
        claim_type=kwargs.get("claim_type", "factual"),
        importance=kwargs.get("importance", "high"),
        support_basis="direct",
        temporal_scope=kwargs.get("temporal_scope"),
        geographic_scope=kwargs.get("geographic_scope"),
    )


def _extraction_llm(by_eid: dict[int, list[CandidateClaimItem]]) -> MagicMock:
    mock = MagicMock()
    structured = MagicMock()

    async def ainvoke(messages):
        content = messages[-1]["content"] if messages else ""
        for eid, claims in by_eid.items():
            if f"Evidence ID: {eid}" in content:
                return ClaimExtractionOutput(claims=claims)
        first = next(iter(by_eid.values()))
        return ClaimExtractionOutput(claims=first)

    structured.ainvoke = ainvoke
    mock.with_structured_output = MagicMock(return_value=structured)
    return mock


class TestNormalizationSafety:
    def test_whitespace_and_trailing_punct_dedup(self):
        a = normalize_claim_for_dedup("  Water boils at 100 °C at standard pressure.  ")
        b = normalize_claim_for_dedup("water boils at 100 °c at standard pressure")
        assert a == b

    def test_numbers_do_not_dedup(self):
        a = normalize_claim_for_dedup("Revenue grew 10%.")
        b = normalize_claim_for_dedup("Revenue grew 20%.")
        assert a != b

    def test_negation_does_not_dedup(self):
        a = normalize_claim_for_dedup("X supports feature Y.")
        b = normalize_claim_for_dedup("X does not support feature Y.")
        assert a != b

    def test_reversed_comparison_does_not_dedup(self):
        a = normalize_claim_for_dedup("A is faster than B.")
        b = normalize_claim_for_dedup("B is faster than A.")
        assert a != b


class TestExactPrevalidateDedup:
    @pytest.mark.asyncio
    async def test_exact_duplicate_skips_redundant_validation(self):
        text = "Water boils at 100 C at standard pressure."
        evidence = [
            _evidence(1, text, source_id=1),
            _evidence(2, text, source_id=2),
        ]
        sources = [_source(1, "a.example"), _source(2, "b.example")]
        llm = _extraction_llm({
            1: [_candidate(text)],
            2: [_candidate(text)],
        })

        validation_calls = {"n": 0}
        real_validate = None

        async def counting_validate(claims, evidence_text, *, llm=None):
            validation_calls["n"] += 1
            return {
                idx: ClaimValidationResult(
                    is_supported=True,
                    status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                    reason="ok",
                )
                for idx, _ in claims
            }

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            with patch(
                "services.claim_pipeline.validate_claims_batch",
                side_effect=counting_validate,
            ):
                with patch(
                    "services.claim_validator.validate_claim_support",
                    new_callable=AsyncMock,
                ) as single:
                    async def count_single(*args, **kwargs):
                        validation_calls["n"] += 1
                        return ClaimValidationResult(
                            is_supported=True,
                            status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                            reason="ok",
                        )

                    single.side_effect = count_single
                    claims, _, relations, metrics = await process_evidence_for_claims(
                        evidence,
                        "At what temperature does water boil?",
                        research_run_id=1,
                        sources=sources,
                        llm=llm,
                        use_llm_validation=True,
                        use_batch_validation=False,
                        prevalidate_exact_dedup=True,
                    )

        assert len(claims) == 1
        assert len(relations) == 2
        assert {r.evidence_id for r in relations} == {1, 2}
        assert metrics.llm_validation_calls == 1
        assert metrics.claim_prevalidate_exact_dedup_hits == 1
        assert metrics.claim_validation_calls_avoided == 1
        assert metrics.claim_provenance_merges >= 1

    @pytest.mark.asyncio
    async def test_safe_normalized_duplicate(self):
        e1 = "Python requests library is widely used for HTTP."
        e2 = "  Python requests library is widely used for HTTP!  "
        claim = "Python requests library is widely used for HTTP."
        evidence = [_evidence(1, e1), _evidence(2, e2)]
        llm = _extraction_llm({
            1: [_candidate(claim)],
            2: [_candidate(claim + "!")],
        })

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, relations, metrics = await process_evidence_for_claims(
                evidence,
                "Is the Python requests library widely used?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=True,
            )

        assert len(claims) == 1
        assert len(relations) == 2
        assert metrics.claim_prevalidate_exact_dedup_hits == 1

    @pytest.mark.asyncio
    async def test_numeric_difference_not_deduped(self):
        evidence = [
            _evidence(1, "Revenue grew 10% in 2024."),
            _evidence(2, "Revenue grew 20% in 2024."),
        ]
        llm = _extraction_llm({
            1: [_candidate("Revenue grew 10% in 2024.")],
            2: [_candidate("Revenue grew 20% in 2024.")],
        })
        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, relations, metrics = await process_evidence_for_claims(
                evidence,
                "How much did revenue grow?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=True,
            )
        assert len(claims) == 2
        assert len(relations) == 2
        assert metrics.claim_prevalidate_exact_dedup_hits == 0

    @pytest.mark.asyncio
    async def test_negation_not_deduped(self):
        evidence = [
            _evidence(1, "Product X supports feature Y in the enterprise plan."),
            _evidence(2, "Product X does not support feature Y in the enterprise plan."),
        ]
        llm = _extraction_llm({
            1: [_candidate("Product X supports feature Y.")],
            2: [_candidate("Product X does not support feature Y.")],
        })
        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, _, metrics = await process_evidence_for_claims(
                evidence,
                "Does X support Y?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=True,
            )
        assert len(claims) == 2
        assert metrics.claim_prevalidate_exact_dedup_hits == 0

    @pytest.mark.asyncio
    async def test_reversed_comparison_not_deduped(self):
        evidence = [
            _evidence(1, "Model A is faster than Model B on benchmark Z."),
            _evidence(2, "Model B is faster than Model A on benchmark Z."),
        ]
        llm = _extraction_llm({
            1: [_candidate("Model A is faster than Model B.")],
            2: [_candidate("Model B is faster than Model A.")],
        })
        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, _, metrics = await process_evidence_for_claims(
                evidence,
                "Which model is faster?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=True,
            )
        assert len(claims) == 2
        assert metrics.claim_prevalidate_exact_dedup_hits == 0

    @pytest.mark.asyncio
    async def test_three_evidence_provenance_preserved(self):
        text = "HTTP status code 404 means Not Found."
        evidence = [_evidence(i, text, source_id=i) for i in (1, 2, 3)]
        sources = [_source(i, f"d{i}.example") for i in (1, 2, 3)]
        llm = _extraction_llm({i: [_candidate(text)] for i in (1, 2, 3)})
        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            claims, _, relations, metrics = await process_evidence_for_claims(
                evidence,
                "What does HTTP 404 mean?",
                research_run_id=1,
                sources=sources,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=True,
            )
        assert len(claims) == 1
        assert len(relations) == 3
        assert {r.evidence_id for r in relations} == {1, 2, 3}
        assert metrics.claim_prevalidate_exact_dedup_hits == 2
        assert metrics.claim_validation_calls_avoided == 2

    @pytest.mark.asyncio
    async def test_no_duplicates_unchanged(self):
        evidence = [
            _evidence(1, "Alpha fact is clearly stated here."),
            _evidence(2, "Beta fact is clearly stated here."),
        ]
        llm = _extraction_llm({
            1: [_candidate("Alpha fact is clearly stated here.")],
            2: [_candidate("Beta fact is clearly stated here.")],
        })
        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            on_claims, _, on_rels, on_m = await process_evidence_for_claims(
                evidence,
                "What facts are known?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=True,
            )
            off_claims, _, off_rels, off_m = await process_evidence_for_claims(
                evidence,
                "What facts are known?",
                research_run_id=1,
                llm=llm,
                use_llm_validation=False,
                prevalidate_exact_dedup=False,
            )
        assert [c.text for c in on_claims] == [c.text for c in off_claims]
        assert [(r.claim_id, r.evidence_id) for r in on_rels] == [
            (r.claim_id, r.evidence_id) for r in off_rels
        ]
        assert on_m.claim_prevalidate_exact_dedup_hits == 0
        assert off_m.claim_prevalidate_exact_dedup_hits == 0

    @pytest.mark.asyncio
    async def test_failed_leader_does_not_grant_follower_acceptance(self):
        """Follower must not inherit acceptance if leader validation failed."""
        text = "Obscure unsupported claim about widget Z."
        # Evidence does not contain the claim → deterministic/LLM reject for leader.
        evidence = [
            _evidence(1, "Completely unrelated sentence about weather."),
            _evidence(2, "Obscure unsupported claim about widget Z appears here."),
        ]
        llm = _extraction_llm({
            1: [_candidate(text)],
            2: [_candidate(text)],
        })

        async def reject_then_ok(claim_text, evidence_text, **kwargs):
            if "weather" in evidence_text:
                return ClaimValidationResult(
                    is_supported=False,
                    status=ClaimSupportStatus.NOT_SUPPORTED_BY_ORIGIN_EVIDENCE,
                    reason="not in evidence",
                )
            return ClaimValidationResult(
                is_supported=True,
                status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                reason="ok",
            )

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            with patch(
                "services.claim_pipeline.validate_claim_support_deterministic",
                side_effect=lambda claim_text, evidence_text, **kw: ClaimValidationResult(
                    is_supported=True,
                    status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                    reason="det ok",
                ),
            ):
                with patch(
                    "services.claim_validator.validate_claim_support",
                    new_callable=AsyncMock,
                    side_effect=reject_then_ok,
                ):
                    # Also patch the import path used inside _validate_pending_candidates
                    with patch(
                        "services.claim_validator.validate_claim_support",
                        new_callable=AsyncMock,
                        side_effect=reject_then_ok,
                    ):
                        claims, _, relations, metrics = await process_evidence_for_claims(
                            evidence,
                            "What about widget Z?",
                            research_run_id=1,
                            llm=llm,
                            use_llm_validation=True,
                            use_batch_validation=False,
                            prevalidate_exact_dedup=True,
                            claim_depth="broad",
                        )

        # Cheap filter uses deterministic which we patched to always pass.
        # Leader LLM rejects; follower should validate against evidence 2 and accept.
        assert len(claims) == 1
        assert all(r.evidence_id == 2 for r in relations)
        assert metrics.claim_prevalidate_exact_dedup_hits == 0

    @pytest.mark.asyncio
    async def test_flag_off_does_not_skip_validation(self):
        text = "Duplicate proposition text for validation counting."
        evidence = [_evidence(1, text), _evidence(2, text)]
        llm = _extraction_llm({1: [_candidate(text)], 2: [_candidate(text)]})
        calls = {"n": 0}

        async def counting_single(claim_text, evidence_text, **kwargs):
            calls["n"] += 1
            return ClaimValidationResult(
                is_supported=True,
                status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                reason="ok",
            )

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            with patch(
                "services.claim_validator.validate_claim_support",
                new_callable=AsyncMock,
                side_effect=counting_single,
            ):
                _, _, _, metrics = await process_evidence_for_claims(
                    evidence,
                    "What is the proposition?",
                    research_run_id=1,
                    llm=llm,
                    use_llm_validation=True,
                    use_batch_validation=False,
                    prevalidate_exact_dedup=False,
                )

        assert metrics.claim_prevalidate_exact_dedup_hits == 0
        assert metrics.llm_validation_calls == 2
        assert calls["n"] == 2

    @pytest.mark.asyncio
    async def test_ab_efficiency_table_fixture(self):
        text = "HTTP status code 404 means Not Found."
        evidence = [_evidence(i, text) for i in (1, 2, 3)]
        llm = _extraction_llm({i: [_candidate(text)] for i in (1, 2, 3)})

        async def always_ok(claim_text, evidence_text, **kwargs):
            return ClaimValidationResult(
                is_supported=True,
                status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                reason="ok",
            )

        with patch("db.evidence_repositories.is_persistence_enabled", return_value=False):
            with patch(
                "services.claim_validator.validate_claim_support",
                new_callable=AsyncMock,
                side_effect=always_ok,
            ):
                _, _, rel_off, m_off = await process_evidence_for_claims(
                    evidence,
                    "What does 404 mean?",
                    research_run_id=1,
                    llm=llm,
                    use_llm_validation=True,
                    use_batch_validation=False,
                    prevalidate_exact_dedup=False,
                )
                _, _, rel_on, m_on = await process_evidence_for_claims(
                    evidence,
                    "What does 404 mean?",
                    research_run_id=1,
                    llm=llm,
                    use_llm_validation=True,
                    use_batch_validation=False,
                    prevalidate_exact_dedup=True,
                )

        assert m_off.candidate_claims_generated == m_on.candidate_claims_generated == 3
        assert m_off.unique_claims_persisted == m_on.unique_claims_persisted == 1
        assert len(rel_off) == len(rel_on) == 3
        assert m_off.llm_validation_calls == 3
        assert m_on.llm_validation_calls == 1
        assert m_on.claim_validation_calls_avoided == 2
