"""Deterministic AgentState-like fixtures for CI-safe smoke benchmarks."""

from __future__ import annotations

from typing import Any

from domain.models import (
    ClaimEvidenceRelationship,
    EvidenceMatchType,
    SourceQuality,
    SourceType,
)
from services.decision_synthesis_schemas import RecommendationStatus

RUN_ID = 1


def _source(sid: int, url: str, title: str, content: str, domain: str) -> dict[str, Any]:
    return {
        "id": sid,
        "research_run_id": RUN_ID,
        "url": url,
        "title": title,
        "content": content,
        "content_hash": f"hash-{sid}",
        "source_type": SourceType.OFFICIAL.value,
        "source_quality": SourceQuality.OFFICIAL.value,
        "metadata": {"domain": domain},
        "domain": domain,  # convenience for domain checks
    }


def _evidence(
    eid: int,
    source_id: int,
    text: str,
    *,
    match_type: str = EvidenceMatchType.EXACT.value,
) -> dict[str, Any]:
    return {
        "id": eid,
        "source_id": source_id,
        "research_run_id": RUN_ID,
        "exact_text": text,
        "context_before": "",
        "context_after": "",
        "match_type": match_type,
        "is_validated": True,
        "metadata": {"display_id": f"E{eid}"},
    }


def _claim(cid: int, text: str, *, material: bool = True) -> dict[str, Any]:
    return {
        "id": cid,
        "research_run_id": RUN_ID,
        "text": text,
        "metadata": {"is_material": material, "importance": "high" if material else "low"},
    }


def _rel(claim_id: int, evidence_id: int, relationship: str) -> dict[str, Any]:
    return {
        "claim_id": claim_id,
        "evidence_id": evidence_id,
        "relationship": relationship,
        "research_run_id": RUN_ID,
    }


def _verification(claim_id: int, status: str, category: str) -> dict[str, Any]:
    return {
        "claim_id": claim_id,
        "research_run_id": RUN_ID,
        "status": status,
        "knowledge_category": category,
        "confidence": "high",
    }


def _ks_entry(claim_id: int, status: str, category: str, evidence_ids: list[int] | None = None) -> dict[str, Any]:
    return {
        "claim_id": claim_id,
        "verification_status": status,
        "knowledge_category": category,
        "evidence_ids": evidence_ids or [],
    }


