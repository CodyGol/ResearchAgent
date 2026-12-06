"""Tests for S1e bounded evidence extraction concurrency."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from domain.models import Source, SourceQuality, SourceType
from services.evidence_pipeline import process_sources_for_evidence
from services.evidence_schemas import CandidateEvidenceItem, EvidenceExtractionOutput
from services.incremental_refine import merge_sources_preserving_ids, source_identity_key


def _source(sid: int, content: str, domain: str = "example.com") -> Source:
    return Source(
        id=sid,
        research_run_id=1,
        url=f"https://{domain}/{sid}",
        title=f"Source {sid}",
        content=content,
        content_hash=f"hash-{sid}",
        source_type=SourceType.WEB,
        source_quality=SourceQuality.REPUTABLE_SECONDARY,
        metadata={"domain": domain, "canonical_url": f"https://{domain}/{sid}"},
    )


def _candidate(text: str) -> CandidateEvidenceItem:
    return CandidateEvidenceItem(
        text=text,
        evidence_type="statistic",
        relevance="relevant",
        locator="sentence 1",
        context="",
    )


def _llm_by_source(mapping: dict[int, list[CandidateEvidenceItem]]) -> MagicMock:
    mock = MagicMock()
    structured = MagicMock()

    async def ainvoke(messages):
        content = str(messages)
        for sid, cands in mapping.items():
            # extractor prompt includes source URL/title/content
            if f"/{sid}" in content or f"Source {sid}" in content:
                return EvidenceExtractionOutput(evidence=cands)
        # fallback: first mapping
        first = next(iter(mapping.values()))
        return EvidenceExtractionOutput(evidence=first)

    structured.ainvoke = AsyncMock(side_effect=ainvoke)
    mock.with_structured_output = MagicMock(return_value=structured)
    return mock


class TestEvidenceConcurrencyBounds:
    @pytest.mark.asyncio
    async def test_peak_concurrency_bounded(self):
        texts = [
            f"Alpha fact number {i} about widgets and pricing details here."
            for i in range(6)
        ]
        sources = [_source(i + 1, texts[i], domain=f"d{i}.example") for i in range(6)]
        mapping = {
            s.id: [_candidate(texts[i])]
            for i, s in enumerate(sources)
        }

        peak = {"v": 0}
        current = {"v": 0}
        original_extract = None

        async def slow_extract(source, research_question, llm=None):
            current["v"] += 1
            peak["v"] = max(peak["v"], current["v"])
            await asyncio.sleep(0.05)
            try:
                cands = mapping[source.id]
                return list(cands)
            finally:
                current["v"] -= 1

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=slow_extract,
        ):
            evidence, metrics = await process_sources_for_evidence(
                sources,
                "widgets pricing",
                research_run_id=1,
                llm=MagicMock(),
                max_concurrency=3,
            )

        assert metrics.evidence_source_task_count == 6
        assert metrics.evidence_peak_concurrency <= 3
        assert peak["v"] <= 3
        assert metrics.evidence_max_concurrency == 3
        assert len(evidence) == 6

    @pytest.mark.asyncio
    async def test_serial_fallback_peak_one(self):
        sources = [
            _source(1, "Fact one about alpha beta gamma."),
            _source(2, "Fact two about alpha beta gamma."),
            _source(3, "Fact three about alpha beta gamma."),
        ]
        current = {"v": 0}
        peak = {"v": 0}

        async def slow_extract(source, research_question, llm=None):
            current["v"] += 1
            peak["v"] = max(peak["v"], current["v"])
            await asyncio.sleep(0.03)
            current["v"] -= 1
            return [_candidate(source.content)]

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=slow_extract,
        ):
            evidence, metrics = await process_sources_for_evidence(
                sources,
                "alpha",
                research_run_id=1,
                max_concurrency=1,
            )

        assert peak["v"] == 1
        assert metrics.evidence_peak_concurrency == 1
        assert len(evidence) == 3


class TestEvidenceConcurrencyEquivalence:
    @pytest.mark.asyncio
    async def test_concurrency_1_vs_3_equivalent(self):
        contents = [
            "Company X reported revenue of $10 billion in 2024.",
            "Company Y launched product Z in March 2024.",
            "Company Z never reported $10 billion; it posted $8 billion.",
        ]
        sources = [
            _source(i + 1, contents[i], domain=f"pub{i}.example")
            for i in range(3)
        ]
        mapping = {
            1: [_candidate(contents[0])],
            2: [_candidate(contents[1])],
            3: [_candidate(contents[2])],
        }

        async def extract(source, research_question, llm=None):
            return list(mapping[source.id])

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            ev1, m1 = await process_sources_for_evidence(
                sources, "revenue", 1, max_concurrency=1
            )
            ev3, m3 = await process_sources_for_evidence(
                sources, "revenue", 1, max_concurrency=3
            )

        def sig(items):
            return [
                (
                    e.source_id,
                    e.exact_text,
                    e.normalized_text,
                    e.metadata.get("fingerprint"),
                    e.match_type.value if e.match_type else None,
                )
                for e in items
            ]

        assert sig(ev1) == sig(ev3)
        assert m1.validated_count == m3.validated_count == 3
        assert m1.rejected_count == m3.rejected_count


class TestEvidenceOrderingAndFailures:
    @pytest.mark.asyncio
    async def test_out_of_order_completion_preserves_source_order(self):
        sources = [
            _source(1, "First source unique sentence about apples."),
            _source(2, "Second source unique sentence about bananas."),
            _source(3, "Third source unique sentence about cherries."),
        ]
        delays = {1: 0.08, 2: 0.05, 3: 0.01}  # 3 finishes first

        async def extract(source, research_question, llm=None):
            await asyncio.sleep(delays[source.id])
            return [_candidate(source.content)]

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            evidence, metrics = await process_sources_for_evidence(
                sources, "fruit", 1, max_concurrency=3
            )

        assert [e.source_id for e in evidence] == [1, 2, 3]
        assert metrics.evidence_peak_concurrency <= 3

    @pytest.mark.asyncio
    async def test_verbatim_rejection_unchanged(self):
        sources = [
            _source(1, "The sky is blue on clear days."),
        ]

        async def extract(source, research_question, llm=None):
            return [_candidate("The moon is made of cheese.")]  # not in source

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            evidence, metrics = await process_sources_for_evidence(
                sources, "sky", 1, max_concurrency=3
            )

        assert evidence == []
        assert metrics.rejected_count >= 1
        assert metrics.validation_failures >= 1

    @pytest.mark.asyncio
    async def test_failure_isolation(self):
        sources = [
            _source(1, "Good source one with a clear factual sentence."),
            _source(2, "Good source two with another clear factual sentence."),
            _source(3, "Good source three with yet another factual sentence."),
        ]

        async def extract(source, research_question, llm=None):
            if source.id == 2:
                raise RuntimeError("boom")
            return [_candidate(source.content)]

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            evidence, metrics = await process_sources_for_evidence(
                sources, "facts", 1, max_concurrency=3
            )

        assert metrics.extraction_failures == 1
        assert {e.source_id for e in evidence} == {1, 3}
        assert metrics.validated_count == 2


class TestS1cInteraction:
    def test_delta_sources_only_for_round_two(self):
        a = _source(1, "content A", domain="a.example")
        b = _source(2, "content B", domain="b.example")
        c = _source(3, "content C", domain="c.example")
        delta = merge_sources_preserving_ids([a, b], [a, b, c])
        assert delta.sources_new == 1
        assert len(delta.to_process) == 1
        assert source_identity_key(delta.to_process[0]).startswith("https://c.example")

    @pytest.mark.asyncio
    async def test_concurrency_over_delta_only(self):
        """Round-1 processes only C; concurrency must not expand to A/B."""
        c = _source(3, "Only new source content about delta facts.")
        processed: list[int] = []

        async def extract(source, research_question, llm=None):
            processed.append(source.id)
            return [_candidate(source.content)]

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            evidence, metrics = await process_sources_for_evidence(
                [c],
                "delta",
                research_run_id=1,
                max_concurrency=3,
            )

        assert processed == [3]
        assert metrics.evidence_source_task_count == 1
        assert len(evidence) == 1


class TestEvidenceConcurrencyMetrics:
    @pytest.mark.asyncio
    async def test_metrics_wall_less_than_serial_with_delays(self):
        sources = [
            _source(i + 1, f"Unique factual sentence number {i} about topic.")
            for i in range(3)
        ]

        async def extract(source, research_question, llm=None):
            await asyncio.sleep(0.06)
            return [_candidate(source.content)]

        with patch(
            "services.evidence_pipeline.extract_candidates_from_source",
            side_effect=extract,
        ):
            _, m1 = await process_sources_for_evidence(
                sources, "topic", 1, max_concurrency=1
            )
            _, m3 = await process_sources_for_evidence(
                sources, "topic", 1, max_concurrency=3
            )

        assert m3.evidence_source_task_count == m1.evidence_source_task_count == 3
        assert m3.evidence_peak_concurrency <= 3
        assert m3.processing_time_ms < m1.processing_time_ms
        assert m3.extraction_failures == 0
