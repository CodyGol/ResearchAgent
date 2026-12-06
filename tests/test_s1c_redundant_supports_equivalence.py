"""S1.5 strict S1c equivalence: prove redundant old↔old SUPPORTS recomputation
cannot change downstream epistemic/decision semantics.

Compares unique relation triples + verification aggregation + KS buckets.
Does not require identical duplicate-relation counts.
"""

from __future__ import annotations

import hashlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from domain.models import (
    Claim,
    ClaimEvidenceRelation,
    ClaimEvidenceRelationship,
    ClaimType,
    Evidence,
    EvidenceConfidence,
    EvidenceType,
    ExtractionMethod,
    Source,
    SourceQuality,
    SourceType,
    VerificationResult,
    VerificationStatus,
)
from services.claim_normalizer import claim_fingerprint, normalize_claim_for_dedup
from services.claim_verification import (
    aggregate_verification_status,
    verify_material_claims,
)
from services.incremental_refine import (
    detect_affected_claim_ids,
    merge_claim_relations,
    merge_verification_results,
)
from services.knowledge_state import derive_knowledge_state


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _source(sid: int, domain: str) -> Source:
    url = f"https://{domain}/x"
    return Source(
        id=sid,
        research_run_id=1,
        url=url,
        title=domain,
        content="x",
        content_hash=_hash(domain),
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


def _claim(cid: int, text: str) -> Claim:
    key = normalize_claim_for_dedup(text, None, None)
    return Claim(
        id=cid,
        research_run_id=1,
        text=text,
        claim_type=ClaimType.FACTUAL,
        metadata={
            "fingerprint": claim_fingerprint(1, key),
            "normalized_key": key,
            "is_material": True,
            "importance": "high",
        },
    )


def _rel(cid: int, eid: int, kind: str = "supports") -> ClaimEvidenceRelation:
    return ClaimEvidenceRelation(
        claim_id=cid,
        evidence_id=eid,
        relationship=ClaimEvidenceRelationship(kind),
        reasoning="fixture",
    )


def _relation_keys(rels: list[ClaimEvidenceRelation]) -> set[tuple[int, int, str]]:
    return {(r.claim_id, r.evidence_id, r.relationship.value) for r in rels}


def _ks_signature(ks) -> dict:
    return {
        bucket: sorted(
            (e.claim_id, e.verification_status.value if e.verification_status else None)
            for e in (getattr(ks, bucket) or [])
        )
        for bucket in (
            "known",
            "likely",
            "disputed",
            "unknown",
            "contradicted",
            "unverifiable",
        )
    }


class TestS1cRedundantSupportsEquivalence:
    """
    Scenario:
      Round 0: Source A SUPPORTS Claim X; Source B SUPPORTS Claim X (cross-source).
      Round 1: Source C CONTRADICTS Claim X; Claim Y introduced from C.

    Full replay re-verifies X against A+B+C (may re-emit A/B SUPPORTS).
    Incremental keeps A/B SUPPORTS for X; only verifies X vs C and Y vs all.

    Downstream depends on unique triples + independent domains + status, not
    duplicate SUPPORTS recomputation.
    """

    @pytest.mark.asyncio
    async def test_omitting_redundant_supports_preserves_ks_and_status(self):
        claim_x = _claim(-1, "Acme revenue was ten billion dollars in twenty twenty four.")
        claim_y = _claim(-2, "Acme revenue was eight billion dollars in twenty twenty four.")
        ev_a = _evidence(10, 1, "Acme revenue was ten billion dollars in twenty twenty four.")
        ev_b = _evidence(20, 2, "Also, Acme revenue was ten billion dollars in twenty twenty four.")
        ev_c = _evidence(
            30,
            3,
            "Acme never hit ten billion; revenue was eight billion dollars in twenty twenty four.",
        )
        sources = [
            _source(1, "a.example"),
            _source(2, "b.example"),
            _source(3, "c.example"),
        ]
        evidence = [ev_a, ev_b, ev_c]
        by_ev = {e.id: e for e in evidence}
        by_src = {s.id: s for s in sources}

        # Round-0 established relations (already computed)
        origin_round0 = [_rel(-1, 10), _rel(-1, 20)]
        status0, conf0, _ = aggregate_verification_status(
            claim_x, origin_round0, by_ev, by_src
        )
        assert status0 == VerificationStatus.SUPPORTED  # 2 independent domains
        ver0 = [
            VerificationResult(
                claim_id=-1,
                research_run_id=1,
                status=status0,
                confidence=conf0,
                reasoning="round0",
            )
        ]

        async def classify(claim, candidates, *, llm):
            from services.claim_verification_schemas import ClaimEvidenceAssessment

            out = []
            for ev in candidates:
                if ev.id == 30 and claim.id == -1:
                    out.append(
                        ClaimEvidenceAssessment(
                            evidence_id=30,
                            relationship="contradicts",
                            reasoning="conflict",
                            classification_mode="llm",
                        )
                    )
                elif claim.id == -2:
                    out.append(
                        ClaimEvidenceAssessment(
                            evidence_id=ev.id or 0,
                            relationship="supports" if ev.id == 30 else "irrelevant",
                            reasoning="y-link",
                            classification_mode="llm",
                        )
                    )
                else:
                    # Re-emitting SUPPORTS for old evidence (full-replay behavior)
                    out.append(
                        ClaimEvidenceAssessment(
                            evidence_id=ev.id or 0,
                            relationship="supports",
                            reasoning="replay-support",
                            classification_mode="llm",
                        )
                    )
            return [x for x in out if x.relationship != "irrelevant"]

        # --- Full replay: verify both claims against all evidence ---
        all_origin = origin_round0 + [_rel(-2, 30)]
        with patch(
            "services.claim_verification._classify_batch_llm",
            side_effect=classify,
        ):
            full_verifs, full_new, _ = await verify_material_claims(
                [claim_x, claim_y],
                evidence,
                sources,
                all_origin,
                research_run_id=1,
                llm=MagicMock(),
                use_llm=True,
            )
        full_rels = merge_claim_relations(all_origin, full_new)
        full_ks, _ = derive_knowledge_state(
            material_claims=[claim_x, claim_y],
            verification_results=full_verifs,
            claim_evidence_relations=full_rels,
        )

        # --- Incremental: only affected work ---
        new_evidence = [ev_c]
        affected = detect_affected_claim_ids(
            material_claims=[claim_x, claim_y],
            new_claim_ids={-2},
            provenance_touched_ids=set(),
            new_evidence=new_evidence,
            all_evidence=evidence,
            sources=sources,
            origin_relations=all_origin,
        )
        assert -1 in affected and -2 in affected

        with patch(
            "services.claim_verification._classify_batch_llm",
            side_effect=classify,
        ):
            # New claim vs all evidence
            v_new, r_new, _ = await verify_material_claims(
                [claim_y],
                evidence,
                sources,
                all_origin,
                research_run_id=1,
                llm=MagicMock(),
                use_llm=True,
            )
            # Existing affected vs NEW evidence only (does NOT re-emit A/B SUPPORTS)
            v_aff, r_aff, _ = await verify_material_claims(
                [claim_x],
                evidence,
                sources,
                all_origin,
                research_run_id=1,
                llm=MagicMock(),
                use_llm=True,
                candidate_evidence=new_evidence,
            )

        incr_rels = merge_claim_relations(all_origin, r_new + r_aff)
        incr_verifs = merge_verification_results(
            ver0, v_new + v_aff, material_claim_ids=[-1, -2]
        )
        incr_ks, _ = derive_knowledge_state(
            material_claims=[claim_x, claim_y],
            verification_results=incr_verifs,
            claim_evidence_relations=incr_rels,
        )

        # Unique relation triples must agree on epistemically relevant links
        full_keys = _relation_keys(full_rels)
        incr_keys = _relation_keys(incr_rels)
        # Incremental must retain established SUPPORTS and new CONTRADICTS
        assert (-1, 10, "supports") in incr_keys
        assert (-1, 20, "supports") in incr_keys
        assert (-1, 30, "contradicts") in incr_keys
        assert (-2, 30, "supports") in incr_keys
        # Full may contain the same unique set (re-emitted SUPPORTS collapse)
        assert (-1, 10, "supports") in full_keys
        assert (-1, 30, "contradicts") in full_keys

        # Status for X: support + contradict → UNCERTAIN (independent of duplicate SUPPORTS)
        sx_full = next(v for v in full_verifs if v.claim_id == -1)
        sx_incr = next(v for v in incr_verifs if v.claim_id == -1)
        assert sx_full.status == sx_incr.status == VerificationStatus.UNCERTAIN

        # KS bucket signature must match
        assert _ks_signature(full_ks) == _ks_signature(incr_ks)

        # Extra duplicate SUPPORTS cannot change independent-domain aggregation
        padded = list(incr_rels) + [_rel(-1, 10), _rel(-1, 20)]  # duplicates
        status_pad, _, _ = aggregate_verification_status(
            claim_x, padded, by_ev, by_src
        )
        status_base, _, _ = aggregate_verification_status(
            claim_x, incr_rels, by_ev, by_src
        )
        assert status_pad == status_base

    def test_same_domain_extra_supports_do_not_promote_to_known(self):
        """Second SUPPORTS from same publisher domain does not flip PARTIAL→SUPPORTED."""
        claim = _claim(-1, "Widget W scores eighty on benchmark B.")
        ev1 = _evidence(10, 1, "Widget W scores eighty on benchmark B.")
        ev2 = _evidence(20, 1, "Again, Widget W scores eighty on benchmark B.")
        sources = [_source(1, "lab.example")]
        by_ev = {10: ev1, 20: ev2}
        by_src = {1: sources[0]}
        one = [_rel(-1, 10)]
        two = [_rel(-1, 10), _rel(-1, 20)]  # same domain
        s1, c1, _ = aggregate_verification_status(claim, one, by_ev, by_src)
        s2, c2, _ = aggregate_verification_status(claim, two, by_ev, by_src)
        assert s1 == s2 == VerificationStatus.PARTIALLY_SUPPORTED
        assert c1 == c2