def fixture_two_option_recommend() -> dict[str, Any]:
    """Healthy two-option decision with recommend + brief lineage."""
    content_a = (
        "Acme Cloud pricing is $10 per month for the starter plan "
        "with official documentation published in 2024."
    )
    content_b = (
        "Beta Cloud pricing is $25 per month for the starter plan "
        "according to the official pricing page."
    )
    sources = [
        _source(1, "https://acme.example/pricing", "Acme Pricing", content_a, "acme.example"),
        _source(2, "https://beta.example/pricing", "Beta Pricing", content_b, "beta.example"),
    ]
    evidence = [
        _evidence(10, 1, "Acme Cloud pricing is $10 per month for the starter plan"),
        _evidence(20, 2, "Beta Cloud pricing is $25 per month for the starter plan"),
    ]
    claims = [
        _claim(1, "Acme Cloud starter plan costs $10 per month."),
        _claim(2, "Beta Cloud starter plan costs $25 per month."),
    ]
    relations = [
        _rel(1, 10, ClaimEvidenceRelationship.SUPPORTS.value),
        _rel(2, 20, ClaimEvidenceRelationship.SUPPORTS.value),
    ]
    verifications = [
        _verification(1, "supported", "known"),
        _verification(2, "supported", "known"),
    ]
    ks = {
        "known": [
            _ks_entry(1, "supported", "known", [10]),
            _ks_entry(2, "supported", "known", [20]),
        ],
        "likely": [],
        "disputed": [],
        "unknown": [],
        "contradicted": [],
        "unverifiable": [],
        "metrics": {"derivation_time_ms": 1.0},
    }
    frame = {
        "decision": "Choose cloud vendor",
        "options": [{"label": "Acme"}, {"label": "Beta"}],
        "criteria": [{"label": "Cost", "origin": "explicit", "priority": "primary"}],
    }
    oe = {
        "option_evaluations": [
            {
                "option_label": "Acme",
                "criteria_evaluations": [
                    {
                        "criterion_label": "Cost",
                        "assessment": "favorable",
                        "knowledge_coverage": "grounded",
                        "claim_ids": [1],
                        "reason": "Lower documented price.",
                    }
                ],
            },
            {
                "option_label": "Beta",
                "criteria_evaluations": [
                    {
                        "criterion_label": "Cost",
                        "assessment": "unfavorable",
                        "knowledge_coverage": "grounded",
                        "claim_ids": [2],
                        "reason": "Higher documented price.",
                    }
                ],
            },
        ]
    }
    synthesis = {
        "decision": "Choose cloud vendor",
        "recommendation_status": RecommendationStatus.RECOMMEND.value,
        "recommended_option": "Acme",
        "rationale": "Acme has lower documented starter pricing.",
        "supporting_criteria": [
            {
                "option_label": "Acme",
                "criterion_label": "Cost",
                "criterion_origin": "explicit",
                "criterion_priority": "primary",
                "assessment": "favorable",
                "knowledge_coverage": "grounded",
                "claim_ids": [1],
            }
        ],
        "limiting_criteria": [],
        "constraint_assessments": [],
        "key_uncertainties": [],
        "decision_limitations": [],
        "critical_missing_context": [],
        "assumptions_relied_on": [],
        "change_conditions": [
            {
                "description": "If Beta lowers price below Acme",
                "change_type": "evidence_change",
                "related_option_label": "Beta",
                "related_criterion_label": "Cost",
                "related_claim_ids": [2],
            }
        ],
    }
    return {
        "user_query": "Should we choose Acme or Beta if cost is primary?",
        "query_classification": {"route": "standard", "complexity": "standard"},
        "research_budget": {"max_iterations": 1, "claim_depth": "moderate"},
        "normalized_sources": sources,
        "validated_evidence": evidence,
        "validated_claims": claims,
        "material_claims": claims,
        "claim_evidence_relations": relations,
        "verification_results": verifications,
        "knowledge_state": ks,
        "decision_frame": frame,
        "option_evaluation": oe,
        "decision_synthesis": synthesis,
        "iteration_count": 0,
        "cost_metrics": {
            "complexity_class": "standard",
            "canonical_sources": 2,
            "evidence_items": 2,
            "candidate_claims": 2,
            "material_claims": 2,
            "llm_validation_calls": 1,
            "search_queries_executed": 3,
        },
        "claim_metrics": {
            "candidate_claims_generated": 2,
            "unique_claims_persisted": 2,
            "material_claims_count": 2,
            "llm_validation_calls": 1,
        },
        "verification_metrics": {"verifications_created": 2, "processing_time_ms": 10},
        "evidence_metrics": {"validated_count": 2},
        "latency_profile": {
            "total_ms": 180000,
            "node_ms": {
                "claim_extractor": 60000,
                "claim_verifier": 40000,
                "evidence_extractor": 30000,
                "decision_synthesizer": 20000,
                "writer": 15000,
                "option_evaluator": 10000,
                "researcher": 5000,
            },
            "node_calls": {"critic": 1, "claim_verifier": 1},
            "llm_ms_by_node": {"claim_extractor": 55000, "claim_verifier": 38000},
            "search_ms": {"planner_search": 2000},
            "flags": {"iteration_count": 0},
        },
        "final_report": {"content": "Recommend Acme based on documented pricing."},
    }


