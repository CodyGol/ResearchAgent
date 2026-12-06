"""S1c: Incremental Critic-loop refinement — delta detection and merge helpers.

Processes only new sources/evidence/affected claims across research iterations
while preserving epistemic equivalence with full replay over the same final set.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from domain.models import (
    Claim,
    ClaimEvidenceRelation,
    Evidence,
    Source,
    VerificationResult,
)
from services.claim_verification import select_cross_source_candidates, source_publisher_domain
from services.source_normalizer import canonicalize_url


def is_incremental_refine_enabled() -> bool:
    try:
        from config import settings

        return bool(settings.incremental_refine)
    except Exception:
        return False


def source_canonical(source: Source) -> str:
    """Stable URL identity within a run."""
    meta = source.metadata or {}
    canonical = meta.get("canonical_url")
    if isinstance(canonical, str) and canonical.strip():
        return canonical.strip()
    return canonicalize_url(source.url)


def source_identity_key(source: Source) -> str:
    """Deterministic source identity: canonical URL + content fingerprint."""
    return f"{source_canonical(source)}|{source.content_hash}"


def evidence_identity_key(evidence: Evidence) -> str:
    """Deterministic evidence identity (reuse pipeline fingerprint when present)."""
    meta = evidence.metadata or {}
    fp = meta.get("fingerprint")
    if isinstance(fp, str) and fp:
        return fp
    norm = evidence.normalized_text or evidence.exact_text
    return hashlib.sha256(
        f"{evidence.source_id}:{norm}".encode()
    ).hexdigest()


def claim_fingerprint_of(claim: Claim) -> str | None:
    meta = claim.metadata or {}
    fp = meta.get("fingerprint")
    return fp if isinstance(fp, str) and fp else None


@dataclass
class SourceDelta:
    """Result of merging incoming sources with prior sources."""

    merged: list[Source]
    new_sources: list[Source]
    reprocess_sources: list[Source]
    skipped_existing: list[Source]
    sources_total: int = 0
    sources_new: int = 0
    sources_reprocess: int = 0
    sources_skipped_existing: int = 0

    @property
    def to_process(self) -> list[Source]:
        """Sources that need evidence extraction this iteration."""
        return list(self.new_sources) + list(self.reprocess_sources)


def _next_temp_id(used: set[int]) -> int:
    candidate = -1
    while candidate in used or candidate == 0:
        candidate -= 1
    return candidate


def ensure_source_ids(sources: list[Source]) -> list[Source]:
    """Assign temporary IDs only to sources that lack them (stable for existing)."""
    used = {s.id for s in sources if s.id is not None}
    result: list[Source] = []
    for source in sources:
        if source.id is None:
            sid = _next_temp_id(used)
            used.add(sid)
            source = source.model_copy(update={"id": sid})
        result.append(source)
    return result


def merge_sources_preserving_ids(
    prior: list[Source],
    incoming: list[Source],
) -> SourceDelta:
    """
    Merge normalized sources, preserving prior IDs by canonical URL.

    - Same URL + same content_hash → skip (already processed)
    - Same URL + different content_hash → keep prior ID, mark for reprocess
    - New URL → new source (assign ID later if missing)
    """
    prior_by_canonical = {source_canonical(s): s for s in prior if source_canonical(s)}
    merged: list[Source] = []
    new_sources: list[Source] = []
    reprocess_sources: list[Source] = []
    skipped: list[Source] = []

    for source in incoming:
        can = source_canonical(source)
        if can in prior_by_canonical:
            old = prior_by_canonical[can]
            preserved = source.model_copy(update={"id": old.id})
            merged.append(preserved)
            if old.content_hash == source.content_hash:
                skipped.append(preserved)
            else:
                reprocess_sources.append(preserved)
        else:
            merged.append(source)
            new_sources.append(source)

    merged = ensure_source_ids(merged)
    # Refresh new_sources / reprocess with assigned IDs from merged
    merged_by_can = {source_canonical(s): s for s in merged}
    new_sources = [merged_by_can[source_canonical(s)] for s in new_sources]
    reprocess_sources = [merged_by_can[source_canonical(s)] for s in reprocess_sources]
    skipped = [merged_by_can[source_canonical(s)] for s in skipped]

    return SourceDelta(
        merged=merged,
        new_sources=new_sources,
        reprocess_sources=reprocess_sources,
        skipped_existing=skipped,
        sources_total=len(merged),
        sources_new=len(new_sources),
        sources_reprocess=len(reprocess_sources),
        sources_skipped_existing=len(skipped),
    )


def ensure_evidence_stable_ids(evidence_list: list[Evidence]) -> list[Evidence]:
    """Assign unique IDs to evidence lacking them; preserve existing IDs."""
    used = {e.id for e in evidence_list if e.id is not None}
    result: list[Evidence] = []
    for ev in evidence_list:
        if ev.id is None:
            nid = _next_temp_id(used)
            used.add(nid)
            ev = ev.model_copy(update={"id": nid})
        result.append(ev)
    return result


def merge_evidence(
    existing: list[Evidence],
    newly_extracted: list[Evidence],
) -> tuple[list[Evidence], list[Evidence]]:
    """
    Deterministic, idempotent evidence merge by fingerprint.

    Preserves existing evidence IDs and objects. Returns (merged, truly_new).
    """
    existing = ensure_evidence_stable_ids(list(existing))
    seen: dict[str, Evidence] = {}
    used_ids: set[int] = set()
    merged: list[Evidence] = []

    for ev in existing:
        key = evidence_identity_key(ev)
        if key in seen:
            continue
        seen[key] = ev
        if ev.id is not None:
            used_ids.add(ev.id)
        merged.append(ev)

    truly_new: list[Evidence] = []
    for ev in newly_extracted:
        key = evidence_identity_key(ev)
        if key in seen:
            continue
        if ev.id is None or ev.id in used_ids:
            nid = _next_temp_id(used_ids)
            used_ids.add(nid)
            ev = ev.model_copy(update={"id": nid})
        else:
            used_ids.add(ev.id)
        meta = {**(ev.metadata or {}), "fingerprint": key}
        ev = ev.model_copy(update={"metadata": meta})
        seen[key] = ev
        merged.append(ev)
        truly_new.append(ev)

    return merged, truly_new


def merge_claim_relations(
    existing: list[ClaimEvidenceRelation],
    new_relations: list[ClaimEvidenceRelation],
) -> list[ClaimEvidenceRelation]:
    """Idempotent relation merge on (claim_id, evidence_id, relationship)."""
    seen: set[tuple[int, int, str]] = set()
    merged: list[ClaimEvidenceRelation] = []
    for rel in list(existing) + list(new_relations):
        key = (rel.claim_id, rel.evidence_id, rel.relationship.value)
        if key in seen:
            continue
        seen.add(key)
        merged.append(rel)
    return merged


def merge_claims_by_fingerprint(
    existing: list[Claim],
    updated: list[Claim],
) -> tuple[list[Claim], list[Claim]]:
    """
    Merge claim lists by fingerprint, preserving existing IDs/objects when present.

    Returns (merged_all, newly_added_claims).
    """
    by_fp: dict[str, Claim] = {}
    order: list[str] = []
    existing_fps: set[str] = set()

    for claim in existing:
        fp = claim_fingerprint_of(claim)
        if not fp:
            continue
        existing_fps.add(fp)
        if fp not in by_fp:
            by_fp[fp] = claim
            order.append(fp)

    newly_added: list[Claim] = []
    for claim in updated:
        fp = claim_fingerprint_of(claim)
        if not fp:
            continue
        if fp in by_fp:
            # Prefer object that already has a stable id
            prior = by_fp[fp]
            if prior.id is not None and claim.id != prior.id:
                by_fp[fp] = prior.model_copy(
                    update={"metadata": {**prior.metadata, **(claim.metadata or {})}}
                )
            else:
                by_fp[fp] = claim
        else:
            by_fp[fp] = claim
            order.append(fp)
            newly_added.append(claim)

    return [by_fp[fp] for fp in order], newly_added


def detect_affected_claim_ids(
    *,
    material_claims: list[Claim],
    new_claim_ids: set[int],
    provenance_touched_ids: set[int],
    new_evidence: list[Evidence],
    all_evidence: list[Evidence],
    sources: list[Source],
    origin_relations: list[ClaimEvidenceRelation],
) -> set[int]:
    """
    Conservative affected-set for verification.

    Includes:
    - newly accepted claims
    - claims that gained provenance from new evidence
    - existing material claims with cross-source candidates in new evidence
    """
    affected = set(new_claim_ids) | set(provenance_touched_ids)
    evidence_by_id = {e.id: e for e in all_evidence if e.id is not None}
    sources_by_id = {s.id: s for s in sources if s.id is not None}

    if not new_evidence:
        return affected

    for claim in material_claims:
        if claim.id is None or claim.id in affected:
            continue
        origin_ids = {
            rel.evidence_id
            for rel in origin_relations
            if rel.claim_id == claim.id and rel.relationship.value == "supports"
        }
        origin_domains: set[str] = set()
        for rel in origin_relations:
            if rel.claim_id != claim.id or rel.relationship.value != "supports":
                continue
            ev = evidence_by_id.get(rel.evidence_id)
            if ev is None:
                continue
            domain = source_publisher_domain(sources_by_id.get(ev.source_id))
            if domain:
                origin_domains.add(domain)
        candidates = select_cross_source_candidates(
            claim,
            new_evidence,
            sources_by_id,
            origin_ids,
            origin_domains,
        )
        if candidates:
            affected.add(claim.id)

    return affected


def merge_verification_results(
    existing: list[VerificationResult],
    updated: list[VerificationResult],
    *,
    material_claim_ids: list[int],
) -> list[VerificationResult]:
    """Replace verification rows for updated claim IDs; keep others; order by material claims."""
    by_claim: dict[int, VerificationResult] = {
        v.claim_id: v for v in existing if v.claim_id is not None
    }
    for v in updated:
        by_claim[v.claim_id] = v
    ordered: list[VerificationResult] = []
    seen: set[int] = set()
    for cid in material_claim_ids:
        if cid in by_claim and cid not in seen:
            ordered.append(by_claim[cid])
            seen.add(cid)
    for cid, v in by_claim.items():
        if cid not in seen:
            ordered.append(v)
    return ordered


@dataclass
class IncrementalMetrics:
    """Observability for one incremental refinement pass."""

    incremental_processing_enabled: bool = False
    research_iteration: int = 0
    sources_total: int = 0
    sources_new: int = 0
    sources_reprocess: int = 0
    sources_skipped_existing: int = 0
    evidence_total: int = 0
    evidence_new: int = 0
    evidence_reused: int = 0
    claims_total: int = 0
    claims_new: int = 0
    claims_merged_existing: int = 0
    claims_verified_new: int = 0
    claims_reverified_affected: int = 0
    claims_verification_skipped_unchanged: int = 0
    verification_relations_new: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "incremental_processing_enabled": self.incremental_processing_enabled,
            "research_iteration": self.research_iteration,
            "sources_total": self.sources_total,
            "sources_new": self.sources_new,
            "sources_reprocess": self.sources_reprocess,
            "sources_skipped_existing": self.sources_skipped_existing,
            "evidence_total": self.evidence_total,
            "evidence_new": self.evidence_new,
            "evidence_reused": self.evidence_reused,
            "claims_total": self.claims_total,
            "claims_new": self.claims_new,
            "claims_merged_existing": self.claims_merged_existing,
            "claims_verified_new": self.claims_verified_new,
            "claims_reverified_affected": self.claims_reverified_affected,
            "claims_verification_skipped_unchanged": self.claims_verification_skipped_unchanged,
            "verification_relations_new": self.verification_relations_new,
        }


def update_cost_with_incremental(
    cost: dict[str, Any] | None,
    metrics: IncrementalMetrics,
) -> dict[str, Any]:
    """Merge incremental metrics into cost_metrics (accumulate counters across iterations)."""
    out = dict(cost or {})
    snap = metrics.to_dict()
    out["incremental_metrics"] = snap
    out["incremental_processing_enabled"] = metrics.incremental_processing_enabled
    # Accumulate work-avoidance counters across iterations
    for key in (
        "sources_skipped_existing",
        "evidence_reused",
        "claims_merged_existing",
        "claims_verification_skipped_unchanged",
        "claims_verified_new",
        "claims_reverified_affected",
        "verification_relations_new",
        "sources_new",
        "evidence_new",
        "claims_new",
    ):
        out[f"incremental_{key}"] = out.get(f"incremental_{key}", 0) + int(
            snap.get(key, 0) or 0
        )
    return out
