#!/usr/bin/env python3
"""Measure verification wall time under concurrency=1 vs 3 with live LLM.

Forces the LLM classification path (deterministic classify disabled) so S1a
speedup is observable even when a full decision run is verification-light.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
)
from langchain_anthropic import ChatAnthropic

from config import settings
from services import claim_verification as cv
from services.claim_verification import verify_material_claims


def _build_fixture(n_claims: int):
    claims: list[Claim] = []
    evidence: list[Evidence] = []
    sources: list[Source] = []
    origins: list[ClaimEvidenceRelation] = []

    for i in range(1, n_claims + 1):
        domain_a = f"vendor-{i}.example"
        domain_b = f"wire-{i}.example"
        claims.append(
            Claim(
                id=i,
                research_run_id=1,
                text=(
                    f"Product line {i} reported approximately {10 * i}% year-over-year "
                    f"growth in enterprise adoption during 2025 according to management."
                ),
                temporal_scope="2025",
            )
        )
        sources.append(
            Source(
                id=i * 2 - 1,
                research_run_id=1,
                url=f"https://{domain_a}/report",
                title=domain_a,
                content="",
                content_hash=f"h-a-{i}",
                source_type=SourceType.WEB,
                source_quality=SourceQuality.OFFICIAL,
                metadata={"domain": domain_a},
            )
        )
        sources.append(
            Source(
                id=i * 2,
                research_run_id=1,
                url=f"https://{domain_b}/analysis",
                title=domain_b,
                content="",
                content_hash=f"h-b-{i}",
                source_type=SourceType.WEB,
                source_quality=SourceQuality.REPUTABLE_SECONDARY,
                metadata={"domain": domain_b},
            )
        )
        origin_ev = Evidence(
            id=i * 2 - 1,
            source_id=i * 2 - 1,
            research_run_id=1,
            exact_text=(
                f"Product line {i} reported approximately {10 * i}% year-over-year "
                f"growth in enterprise adoption during 2025 according to management."
            ),
            evidence_type=EvidenceType.DIRECT_QUOTE,
            extraction_method=ExtractionMethod.LLM,
            is_validated=True,
        )
        # Paraphrase / partial overlap → typically ambiguous for deterministic path
        cross_ev = Evidence(
            id=i * 2,
            source_id=i * 2,
            research_run_id=1,
            exact_text=(
                f"Observers noted that product family {i} saw solid enterprise expansion "
                f"through 2025, with commentary citing mid-teens to {10 * i}% range growth "
                f"depending on segment mix and geographic mix."
            ),
            evidence_type=EvidenceType.DIRECT_QUOTE,
            extraction_method=ExtractionMethod.LLM,
            is_validated=True,
        )
        evidence.extend([origin_ev, cross_ev])
        origins.append(
            ClaimEvidenceRelation(
                claim_id=i,
                evidence_id=origin_ev.id or 0,
                relationship=ClaimEvidenceRelationship.SUPPORTS,
                reasoning="origin",
            )
        )
    return claims, evidence, sources, origins


async def _run_once(n_claims: int, max_concurrency: int, *, force_llm: bool) -> dict:
    claims, evidence, sources, origins = _build_fixture(n_claims)
    llm = ChatAnthropic(
        model=settings.model_name,
        api_key=settings.anthropic_api_key,
        temperature=0.0,
    )

    if force_llm:
        # Ensure every candidate hits the LLM classifier (same work, different schedule).
        cv._classify_deterministic = lambda *a, **k: None  # type: ignore[assignment]

    t0 = time.perf_counter()
    verifications, new_rels, metrics = await verify_material_claims(
        claims,
        evidence,
        sources,
        origins,
        research_run_id=1,
        llm=llm,
        use_llm=True,
        max_concurrency=max_concurrency,
    )
    wall = time.perf_counter() - t0
    return {
        "max_concurrency": max_concurrency,
        "wall_s": round(wall, 3),
        "processing_time_ms": metrics.processing_time_ms,
        "task_count": metrics.verification_task_count,
        "peak_concurrency": metrics.verification_peak_concurrency,
        "llm_batches": metrics.llm_batches,
        "failure_count": len(metrics.failures),
        "verification_count": len(verifications),
        "new_relation_count": len(new_rels),
        "statuses": [v.status.value for v in verifications],
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--claims", type=int, default=6)
    parser.add_argument("--force-llm", action="store_true", default=True)
    args = parser.parse_args()

    print(f"Profiling verification concurrency with {args.claims} material claims")
    serial = await _run_once(args.claims, 1, force_llm=args.force_llm)
    parallel = await _run_once(args.claims, 3, force_llm=args.force_llm)

    print("\nconcurrency=1:", serial)
    print("concurrency=3:", parallel)
    if serial["wall_s"] > 0:
        delta = (parallel["wall_s"] - serial["wall_s"]) / serial["wall_s"] * 100
        print(f"\nWall delta: {delta:+.1f}%")
    if parallel["peak_concurrency"] > 1 and parallel["wall_s"] < serial["wall_s"] * 0.85:
        print("Verdict: concurrency reduced verification wall for equal LLM batch count")
    else:
        print("Verdict: inconclusive or no material wall reduction")


if __name__ == "__main__":
    asyncio.run(main())