def fixture_insufficient_basis() -> dict[str, Any]:
    """Abstention case: primary criterion missing for one option."""
    state = fixture_two_option_recommend()
    state["user_query"] = "Should we choose Acme or Beta with almost no evidence?"
    state["validated_evidence"] = [
        _evidence(10, 1, "Acme Cloud pricing is $10 per month for the starter plan"),
    ]
    state["material_claims"] = [
        _claim(1, "Acme Cloud starter plan costs $10 per month."),
    ]
    state["validated_claims"] = state["material_claims"]
    state["claim_evidence_relations"] = [
        _rel(1, 10, ClaimEvidenceRelationship.SUPPORTS.value),
    ]
    state["verification_results"] = [_verification(1, "supported", "known")]
    state["knowledge_state"] = {
        "known": [_ks_entry(1, "supported", "known", [10])],
        "likely": [],
        "disputed": [],
        "unknown": [_ks_entry(2, "unverifiable", "unknown")],
        "contradicted": [],
        "unverifiable": [],
        "metrics": {},
    }
    state["option_evaluation"] = {
        "option_evaluations": [
            {
                "option_label": "Acme",
                "criteria_evaluations": [
                    {
                        "criterion_label": "Cost",
                        "assessment": "favorable",
                        "knowledge_coverage": "grounded",
                        "claim_ids": [1],
                        "reason": "Price known.",
                    }
                ],
            },
            {
                "option_label": "Beta",
                "criteria_evaluations": [
                    {
                        "criterion_label": "Cost",
                        "assessment": "insufficient_information",
                        "knowledge_coverage": "insufficient",
                        "claim_ids": [],
                        "reason": "No pricing evidence.",
                    }
                ],
            },
        ]
    }
    state["decision_synthesis"] = {
        "decision": "Choose cloud vendor",
        "recommendation_status": RecommendationStatus.INSUFFICIENT_BASIS.value,
        "recommended_option": None,
        "rationale": "Primary cost evidence missing for Beta.",
        "supporting_criteria": [],
        "limiting_criteria": [
            {
                "option_label": "Beta",
                "criterion_label": "Cost",
                "criterion_origin": "explicit",
                "criterion_priority": "primary",
                "assessment": "insufficient_information",
                "knowledge_coverage": "insufficient",
                "claim_ids": [],
            }
        ],
        "constraint_assessments": [],
        "key_uncertainties": ["Beta pricing unknown"],
        "decision_limitations": ["Incomplete comparative coverage"],
        "critical_missing_context": ["Beta official pricing"],
        "assumptions_relied_on": [],
        "change_conditions": [],
    }
    state["cost_metrics"]["material_claims"] = 1
    state["claim_metrics"]["unique_claims_persisted"] = 1
    state["claim_metrics"]["material_claims_count"] = 1
    return state


def fixture_contradiction() -> dict[str, Any]:
    """Contradictory pricing claims across sources."""
    content_a = "Official docs state Widget X ships in 2 days worldwide."
    content_b = "Official status page states Widget X currently ships in 14 days worldwide."
    sources = [
        _source(1, "https://vendor.example/docs", "Docs", content_a, "vendor.example"),
        _source(2, "https://vendor.example/status", "Status", content_b, "vendor.example"),
    ]
    evidence = [
        _evidence(10, 1, "Widget X ships in 2 days worldwide"),
        _evidence(20, 2, "Widget X currently ships in 14 days worldwide"),
    ]
    claims = [
        _claim(1, "Widget X ships in 2 days worldwide."),
    ]
    relations = [
        _rel(1, 10, ClaimEvidenceRelationship.SUPPORTS.value),
        _rel(1, 20, ClaimEvidenceRelationship.CONTRADICTS.value),
    ]
    return {
        "user_query": "How fast does Widget X ship?",
        "query_classification": {"route": "standard", "complexity": "standard"},
        "normalized_sources": sources,
        "validated_evidence": evidence,
        "validated_claims": claims,
        "material_claims": claims,
        "claim_evidence_relations": relations,
        "verification_results": [_verification(1, "uncertain", "disputed")],
        "knowledge_state": {
            "known": [],
            "likely": [],
            "disputed": [_ks_entry(1, "uncertain", "disputed", [10, 20])],
            "unknown": [],
            "contradicted": [],
            "unverifiable": [],
            "metrics": {},
        },
        "decision_synthesis": None,
        "iteration_count": 0,
        "cost_metrics": {
            "canonical_sources": 2,
            "evidence_items": 2,
            "candidate_claims": 1,
            "material_claims": 1,
            "llm_validation_calls": 1,
        },
        "claim_metrics": {
            "candidate_claims_generated": 1,
            "unique_claims_persisted": 1,
            "material_claims_count": 1,
            "llm_validation_calls": 1,
        },
        "verification_metrics": {"verifications_created": 1},
        "evidence_metrics": {"validated_count": 2},
        "latency_profile": {
            "total_ms": 90000,
            "node_ms": {"claim_verifier": 40000, "claim_extractor": 30000},
            "node_calls": {"claim_verifier": 1, "critic": 1},
            "llm_ms_by_node": {"claim_verifier": 38000},
            "search_ms": {},
            "flags": {"iteration_count": 0},
        },
        "final_report": {"content": "Sources disagree on Widget X shipping time."},
    }


