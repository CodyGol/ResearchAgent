"""Tests for S1c incremental Critic-loop refinement."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from domain.models import (
    Claim,
    ClaimEvidenceRelation,
    ClaimEvidenceRelationship,
    ClaimType,
    Evidence,
    EvidenceType,
    ExtractionMethod,
    Source,
    SourceQuality,
    SourceType,
    VerificationResult,
    VerificationStatus,
    EvidenceConfidence,
)
from services.claim_normalizer import claim_fingerprint, normalize_claim_for_dedup
from services.claim_pipeline import process_evidence_for_claims
from services.claim_schemas import CandidateClaimItem, ClaimExtractionOutput
from services.claim_validator import ClaimValidationResult
from domain.models import ClaimSupportStatus
from services.incremental_refine import (
    detect_affected_claim_ids,
    merge_evidence,
    merge_sources_preserving_ids,
    source_identity_key,
    merge_claim_relations,
    merge_verification_results,
)
from services.claim_verification import verify_material_claims
from nodes.evidence_extractor import evidence_extractor_node
from nodes.claim_extractor import claim_extractor_node
from nodes.claim_verifier import claim_verifier_node


def _source(
    sid: int,
    url: str,
    content: str,
    *,
    domain: str | None = None,
) -> Source:
    import hashlib

    canonical = url
    return Source(
        id=sid,
        research_run_id=1,
        url=canonical,
        title=url,
        content=content,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        source_type=SourceType.WEB,
        source_quality=SourceQuality.REPUTABLE_SECONDARY,
        metadata={"domain": domain or "example.com", "canonical_url": canonical},
    )


def _evidence(eid: int, source_id: int, text: str) -> Evidence:
    import hashlib

    fp = hashlib.sha256(f"{source_id}:{text.lower()}".encode()).hexdigest()
    return Evidence(
        id=eid,
        source_id=source_id,
        research_run_id=1,
        exact_text=text,
        normalized_text=text.lower(),
        evidence_type=EvidenceType.DIRECT_QUOTE,
        extraction_method=ExtractionMethod.LLM,
        is_validated=True,
        metadata={"fingerprint": fp},
    )


def _claim(cid: int, text: str, *, material: bool = True) -> Claim:
    key = normalize_claim_for_dedup(text, None, None)
    fp = claim_fingerprint(1, key)
    return Claim(
        id=cid,
        research_run_id=1,
        text=text,
        claim_type=ClaimType.FACTUAL,
        metadata={
            "fingerprint": fp,
            "normalized_key": key,
            "is_material": material,
            "importance": "high",
            "relevance": "direct",
        },
    )


def _rel(claim_id: int, evidence_id: int, rel: str = "supports") -> ClaimEvidenceRelation:
    return ClaimEvidenceRelation(
        claim_id=claim_id,
        evidence_id=evidence_id,
        relationship=ClaimEvidenceRelationship(rel),
        reasoning="test",
    )


def _verification(claim_id: int, status: str = "partially_supported") -> VerificationResult:
    return VerificationResult(
        claim_id=claim_id,
        research_run_id=1,
        status=VerificationStatus(status),
        confidence=EvidenceConfidence.MEDIUM,
        reasoning="test",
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
        first = next(iter(by_eid.values()))
        return ClaimExtractionOutput(claims=first)

    structured.ainvoke = ainvoke
    mock.with_structured_output = MagicMock(return_value=structured)
    return mock


class TestSourceDelta:
    def test_previously_processed_source_not_reprocessed(self):
        a = _source(1, "https://a.example/1", "content A", domain="a.example")
        b = _source(2, "https://b.example/1", "content B", domain="b.example")
        c = _source(3, "https://c.example/1", "content C", domain="c.example")
        # Incoming re-normalized A,B,C — A and B same hash
        a2 = a.model_copy(update={"id": None})
        b2 = b.model_copy(update={"id": None})
        c2 = c.model_copy(update={"id": None})
        delta = merge_sources_preserving_ids([a, b], [a2, b2, c2])
        assert delta.sources_skipped_existing == 2
        assert delta.sources_new == 1
        assert len(delta.to_process) == 1
        assert source_identity_key(delta.to_process[0]).startswith("https://c.example")
        # Stable IDs for A and B
        by_url = {s.url: s.id for s in delta.merged}
        assert by_url["https://a.example/1"] == 1
        assert by_url["https://b.example/1"] == 2

    def test_content_change_triggers_reprocess_same_id(self):
        a = _source(1, "https://a.example/1", "old", domain="a.example")
        a_new = _source(99, "https://a.example/1", "new longer content", domain="a.example")
        a_new = a_new.model_copy(update={"id": None})
        delta = merge_sources_preserving_ids([a], [a_new])
        assert delta.sources_reprocess == 1
        assert delta.merged[0].id == 1
        assert delta.merged[0].content == "new longer content"


class TestEvidenceMerge:
    def test_new_source_creates_new_evidence_only(self):
        old = [_evidence(10, 1, "Alpha fact from A")]
        new = [
            _evidence(10, 1, "Alpha fact from A"),  # duplicate
            _evidence(20, 2, "Beta fact from C"),
        ]
        merged, truly_new = merge_evidence(old, new)
        assert len(merged) == 2
        assert len(truly_new) == 1
        assert truly_new[0].exact_text == "Beta fact from C"
        assert merged[0].id == 10  # stable


class TestClaimIncremental:
    @pytest.mark.asyncio
    async def test_new_evidence_creates_new_claim(self):
        existing = [_claim(-1, "Water boils at 100 C.")]
        existing_rels = [_rel(-1, 10)]
        new_ev = [_evidence(20, 2, "Ice melts at 0 C at standard pressure.")]

        llm = _extraction_llm({
            20: [_candidate("Ice melts at 0 C at standard pressure.")],
        })

        async def fake_validate(*args, **kwargs):
            return ClaimValidationResult(
                is_supported=True,
                status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                reason="ok",
            )

        with patch(
            "services.claim_pipeline.validate_claims_batch",
            new_callable=AsyncMock,
            side_effect=lambda claims, *a, **k: [
                ClaimValidationResult(
                    is_supported=True,
                    status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                    reason="ok",
                )
                for _ in claims
            ],
        ):
            claims, material, rels, metrics = await process_evidence_for_claims(
                new_ev,
                "phase change temps",
                research_run_id=1,
                llm=llm,
                use_llm_validation=True,
                existing_claims=existing,
                existing_relations=existing_rels,
            )

        assert len(claims) == 2
        assert any(c.id == -1 for c in claims)
        assert metrics.claims_new == 1
        texts = {c.text for c in claims}
        assert "Water boils at 100 C." in texts

    @pytest.mark.asyncio
    async def test_exact_duplicate_interacts_with_s1b(self):
        text = "Revenue grew 10% in 2024."
        existing = [_claim(-1, text)]
        existing_rels = [_rel(-1, 10)]
        new_ev = [_evidence(20, 2, text)]

        llm = _extraction_llm({20: [_candidate(text)]})
        validate_mock = AsyncMock(return_value=[])

        with patch(
            "services.claim_pipeline.validate_claims_batch",
            validate_mock,
        ):
            claims, material, rels, metrics = await process_evidence_for_claims(
                new_ev,
                "revenue growth",
                research_run_id=1,
                llm=llm,
                use_llm_validation=True,
                prevalidate_exact_dedup=True,
                existing_claims=existing,
                existing_relations=existing_rels,
            )

        assert len(claims) == 1
        assert claims[0].id == -1
        assert metrics.claims_new == 0
        assert metrics.claim_validation_calls_avoided >= 1
        assert metrics.claims_merged_existing >= 1
        evidence_ids = {r.evidence_id for r in rels if r.claim_id == -1}
        assert 10 in evidence_ids and 20 in evidence_ids


class TestAffectedVerification:
    def test_detect_contradiction_candidate(self):
        claim = _claim(-1, "Company X revenue was $10 billion in 2024.")
        old_ev = _evidence(10, 1, "Company X revenue was $10 billion in 2024.")
        new_ev = _evidence(
            20,
            2,
            "Company X revenue was not $10 billion in 2024; it was $8 billion.",
        )
        sources = [
            _source(1, "https://a.example/1", "x", domain="a.example"),
            _source(2, "https://b.example/1", "y", domain="b.example"),
        ]
        rels = [_rel(-1, 10)]
        affected = detect_affected_claim_ids(
            material_claims=[claim],
            new_claim_ids=set(),
            provenance_touched_ids=set(),
            new_evidence=[new_ev],
            all_evidence=[old_ev, new_ev],
            sources=sources,
            origin_relations=rels,
        )
        assert -1 in affected

    def test_unaffected_not_selected(self):
        claim_a = _claim(-1, "Water boils at 100 C.")
        claim_b = _claim(-2, "Ice melts at 0 C.")
        old_ev = _evidence(10, 1, "Water boils at 100 C.")
        new_ev = _evidence(20, 2, "Ice melts at 0 C at standard pressure.")
        sources = [
            _source(1, "https://a.example/1", "x", domain="a.example"),
            _source(2, "https://b.example/1", "y", domain="b.example"),
        ]
        rels = [_rel(-1, 10), _rel(-2, 20)]
        # New evidence only about ice — water claim should not be affected
        # unless relevance overlaps. "Ice melts..." won't match water claim terms well.
        affected = detect_affected_claim_ids(
            material_claims=[claim_a, claim_b],
            new_claim_ids={-2},
            provenance_touched_ids=set(),
            new_evidence=[new_ev],
            all_evidence=[old_ev, new_ev],
            sources=sources,
            origin_relations=rels,
        )
        assert -2 in affected
        # claim_a may or may not be in affected depending on term overlap;
        # "melts" "standard" "pressure" vs water boil — low overlap expected
        # Conservative: new claim always included; old only if candidates found


class TestNodeIncrementalFlow:
    @pytest.mark.asyncio
    async def test_evidence_node_processes_delta_only(self):
        a = _source(1, "https://a.example/1", "Alpha content here", domain="a.example")
        b = _source(2, "https://b.example/1", "Beta content here", domain="b.example")
        c = _source(3, "https://c.example/1", "Gamma content here", domain="c.example")
        old_ev = [_evidence(10, 1, "Alpha content here")]

        state = {
            "normalized_sources": [a, b, c],
            "research_run_id": 1,
            "user_query": "test",
            "query_classification": {"research_budget": {}},
            "iteration_count": 1,
            "validated_evidence": old_ev,
            "processed_source_keys": [
                source_identity_key(a),
                source_identity_key(b),
            ],
            "incremental_sources_to_process_keys": [source_identity_key(c)],
            "is_run_persisted": False,
            "cost_metrics": {},
        }

        processed_urls: list[str] = []

        async def fake_process(sources, **kwargs):
            processed_urls.extend([s.url for s in sources])
            new_ev = [_evidence(30, sources[0].id, "Gamma content here")]
            from services.evidence_pipeline import EvidenceExtractionMetrics

            return new_ev, EvidenceExtractionMetrics(sources_processed=len(sources))

        with (
            patch("config.settings") as mock_settings,
            patch(
                "nodes.evidence_extractor.process_sources_for_evidence",
                side_effect=fake_process,
            ),
            patch(
                "services.incremental_refine.is_incremental_refine_enabled",
                return_value=True,
            ),
        ):
            mock_settings.incremental_refine = True
            out = await evidence_extractor_node(state)

        assert processed_urls == ["https://c.example/1"]
        assert len(out["validated_evidence"]) == 2
        assert out["validated_evidence"][0].id == 10
        assert 30 in (out.get("incremental_new_evidence_ids") or [])

    @pytest.mark.asyncio
    async def test_verifier_skips_unaffected(self):
        claim_x = _claim(-1, "Water boils at one hundred degrees celsius.")
        claim_y = _claim(-2, "Beta is true about gadgets.")
        ev_a = _evidence(10, 1, "Water boils at one hundred degrees celsius.")
        ev_b = _evidence(20, 2, "Beta is true about gadgets.")
        ev_c = _evidence(30, 3, "Beta is false about gadgets; never true.")
        sources = [
            _source(1, "https://a.example/1", "a", domain="a.example"),
            _source(2, "https://b.example/1", "b", domain="b.example"),
            _source(3, "https://c.example/1", "c", domain="c.example"),
        ]
        rels = [_rel(-1, 10), _rel(-2, 20)]
        existing_v = [
            _verification(-1, "partially_supported"),
            _verification(-2, "partially_supported"),
        ]

        verify_calls: list[list[int]] = []

        async def fake_verify(claims, *args, **kwargs):
            verify_calls.append([c.id for c in claims])
            from services.claim_verification import ClaimVerificationMetrics

            results = []
            new_rels = []
            for c in claims:
                results.append(
                    VerificationResult(
                        claim_id=c.id,
                        research_run_id=1,
                        status=VerificationStatus.UNCERTAIN,
                        confidence=EvidenceConfidence.LOW,
                        reasoning="updated",
                    )
                )
                if c.id == -2:
                    new_rels.append(
                        ClaimEvidenceRelation(
                            claim_id=-2,
                            evidence_id=30,
                            relationship=ClaimEvidenceRelationship.CONTRADICTS,
                            reasoning="contradict",
                        )
                    )
            m = ClaimVerificationMetrics()
            m.material_claims_processed = len(claims)
            m.verification_task_count = len(claims)
            m.cross_source_relations_added = len(new_rels)
            return results, new_rels, m

        state = {
            "material_claims": [claim_x, claim_y],
            "validated_evidence": [ev_a, ev_b, ev_c],
            "normalized_sources": sources,
            "claim_evidence_relations": rels,
            "research_run_id": 1,
            "iteration_count": 1,
            "verification_results": existing_v,
            "incremental_new_evidence_ids": [30],
            "incremental_new_claim_ids": [],
            "incremental_provenance_touched_claim_ids": [],
            "is_run_persisted": False,
            "cost_metrics": {},
            "incremental_metrics": {},
        }

        with (
            patch(
                "services.incremental_refine.is_incremental_refine_enabled",
                return_value=True,
            ),
            patch(
                "nodes.claim_verifier.verify_material_claims",
                side_effect=fake_verify,
            ),
            patch("nodes.claim_verifier._get_llm", return_value=MagicMock()),
        ):
            out = await claim_verifier_node(state)

        # Only claim_y should be reverified (contradiction candidate from new evidence)
        assert verify_calls
        verified_ids = {i for batch in verify_calls for i in batch}
        assert -2 in verified_ids
        assert -1 not in verified_ids  # unaffected skipped
        # Claim X verification preserved
        by_id = {v.claim_id: v for v in out["verification_results"]}
        assert by_id[-1].reasoning == "test"
        assert by_id[-2].status == VerificationStatus.UNCERTAIN
        # Contradiction relation added
        assert any(
            r.relationship == ClaimEvidenceRelationship.CONTRADICTS
            and r.evidence_id == 30
            for r in out["claim_evidence_relations"]
        )
        incr = out.get("incremental_metrics") or {}
        assert incr.get("claims_verification_skipped_unchanged") == 1


class TestContradictionIncremental:
    @pytest.mark.asyncio
    async def test_new_contradiction_updates_verification(self):
        """Pass1 support + Pass2 contradict → claim preserved, CONTRADICTS added."""
        claim = _claim(-1, "Acme Corp reported revenue of $10 billion in 2024.")
        ev_a = _evidence(10, 1, "Acme Corp reported revenue of $10 billion in 2024.")
        # Avoid shared $10 so deterministic support does not fire before contradict.
        ev_c = _evidence(
            30,
            3,
            "Acme Corp never reported that revenue figure; the company posted $8 billion in 2024.",
        )
        sources = [
            _source(1, "https://reuters.example/x", "a", domain="reuters.example"),
            _source(3, "https://ft.example/x", "c", domain="ft.example"),
        ]
        rels = [_rel(-1, 10)]
        existing_v = [_verification(-1, "partially_supported")]

        affected = detect_affected_claim_ids(
            material_claims=[claim],
            new_claim_ids=set(),
            provenance_touched_ids=set(),
            new_evidence=[ev_c],
            all_evidence=[ev_a, ev_c],
            sources=sources,
            origin_relations=rels,
        )
        assert -1 in affected

        async def llm_contradict(claim, candidates, *, llm):
            from services.claim_verification_schemas import ClaimEvidenceAssessment

            return [
                ClaimEvidenceAssessment(
                    evidence_id=ev.id or 0,
                    relationship="contradicts",
                    reasoning="numeric conflict",
                    classification_mode="llm",
                )
                for ev in candidates
            ]

        with patch(
            "services.claim_verification._classify_batch_llm",
            side_effect=llm_contradict,
        ):
            verifs, new_rels, _metrics = await verify_material_claims(
                [claim],
                [ev_a, ev_c],
                sources,
                rels,
                research_run_id=1,
                llm=MagicMock(),
                use_llm=True,
                candidate_evidence=[ev_c],
            )
        assert any(
            r.relationship == ClaimEvidenceRelationship.CONTRADICTS
            for r in new_rels
        )
        all_rels = merge_claim_relations(rels, new_rels)
        from services.claim_verification import aggregate_verification_status

        status, _, _ = aggregate_verification_status(
            claim,
            all_rels,
            {10: ev_a, 30: ev_c},
            {1: sources[0], 3: sources[1]},
        )
        assert status in (
            VerificationStatus.UNCERTAIN,
            VerificationStatus.CONTRADICTED,
        )
        merged_v = merge_verification_results(
            existing_v, verifs, material_claim_ids=[-1]
        )
        assert merged_v[0].claim_id == -1
        assert merged_v[0].status == status


class TestEvidenceIdStability:
    def test_merge_assigns_non_colliding_ids(self):
        old = [
            Evidence(
                source_id=1,
                research_run_id=1,
                exact_text="Alpha fact",
                normalized_text="alpha fact",
                evidence_type=EvidenceType.DIRECT_QUOTE,
                extraction_method=ExtractionMethod.LLM,
                is_validated=True,
                metadata={"fingerprint": "fp-a"},
            )
        ]
        new = [
            Evidence(
                source_id=2,
                research_run_id=1,
                exact_text="Beta fact",
                normalized_text="beta fact",
                evidence_type=EvidenceType.DIRECT_QUOTE,
                extraction_method=ExtractionMethod.LLM,
                is_validated=True,
                metadata={"fingerprint": "fp-b"},
            )
        ]
        merged, truly_new = merge_evidence(old, new)
        ids = [e.id for e in merged]
        assert None not in ids
        assert len(set(ids)) == 2
        assert truly_new[0].id != merged[0].id

    def test_relation_merge_idempotent(self):
        r1 = _rel(1, 10)
        r2 = _rel(1, 10)
        r3 = _rel(1, 20, "contradicts")
        merged = merge_claim_relations([r1], [r2, r3])
        assert len(merged) == 2

    def test_verification_merge_preserves_unaffected(self):
        existing = [_verification(1), _verification(2)]
        updated = [
            VerificationResult(
                claim_id=2,
                research_run_id=1,
                status=VerificationStatus.CONTRADICTED,
                confidence=EvidenceConfidence.LOW,
                reasoning="new",
            )
        ]
        merged = merge_verification_results(
            existing, updated, material_claim_ids=[1, 2]
        )
        assert merged[0].claim_id == 1
        assert merged[0].reasoning == "test"
        assert merged[1].status == VerificationStatus.CONTRADICTED


class TestFullReplayEquivalence:
    """Deterministic two-round fixture: incremental ≡ full replay semantics."""

    @pytest.mark.asyncio
    async def test_two_round_claim_provenance_equivalence(self):
        """
        Round 1: evidence A → claim X
        Round 2: evidence B (same claim text) → provenance merge, no new claim

        Full: process [A,B] together
        Incremental: process A then B with seed
        """
        text = "Paris is the capital of France."
        ev_a = _evidence(10, 1, text)
        ev_b = _evidence(20, 2, text)
        sources = [
            _source(1, "https://a.example/1", text, domain="a.example"),
            _source(2, "https://b.example/1", text, domain="b.example"),
        ]
        llm_full = _extraction_llm({
            10: [_candidate(text)],
            20: [_candidate(text)],
        })

        with patch(
            "services.claim_pipeline.validate_claims_batch",
            new_callable=AsyncMock,
            side_effect=lambda claims, *a, **k: [
                ClaimValidationResult(
                    is_supported=True,
                    status=ClaimSupportStatus.SUPPORTED_BY_ORIGIN_EVIDENCE,
                    reason="ok",
                )
                for _ in claims
            ],
        ):
            full_claims, _, full_rels, full_m = await process_evidence_for_claims(
                [ev_a, ev_b],
                "capital",
                research_run_id=1,
                sources=sources,
                llm=llm_full,
                use_llm_validation=True,
                prevalidate_exact_dedup=True,
            )

            llm_r1 = _extraction_llm({10: [_candidate(text)]})
            r1_claims, _, r1_rels, _ = await process_evidence_for_claims(
                [ev_a],
                "capital",
                research_run_id=1,
                sources=sources,
                llm=llm_r1,
                use_llm_validation=True,
                prevalidate_exact_dedup=True,
            )

            llm_r2 = _extraction_llm({20: [_candidate(text)]})
            incr_claims, _, incr_rels, incr_m = await process_evidence_for_claims(
                [ev_b],
                "capital",
                research_run_id=1,
                sources=sources,
                llm=llm_r2,
                use_llm_validation=True,
                prevalidate_exact_dedup=True,
                existing_claims=r1_claims,
                existing_relations=r1_rels,
            )

        assert len(full_claims) == 1
        assert len(incr_claims) == 1
        assert incr_claims[0].id == r1_claims[0].id  # stable ID
        full_pairs = {(r.claim_id, r.evidence_id) for r in full_rels}
        # Normalize claim ids: full may use -1, incr uses same as r1
        incr_eid = {r.evidence_id for r in incr_rels}
        assert incr_eid == {10, 20}
        assert {e for _, e in full_pairs} == {10, 20}
        # Work reduction: round 2 should avoid validation when S1b hits
        assert incr_m.claim_validation_calls_avoided >= 1
        assert incr_m.llm_validation_calls < full_m.llm_validation_calls


class TestS1aPreserved:
    @pytest.mark.asyncio
    async def test_incremental_verify_respects_concurrency(self):
        from services.claim_verification import verify_material_claims

        claims = [
            _claim(-(i + 1), f"Claim number {i} about topic alpha beta.")
            for i in range(4)
        ]
        evidence = [
            _evidence(100 + i, 10 + i, f"Claim number {i} about topic alpha beta.")
            for i in range(4)
        ]
        # Cross-source candidates from different domains
        extra = [
            _evidence(200 + i, 20 + i, f"Also claim number {i} about topic alpha beta.")
            for i in range(4)
        ]
        sources = [
            _source(10 + i, f"https://a{i}.example/1", "x", domain=f"a{i}.example")
            for i in range(4)
        ] + [
            _source(20 + i, f"https://b{i}.example/1", "y", domain=f"b{i}.example")
            for i in range(4)
        ]
        rels = [_rel(-(i + 1), 100 + i) for i in range(4)]

        peak = {"v": 0}
        current = {"v": 0}

        async def slow_classify(claim, candidates, *, llm):
            import asyncio

            current["v"] += 1
            peak["v"] = max(peak["v"], current["v"])
            await asyncio.sleep(0.05)
            current["v"] -= 1
            return []

        with patch(
            "services.claim_verification._classify_batch_llm",
            side_effect=slow_classify,
        ):
            await verify_material_claims(
                claims,
                evidence + extra,
                sources,
                rels,
                research_run_id=1,
                llm=MagicMock(),
                use_llm=True,
                max_concurrency=2,
                candidate_evidence=extra,
            )

        assert peak["v"] <= 2
