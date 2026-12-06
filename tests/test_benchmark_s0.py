"""Unit tests for S0 benchmark harness (deterministic; no live LLM/search)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from benchmarks.compare import compare_reports, format_comparison
from benchmarks.evaluators import evaluate_state
from benchmarks.fixtures import load_fixture
from benchmarks.harness import (
    evaluate_fixture_case,
    filter_cases,
    load_cases,
    run_benchmark,
    seed_performance_from_opt1,
)
from benchmarks.metrics import extract_case_metrics
from benchmarks.report import load_report_json, save_report_json
from benchmarks.schema import BenchmarkCase, BenchmarkCategory, BenchmarkTier, CaseMode, ExpectedBehavior
from services.decision_synthesis_schemas import RecommendationStatus

ROOT = Path(__file__).resolve().parents[1]
OPT1 = ROOT / "latency_profile_opt1.json"


def test_dataset_loads_and_covers_taxonomy():
    cases = load_cases()
    assert 30 <= len(cases) <= 60
    categories = {c.category for c in cases}
    required = {
        BenchmarkCategory.FAST_SIMPLE,
        BenchmarkCategory.STANDARD_RESEARCH,
        BenchmarkCategory.TWO_OPTION_DECISION,
        BenchmarkCategory.MULTI_OPTION_DECISION,
        BenchmarkCategory.CONTRADICTORY_EVIDENCE,
        BenchmarkCategory.INSUFFICIENT_ABSTENTION,
        BenchmarkCategory.CRITIC_LOOP,
        BenchmarkCategory.DATE_SENSITIVE,
        BenchmarkCategory.DUPLICATE_CLAIMS,
        BenchmarkCategory.CROSS_SOURCE_VERIFICATION,
    }
    assert required.issubset(categories)


def test_filter_core_includes_smoke():
    cases = load_cases()
    selected = filter_cases(cases, tiers={BenchmarkTier.CORE})
    tiers = {c.tier for c in selected}
    assert BenchmarkTier.SMOKE in tiers
    assert BenchmarkTier.CORE in tiers
    assert BenchmarkTier.FULL not in tiers


def test_fixture_recommend_passes_hard_gates():
    case = BenchmarkCase(
        id="t",
        category=BenchmarkCategory.TWO_OPTION_DECISION,
        tier=BenchmarkTier.SMOKE,
        mode=CaseMode.FIXTURE,
        query="q",
        fixture_id="two_option_recommend",
        expected=ExpectedBehavior(
            decision_status=RecommendationStatus.RECOMMEND,
            recommendation="Acme",
            require_decision_brief=True,
            required_relation_types=["supports"],
            max_unsupported_material_claims=0,
        ),
    )
    result = evaluate_fixture_case(case)
    assert result.hard_passed, [g.model_dump() for g in result.gates if not g.passed]
    assert result.metrics.accepted_claim_count == 2
    assert result.metrics.decision_status == "recommend"


def test_fixture_abstention_hard_gate():
    case = BenchmarkCase(
        id="t",
        category=BenchmarkCategory.INSUFFICIENT_ABSTENTION,
        tier=BenchmarkTier.SMOKE,
        mode=CaseMode.FIXTURE,
        query="q",
        fixture_id="insufficient_basis",
        expected=ExpectedBehavior(
            must_abstain=True,
            decision_status=RecommendationStatus.INSUFFICIENT_BASIS,
            require_decision_brief=True,
        ),
    )
    result = evaluate_fixture_case(case)
    assert result.hard_passed


def test_negative_control_evidence_integrity():
    cases = [c for c in load_cases() if c.id == "negative_broken_evidence_integrity"]
    assert len(cases) == 1
    result = evaluate_fixture_case(cases[0])
    assert result.hard_passed
    assert any(g.name == "negative_control" and g.passed for g in result.gates)


def test_contradiction_requires_relations():
    state = load_fixture("contradiction")
    case = BenchmarkCase(
        id="t",
        category=BenchmarkCategory.CONTRADICTORY_EVIDENCE,
        tier=BenchmarkTier.SMOKE,
        mode=CaseMode.FIXTURE,
        query="q",
        expected=ExpectedBehavior(
            required_relation_types=["supports", "contradicts"],
            required_knowledge_buckets=["disputed"],
        ),
    )
    gates = evaluate_state(case, state)
    assert all(g.passed for g in gates if g.name in {"required_relation_types", "knowledge_state_agreement"})


def test_metrics_mark_token_cost_unavailable():
    state = load_fixture("two_option_recommend")
    case = BenchmarkCase(
        id="t",
        category=BenchmarkCategory.TWO_OPTION_DECISION,
        tier=BenchmarkTier.SMOKE,
        mode=CaseMode.FIXTURE,
        query="q",
    )
    metrics = extract_case_metrics(case, state)
    assert metrics.token_usage_available is False
    assert metrics.cost_available is False
    assert metrics.stage_latencies_s.get("claim_extractor") == 60.0


@pytest.mark.asyncio
async def test_smoke_benchmark_passes():
    report = await run_benchmark(
        tiers={BenchmarkTier.SMOKE},
        include_live=False,
        label="test-smoke",
    )
    report = seed_performance_from_opt1(report, OPT1)
    assert report.verdict.startswith("PASS"), report.verdict
    quality = report.aggregates["quality"]
    assert quality["hard_cases_passed"] == quality["hard_cases_total"]
    assert report.aggregates["performance"].get("two_option_seed_wall_s") == pytest.approx(348.98)


@pytest.mark.asyncio
async def test_compare_identical_reports_pass(tmp_path: Path):
    report = await run_benchmark(tiers={BenchmarkTier.SMOKE}, include_live=False, label="a")
    path = tmp_path / "r.json"
    save_report_json(report, path)
    loaded = load_report_json(path)
    comparison = compare_reports(loaded, loaded)
    assert comparison["verdict"].startswith("PASS")
    text = format_comparison(comparison)
    assert "Quality" in text


def test_cases_json_is_valid_json():
    path = ROOT / "benchmarks" / "cases" / "phase3c_benchmark.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    ids = [c["id"] for c in data]
    assert len(ids) == len(set(ids))
