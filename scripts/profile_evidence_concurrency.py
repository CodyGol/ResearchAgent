"""Controlled A/B microbench for S1e evidence extraction concurrency.

Runs equal source work with EVIDENCE_MAX_CONCURRENCY=1 vs 3.
Prefer live LLM when available; falls back to timed mock extract.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

from domain.models import Source, SourceQuality, SourceType
from services.evidence_pipeline import process_sources_for_evidence


CONTENTS = [
    "Anthropic Claude Sonnet pricing is listed per million tokens on official docs.",
    "OpenAI GPT-4o input pricing is published on the openai.com pricing page.",
    "Google Gemini Flash pricing is available on cloud.google.com documentation.",
    "Azure OpenAI Service publishes model pricing in Microsoft Learn articles.",
    "AWS Bedrock lists foundation model inference prices by region and provider.",
    "Cohere Command model pricing appears on the Cohere pricing documentation site.",
]


def _source(i: int, content: str) -> Source:
    domain = f"vendor{i}.example"
    url = f"https://{domain}/pricing"
    return Source(
        id=i + 1,
        research_run_id=1,
        url=url,
        title=f"Pricing {i}",
        content=content,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        source_type=SourceType.WEB,
        source_quality=SourceQuality.REPUTABLE_SECONDARY,
        metadata={"domain": domain, "canonical_url": url},
    )


async def run_once(sources: list[Source], concurrency: int, *, live: bool):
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
    evidence, metrics = await process_sources_for_evidence(
        sources,
        "What is LLM API pricing?",
        research_run_id=1,
        llm=llm,
        max_concurrency=concurrency,
    )
    wall_s = time.perf_counter() - t0
    return evidence, metrics, wall_s


def _pct(a: float, b: float) -> str:
    if a == 0:
        return "n/a"
    return f"{((b - a) / a) * 100:.1f}%"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--sources", type=int, default=6)
    args = parser.parse_args()

    n = max(1, min(args.sources, len(CONTENTS)))
    sources = [_source(i, CONTENTS[i]) for i in range(n)]

    if not args.live:
        # Timed mock equal work
        from unittest.mock import patch
        from services.evidence_schemas import CandidateEvidenceItem

        async def extract(source, research_question, llm=None):
            await asyncio.sleep(0.4)  # simulate LLM latency
            return [
                CandidateEvidenceItem(
                    text=source.content,
                    evidence_type="statistic",
                    relevance="pricing",
                    locator="s1",
                    context="",
                )
            ]

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            ev1, m1, w1 = await run_once(sources, 1, live=False)
            ev3, m3, w3 = await run_once(sources, 3, live=False)
    else:
        ev1, m1, w1 = await run_once(sources, 1, live=True)
        ev3, m3, w3 = await run_once(sources, 3, live=True)

    print("S1e controlled A/B — evidence extraction concurrency")
    print(f"mode={'live' if args.live else 'mock-delay'} sources={n}")
    print()
    rows = [
        ("Source tasks", m1.evidence_source_task_count, m3.evidence_source_task_count, "—"),
        ("Evidence produced", len(ev1), len(ev3), "—"),
        ("Validated count", m1.validated_count, m3.validated_count, "—"),
        ("Rejected", m1.rejected_count, m3.rejected_count, "—"),
        ("Extraction failures", m1.extraction_failures, m3.extraction_failures, "—"),
        ("Peak concurrency", m1.evidence_peak_concurrency, m3.evidence_peak_concurrency, "—"),
        ("Evidence wall (s)", round(w1, 2), round(w3, 2), _pct(w1, w3)),
        ("Metrics wall (ms)", m1.processing_time_ms, m3.processing_time_ms, _pct(m1.processing_time_ms, m3.processing_time_ms)),
    ]
    print(f"{'Metric':<22} {'concurrency=1':>14} {'concurrency=3':>14} {'Change':>10}")
    print("-" * 64)
    for name, a, b, ch in rows:
        print(f"{name:<22} {a:>14} {b:>14} {ch:>10}")

    # Equivalence of fingerprints
    fp1 = [e.metadata.get("fingerprint") for e in ev1]
    fp3 = [e.metadata.get("fingerprint") for e in ev3]
    print()
    print("fingerprint_order_equal", fp1 == fp3)
    print("source_id_order", [e.source_id for e in ev1], [e.source_id for e in ev3])


if __name__ == "__main__":
    asyncio.run(main())
