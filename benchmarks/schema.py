"""Typed schema for Phase 3C benchmark cases and results."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from services.decision_synthesis_schemas import RecommendationStatus
from services.query_router import ExecutionRoute


class BenchmarkTier(str, Enum):
    SMOKE = "smoke"
    CORE = "core"
    FULL = "full"


class BenchmarkCategory(str, Enum):
    FAST_SIMPLE = "fast_simple"
    STANDARD_RESEARCH = "standard_research"
    TWO_OPTION_DECISION = "two_option_decision"
    MULTI_OPTION_DECISION = "multi_option_decision"
    CONTRADICTORY_EVIDENCE = "contradictory_evidence"
    INSUFFICIENT_ABSTENTION = "insufficient_abstention"
    CRITIC_LOOP = "critic_loop"
    DATE_SENSITIVE = "date_sensitive"
    DUPLICATE_CLAIMS = "duplicate_claims"
    CROSS_SOURCE_VERIFICATION = "cross_source_verification"


class CaseMode(str, Enum):
    """fixture = deterministic state evaluation; live = full pipeline run."""

    FIXTURE = "fixture"
    LIVE = "live"


class ExpectedBehavior(BaseModel):
    """Structured expectations. Soft prose expectations are intentionally absent."""

    decision_status: RecommendationStatus | None = None
    allowed_decision_statuses: list[RecommendationStatus] = Field(default_factory=list)
    recommendation: str | None = None
    recommendation_contains: list[str] = Field(default_factory=list)
    must_abstain: bool = False
    allow_tentative_when_abstaining: bool = False
    required_relation_types: list[str] = Field(default_factory=list)
    required_knowledge_buckets: list[str] = Field(default_factory=list)
    forbidden_knowledge_buckets_empty: list[str] = Field(default_factory=list)
    required_source_domains: list[str] = Field(default_factory=list)
    max_unsupported_material_claims: int = 0
    require_decision_brief: bool = False
    require_evidence_integrity: bool = True
    require_claim_provenance: bool = True
    min_sources: int | None = None
    min_evidence: int | None = None
    min_accepted_claims: int | None = None
    min_verification_results: int | None = None
    min_research_iterations: int | None = None
    max_research_iterations: int | None = None
    route: ExecutionRoute | None = None
    notes: str | None = None


class BenchmarkCase(BaseModel):
    id: str
    category: BenchmarkCategory
    tier: BenchmarkTier
    mode: CaseMode
    query: str
    description: str = ""
    route_expectation: ExecutionRoute | None = None
    research_depth: Literal["standard", "deep", "fast", "any"] = "any"
    fixture_id: str | None = None
    expected: ExpectedBehavior = Field(default_factory=ExpectedBehavior)
    tags: list[str] = Field(default_factory=list)


class GateResult(BaseModel):
    name: str
    passed: bool
    severity: Literal["hard", "soft"]
    detail: str = ""
    available: bool = True


class CaseMetrics(BaseModel):
    """Per-case performance + volume metrics. Unavailable fields stay null."""

    case_id: str
    category: str
    mode: str
    route: str | None = None
    research_depth: str | None = None
    wall_time_seconds: float | None = None
    stage_latencies_s: dict[str, float] = Field(default_factory=dict)
    llm_total_s: float | None = None
    search_total_s: float | None = None
    token_usage: Any = None  # unavailable in Phase 3C cost_metrics
    token_usage_available: bool = False
    cost: Any = None
    cost_available: bool = False
    source_count: int | None = None
    evidence_count: int | None = None
    raw_claim_count: int | None = None
    accepted_claim_count: int | None = None
    dedup_claim_count: int | None = None
    material_claim_count: int | None = None
    llm_validation_calls: int | None = None
    verification_count: int | None = None
    research_iterations: int | None = None
    critic_node_calls: int | None = None
    decision_status: str | None = None
    recommendation: str | None = None
    error: str | None = None


class CaseResult(BaseModel):
    case: BenchmarkCase
    metrics: CaseMetrics
    gates: list[GateResult] = Field(default_factory=list)
    hard_passed: bool = True
    soft_passed: bool = True
    skipped: bool = False
    skip_reason: str | None = None


class BenchmarkRunMeta(BaseModel):
    label: str
    timestamp_utc: str
    git_commit: str | None = None
    benchmark_version: str
    model_name: str | None = None
    tiers: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    environment: dict[str, Any] = Field(default_factory=dict)


class BenchmarkReport(BaseModel):
    meta: BenchmarkRunMeta
    cases: list[CaseResult]
    aggregates: dict[str, Any] = Field(default_factory=dict)
    quality_gates: dict[str, Any] = Field(default_factory=dict)
    verdict: str = ""
