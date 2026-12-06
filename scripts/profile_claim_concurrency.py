"""Controlled claim-pipeline concurrency microbench (S1f analysis).

Equal evidence work at CLAIM_PROCESSING_MAX_CONCURRENCY = 1, 3, 5.
Live LLM preferred; does not change production defaults.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

from domain.models import Evidence, EvidenceType, ExtractionMethod
from services.claim_pipeline import process_evidence_for_claims

PASSAGES = [
    "OpenAI GPT-4o input pricing is $2.50 per million tokens according to the official pricing page.",
    "Anthropic Claude Sonnet 4 input pricing is $3.00 per million tokens on the Anthropic pricing documentation.",
    "Google Gemini 1.5 Flash input pricing is $0.075 per million tokens on Google Cloud documentation.",
    "Azure OpenAI Service publishes GPT-4o pricing aligned with OpenAI list prices in Microsoft Learn.",
    "AWS Bedrock lists Claude Sonnet inference prices by region on the AWS pricing calculator pages.",
    "Cohere Command R+ input pricing appears as $2.50 per million tokens on the Cohere pricing site.",
    "Enterprise support for OpenAI includes a dedicated account team for customers on the Enterprise plan.",
    "Anthropic provides priority support and rate-limit increases for customers on Team and Enterprise tiers.",
    "OpenAI documents a 128k context window for GPT-4o in the model specification documentation.",
    "Anthropic documents a 200k context window for Claude Sonnet in the official model documentation.",
    "Vendor X charges $25 per user each month for the standard SaaS plan according to the pricing FAQ.",
    "Monthly pricing for Vendor X is listed as $25/user on the public pricing page.",
]


def _evidence(i: int, text: str) -> Evidence:
    return Evidence(
        id=i + 1,
        source_id=i + 1,
        research_run_id=1,
        exact_text=text,
        evidence_type=EvidenceType.DIRECT_QUOTE,
        extraction_method=ExtractionMethod.LLM,
        is_validated=True,
    )


async def run_once(n: int, concurrency: int, *, live: bool):
    evidence = [_evidence(i, PASSAGES[i % len(PASSAGES)]) for i in range(n)]
    llm = None
    if live:
        from langchain_anthropic import ChatAnthropic
        from config import settings

        llm = ChatAnthropic(
            model=settings.model_name,
            api_key=settings.anthropic_api_key,
            temperature=0.0,
        )

    t0 = time.perf_counter()
    claims, material, relations, metrics = await process_evidence_for_claims(
        evidence,
        "Compare LLM API pricing and enterprise support options for a support agent.",
        research_run_id=1,
        llm=llm,
        use_llm_validation=live,
        max_concurrency=concurrency,
    )
    wall_s = time.perf_counter() - t0
    return claims, metrics, wall_s


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=9, help="Evidence count")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--levels", default="1,3,5")
    args = parser.parse_args()
    levels = [int(x) for x in args.levels.split(",")]

    rows = []
    for c in levels:
        print(f"\n=== claim concurrency={c} n={args.n} live={args.live} ===")
        claims, metrics, wall = asyncio.run(run_once(args.n, c, live=args.live))
        row = {
            "concurrency": c,
            "wall_s": round(wall, 3),
            "evidence": metrics.evidence_items_processed,
            "extract_wall_s": round(metrics.claim_extract_wall_ms / 1000, 3),
            "validate_wall_s": round(metrics.claim_validation_wall_ms / 1000, 3),
            "extract_peak": metrics.claim_extract_peak_concurrency,
            "validate_peak": metrics.claim_validation_peak_concurrency,
            "extract_calls": metrics.extraction_llm_calls,
            "validation_calls": metrics.llm_validation_calls,
            "raw": metrics.candidate_claims_generated,
            "accepted": metrics.claims_accepted,
            "unique": metrics.unique_claims_persisted,
            "failures": len(metrics.failures),
            "prevalidate_hits": metrics.claim_prevalidate_exact_dedup_hits,
        }
        rows.append(row)
        print(json.dumps(row, indent=2))

    out = Path("artifacts/benchmarks/s1f_claim_concurrency_sensitivity.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\nWrote {out}")
    print("\n| Metric | " + " | ".join(f"c={r['concurrency']}" for r in rows) + " |")
    print("| ------ | " + " | ".join("---:" for _ in rows) + " |")
    for key in (
        "wall_s",
        "extract_wall_s",
        "validate_wall_s",
        "extract_calls",
        "validation_calls",
        "extract_peak",
        "validate_peak",
        "accepted",
        "failures",
    ):
        print(
            f"| {key} | "
            + " | ".join(str(r[key]) for r in rows)
            + " |"
        )


if __name__ == "__main__":
    main()