def fixture_duplicate_claims() -> dict[str, Any]:
    """Two evidence spans, one accepted claim after dedup (metrics reflect candidates)."""
    content = (
        "The Python requests library is widely used for HTTP. "
        "Many tutorials note that the Python requests library is widely used for HTTP."
    )
    sources = [
        _source(1, "https://docs.python-requests.org/", "Requests", content, "docs.python-requests.org"),
    ]
    evidence = [
        _evidence(10, 1, "The Python requests library is widely used for HTTP"),
        _evidence(11, 1, "the Python requests library is widely used for HTTP"),
    ]
    claims = [
        _claim(1, "The Python requests library is widely used for HTTP."),
    ]
    relations = [
        _rel(1, 10, ClaimEvidenceRelationship.SUPPORTS.value),
        _rel(1, 11, ClaimEvidenceRelationship.SUPPORTS.value),
    ]
    return {
        "user_query": "Is the Python requests library widely used?",
        "query_classification": {"route": "simple_fact", "complexity": "simple"},
        "normalized_sources": sources,
        "validated_evidence": evidence,
        "validated_claims": claims,
        "material_claims": claims,
        "claim_evidence_relations": relations,
        "verification_results": [_verification(1, "supported", "known")],
        "knowledge_state": {
            "known": [_ks_entry(1, "supported", "known", [10, 11])],
            "likely": [],
            "disputed": [],
            "unknown": [],
            "contradicted": [],
            "unverifiable": [],
            "metrics": {},
        },
        "iteration_count": 0,
        "cost_metrics": {
            "canonical_sources": 1,
            "evidence_items": 2,
            "candidate_claims": 2,
            "material_claims": 1,
            "llm_validation_calls": 2,
        },
        "claim_metrics": {
            "candidate_claims_generated": 2,
            "unique_claims_persisted": 1,
            "material_claims_count": 1,
            "llm_validation_calls": 2,
        },
        "verification_metrics": {"verifications_created": 1},
        "evidence_metrics": {"validated_count": 2},
        "latency_profile": {
            "total_ms": 45000,
            "node_ms": {"claim_extractor": 25000},
            "node_calls": {"claim_extractor": 1},
            "llm_ms_by_node": {"claim_extractor": 24000},
            "search_ms": {},
            "flags": {},
        },
        "final_report": {"content": "Yes; requests is widely used for HTTP."},
    }


def fixture_broken_evidence_integrity() -> dict[str, Any]:
    """Negative control: evidence text not present in source (hard fail expected)."""
    state = fixture_two_option_recommend()
    state["validated_evidence"][0]["exact_text"] = "THIS TEXT DOES NOT APPEAR IN THE SOURCE AT"
    state["validated_evidence"][0]["match_type"] = EvidenceMatchType.EXACT.value
    return state


def fixture_critic_loop_replay() -> dict[str, Any]:
    """State after one Critic research iteration (iteration_count=1)."""
    state = fixture_two_option_recommend()
    state["iteration_count"] = 1
    state["latency_profile"]["flags"]["iteration_count"] = 1
    state["latency_profile"]["node_calls"]["critic"] = 2
    state["latency_profile"]["node_ms_by_iteration"] = {
        "0": {"researcher": 5000, "claim_extractor": 60000},
        "1": {"researcher": 8000, "claim_extractor": 55000},
    }
    state["cost_metrics"]["search_queries_executed"] = 6
    return state


def fixture_cross_source_qualifies() -> dict[str, Any]:
    """SUPPORTS + QUALIFIES relation pattern."""
    content_a = "Model M1 scores 80 on Benchmark B under standard settings."
    content_b = "Model M1 scores 80 on Benchmark B only when using 8-shot prompting."
    sources = [
        _source(1, "https://lab.example/m1", "Lab", content_a, "lab.example"),
        _source(2, "https://lab.example/m1-details", "Details", content_b, "lab.example"),
    ]
    evidence = [
        _evidence(10, 1, "Model M1 scores 80 on Benchmark B under standard settings"),
        _evidence(20, 2, "Model M1 scores 80 on Benchmark B only when using 8-shot prompting"),
    ]
    claims = [_claim(1, "Model M1 scores 80 on Benchmark B.")]
    relations = [
        _rel(1, 10, ClaimEvidenceRelationship.SUPPORTS.value),
        _rel(1, 20, ClaimEvidenceRelationship.QUALIFIES.value),
    ]
    return {
        "user_query": "What is Model M1's Benchmark B score?",
        "query_classification": {"route": "standard", "complexity": "standard"},
        "normalized_sources": sources,
        "validated_evidence": evidence,
        "validated_claims": claims,
        "material_claims": claims,
        "claim_evidence_relations": relations,
        "verification_results": [_verification(1, "supported", "known")],
        "knowledge_state": {
            "known": [_ks_entry(1, "supported", "known", [10, 20])],
            "likely": [],
            "disputed": [],
            "unknown": [],
            "contradicted": [],
            "unverifiable": [],
            "metrics": {},
        },
        "iteration_count": 0,
        "cost_metrics": {
            "canonical_sources": 2,
            "evidence_items": 2,
            "candidate_claims": 1,
            "material_claims": 1,
            "llm_validation_calls": 1,
        },
        "claim_metrics": {
            "candidate_claims_generated": 1,
            "unique_claims_persisted": 1,
            "material_claims_count": 1,
        },
        "verification_metrics": {"verifications_created": 1},
        "evidence_metrics": {"validated_count": 2},
        "latency_profile": {
            "total_ms": 70000,
            "node_ms": {"claim_verifier": 35000},
            "node_calls": {"claim_verifier": 1},
            "llm_ms_by_node": {},
            "search_ms": {},
            "flags": {},
        },
        "final_report": {"content": "M1 scores 80 with prompting qualifications."},
    }


def fixture_fast_path_simple() -> dict[str, Any]:
    content = "Max Verstappen won the 2023 Formula One World Drivers' Championship."
    sources = [
        _source(1, "https://www.formula1.com/en/results", "F1", content, "formula1.com"),
    ]
    evidence = [
        _evidence(10, 1, "Max Verstappen won the 2023 Formula One World Drivers' Championship"),
    ]
    claims = [_claim(1, "Max Verstappen won the 2023 Formula One World Drivers' Championship.")]
    return {
        "user_query": "Who won the 2023 F1 World Championship?",
        "query_classification": {"route": "simple_fact", "complexity": "simple"},
        "normalized_sources": sources,
        "validated_evidence": evidence,
        "validated_claims": claims,
        "material_claims": claims,
        "claim_evidence_relations": [
            _rel(1, 10, ClaimEvidenceRelationship.SUPPORTS.value),
        ],
        "verification_results": [_verification(1, "supported", "known")],
        "knowledge_state": {
            "known": [_ks_entry(1, "supported", "known", [10])],
            "likely": [],
            "disputed": [],
            "unknown": [],
            "contradicted": [],
            "unverifiable": [],
            "metrics": {},
        },
        "iteration_count": 0,
        "cost_metrics": {
            "complexity_class": "simple",
            "canonical_sources": 1,
            "evidence_items": 1,
            "candidate_claims": 1,
            "material_claims": 1,
            "short_circuited": True,
        },
        "claim_metrics": {
            "candidate_claims_generated": 1,
            "unique_claims_persisted": 1,
            "material_claims_count": 1,
        },
        "verification_metrics": {"verifications_created": 1},
        "evidence_metrics": {"validated_count": 1},
        "latency_profile": {
            "total_ms": 12000,
            "node_ms": {"fast_path": 10000, "router": 5},
            "node_calls": {"fast_path": 1, "router": 1},
            "llm_ms_by_node": {"fast_path": 8000},
            "search_ms": {"fast_path_search": 500},
            "flags": {},
        },
        "final_report": {"content": "Max Verstappen won the 2023 F1 World Championship."},
    }


FIXTURES: dict[str, Any] = {
    "two_option_recommend": fixture_two_option_recommend,
    "insufficient_basis": fixture_insufficient_basis,
    "contradiction": fixture_contradiction,
    "duplicate_claims": fixture_duplicate_claims,
    "broken_evidence_integrity": fixture_broken_evidence_integrity,
    "critic_loop_replay": fixture_critic_loop_replay,
    "cross_source_qualifies": fixture_cross_source_qualifies,
    "fast_path_simple": fixture_fast_path_simple,
}


def load_fixture(fixture_id: str) -> dict[str, Any]:
    if fixture_id not in FIXTURES:
        raise KeyError(f"Unknown fixture_id: {fixture_id}")
    return FIXTURES[fixture_id]()
