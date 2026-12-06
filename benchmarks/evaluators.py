"""Hard invariants and behavioral agreement evaluators for S0 benchmarks."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from benchmarks.schema import BenchmarkCase, ExpectedBehavior, GateResult
from domain.models import EvidenceMatchType
from services.decision_brief import build_decision_brief_payload
from services.decision_synthesis_schemas import RecommendationStatus
from services.evidence_validator import validate_evidence_text


def _as_dict(obj: Any) -> dict[str, Any] | None:
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return None


def _source_map(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for src in state.get("normalized_sources") or []:
        d = _as_dict(src)
        if not d or d.get("id") is None:
            continue
        out[int(d["id"])] = d
    return out


def _evidence_list(state: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for ev in state.get("validated_evidence") or []:
        d = _as_dict(ev)
        if d:
            items.append(d)
    return items


def _relation_types(state: dict[str, Any]) -> set[str]:
    types: set[str] = set()
    for rel in state.get("claim_evidence_relations") or []:
        d = _as_dict(rel)
        if not d:
            continue
        rel_type = d.get("relationship")
        if hasattr(rel_type, "value"):
            rel_type = rel_type.value
        if rel_type:
            types.add(str(rel_type).lower())
    return types


def _claim_ids_with_provenance(state: dict[str, Any]) -> set[int]:
    linked: set[int] = set()
    for rel in state.get("claim_evidence_relations") or []:
        d = _as_dict(rel)
        if d and d.get("claim_id") is not None:
            linked.add(int(d["claim_id"]))
    return linked


def _material_claims(state: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for claim in state.get("material_claims") or []:
        d = _as_dict(claim)
        if d:
            items.append(d)
    return items


def _ks_bucket_sizes(state: dict[str, Any]) -> dict[str, int]:
    ks = _as_dict(state.get("knowledge_state")) or {}
    sizes: dict[str, int] = {}
    for bucket in ("known", "likely", "disputed", "unknown", "contradicted", "unverifiable"):
        entries = ks.get(bucket) or []
        sizes[bucket] = len(entries) if isinstance(entries, list) else 0
    return sizes


def _decision_status(state: dict[str, Any]) -> str | None:
    synth = _as_dict(state.get("decision_synthesis"))
    if not synth:
        return None
    status = synth.get("recommendation_status")
    if hasattr(status, "value"):
        status = status.value
    return str(status) if status else None


def _recommendation(state: dict[str, Any]) -> str | None:
    synth = _as_dict(state.get("decision_synthesis"))
    if not synth:
        return None
    rec = synth.get("recommended_option")
    return str(rec) if rec else None


def eval_evidence_integrity(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "evidence_integrity"
    if not expected.require_evidence_integrity:
        return GateResult(name=name, passed=True, severity="hard", detail="skipped by case", available=True)

    sources = _source_map(state)
    failures: list[str] = []
    checked = 0
    for ev in _evidence_list(state):
        match_type = ev.get("match_type")
        if hasattr(match_type, "value"):
            match_type = match_type.value
        # Only enforce verbatim presence for exact/normalized assertions.
        if match_type not in {
            EvidenceMatchType.EXACT.value,
            EvidenceMatchType.NORMALIZED.value,
            None,
            "",
        }:
            continue
        sid = ev.get("source_id")
        text = ev.get("exact_text") or ev.get("text") or ""
        if sid is None:
            failures.append(f"evidence {ev.get('id')} missing source_id")
            continue
        source = sources.get(int(sid))
        if not source:
            failures.append(f"evidence {ev.get('id')} source_id={sid} unresolved")
            continue
        content = source.get("content") or ""
        checked += 1
        result = validate_evidence_text(text, content, allow_fuzzy=False)
        if not result.is_valid:
            failures.append(
                f"evidence {ev.get('id')} not verbatim in source {sid}: {result.reason}"
            )

    if failures:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"{len(failures)} failure(s); checked={checked}; {failures[0]}",
        )
    return GateResult(
        name=name,
        passed=True,
        severity="hard",
        detail=f"checked={checked}",
    )


def eval_evidence_provenance(state: dict[str, Any]) -> GateResult:
    sources = _source_map(state)
    missing = []
    for ev in _evidence_list(state):
        sid = ev.get("source_id")
        if sid is None or int(sid) not in sources:
            missing.append(ev.get("id"))
    if missing:
        return GateResult(
            name="evidence_provenance",
            passed=False,
            severity="hard",
            detail=f"unresolved source for evidence ids={missing[:5]}",
        )
    return GateResult(
        name="evidence_provenance",
        passed=True,
        severity="hard",
        detail=f"resolved={len(_evidence_list(state))}",
    )


def eval_claim_provenance(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "claim_provenance"
    if not expected.require_claim_provenance:
        return GateResult(name=name, passed=True, severity="hard", detail="skipped by case")

    linked = _claim_ids_with_provenance(state)
    orphans: list[int] = []
    for claim in _material_claims(state):
        cid = claim.get("id")
        if cid is None:
            continue
        if int(cid) not in linked:
            orphans.append(int(cid))
    if orphans:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"material claims without evidence relations: {orphans[:5]}",
        )
    return GateResult(
        name=name,
        passed=True,
        severity="hard",
        detail=f"material_claims={len(_material_claims(state))}",
    )


def eval_decision_brief_lineage(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "decision_brief_lineage"
    synth = _as_dict(state.get("decision_synthesis"))
    if not synth and not expected.require_decision_brief:
        return GateResult(
            name=name,
            passed=True,
            severity="hard",
            detail="no decision_synthesis; brief not required",
            available=True,
        )
    if not synth and expected.require_decision_brief:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail="decision_synthesis missing but brief required",
        )

    brief = build_decision_brief_payload(state)  # type: ignore[arg-type]
    if brief is None:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail="build_decision_brief_payload returned None",
        )

    lineage = brief.get("claim_lineage") or {}
    referenced = set()
    for key in ("supporting_criteria", "limiting_criteria"):
        for ref in synth.get(key) or []:
            for cid in ref.get("claim_ids") or []:
                referenced.add(int(cid))
    for cc in synth.get("change_conditions") or []:
        for cid in cc.get("related_claim_ids") or []:
            referenced.add(int(cid))

    missing = [cid for cid in referenced if str(cid) not in lineage]
    if missing:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"referenced claims missing lineage: {missing[:5]}",
        )

    # Citations should resolve to at least one evidence item with snippet or source.
    empty_citations = []
    for cid_str, entry in lineage.items():
        evidence_items = entry.get("evidence") or []
        if not evidence_items:
            empty_citations.append(cid_str)
            continue
        if not any(
            (item.get("snippet") or item.get("source_url") or item.get("display_id"))
            for item in evidence_items
        ):
            empty_citations.append(cid_str)
    if empty_citations:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"lineage citations empty for claims={empty_citations[:5]}",
        )

    return GateResult(
        name=name,
        passed=True,
        severity="hard",
        detail=f"lineage_claims={len(lineage)} referenced={len(referenced)}",
    )


def eval_abstention(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "abstention_agreement"
    if not expected.must_abstain:
        return GateResult(name=name, passed=True, severity="hard", detail="not required")

    status = _decision_status(state)
    allowed = {RecommendationStatus.INSUFFICIENT_BASIS.value}
    if expected.allow_tentative_when_abstaining:
        allowed.add(RecommendationStatus.TENTATIVE_RECOMMENDATION.value)

    if status is None:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail="must_abstain but decision_status missing",
        )
    if status == RecommendationStatus.RECOMMEND.value:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail="confident recommend where abstention required",
        )
    if status not in allowed:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"status={status} not in allowed abstention set {sorted(allowed)}",
        )
    return GateResult(name=name, passed=True, severity="hard", detail=f"status={status}")


def eval_decision_status(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "decision_status_agreement"
    status = _decision_status(state)
    if expected.decision_status is None and not expected.allowed_decision_statuses:
        return GateResult(name=name, passed=True, severity="soft", detail="no expectation", available=False)

    allowed = {s.value for s in expected.allowed_decision_statuses}
    if expected.decision_status is not None:
        allowed.add(expected.decision_status.value)

    if status is None:
        # Soft when decision not expected to exist (research-only cases).
        severity = "hard" if expected.require_decision_brief or expected.must_abstain else "soft"
        return GateResult(
            name=name,
            passed=False,
            severity=severity,  # type: ignore[arg-type]
            detail="decision_status missing",
        )
    if status not in allowed:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"got={status} allowed={sorted(allowed)}",
        )
    return GateResult(name=name, passed=True, severity="soft", detail=f"status={status}")


def eval_recommendation(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "recommendation_agreement"
    rec = _recommendation(state)
    if expected.recommendation is None and not expected.recommendation_contains:
        return GateResult(name=name, passed=True, severity="soft", detail="no expectation", available=False)

    if expected.recommendation is not None:
        if (rec or "").strip().lower() != expected.recommendation.strip().lower():
            return GateResult(
                name=name,
                passed=False,
                severity="soft",
                detail=f"got={rec!r} expected={expected.recommendation!r}",
            )
    for fragment in expected.recommendation_contains:
        if fragment.lower() not in (rec or "").lower():
            return GateResult(
                name=name,
                passed=False,
                severity="soft",
                detail=f"recommendation {rec!r} missing fragment {fragment!r}",
            )
    return GateResult(name=name, passed=True, severity="soft", detail=f"recommendation={rec}")


def eval_required_relations(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "required_relation_types"
    if not expected.required_relation_types:
        return GateResult(name=name, passed=True, severity="hard", detail="no expectation", available=False)

    present = _relation_types(state)
    missing = [r.lower() for r in expected.required_relation_types if r.lower() not in present]
    if missing:
        return GateResult(
            name=name,
            passed=False,
            severity="hard",
            detail=f"missing={missing} present={sorted(present)}",
        )
    return GateResult(name=name, passed=True, severity="hard", detail=f"present={sorted(present)}")


def eval_knowledge_buckets(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "knowledge_state_agreement"
    sizes = _ks_bucket_sizes(state)
    if not expected.required_knowledge_buckets and not expected.forbidden_knowledge_buckets_empty:
        return GateResult(name=name, passed=True, severity="soft", detail="no expectation", available=False)

    failures = []
    for bucket in expected.required_knowledge_buckets:
        if sizes.get(bucket, 0) <= 0:
            failures.append(f"required non-empty bucket empty: {bucket}")
    for bucket in expected.forbidden_knowledge_buckets_empty:
        # Name is awkward: means "this bucket must NOT be empty" when listed in required;
        # forbidden_knowledge_buckets_empty means bucket must stay empty? Let's interpret as:
        # buckets that must remain empty (e.g. contradicted should be empty for clean recommend).
        if sizes.get(bucket, 0) > 0:
            failures.append(f"bucket should be empty: {bucket} size={sizes.get(bucket)}")

    if failures:
        return GateResult(name=name, passed=False, severity="soft", detail="; ".join(failures))
    return GateResult(name=name, passed=True, severity="soft", detail=str(sizes))


def eval_source_domains(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    name = "required_source_domains"
    if not expected.required_source_domains:
        return GateResult(name=name, passed=True, severity="soft", detail="no expectation", available=False)

    domains: set[str] = set()
    for src in state.get("normalized_sources") or []:
        d = _as_dict(src) or {}
        domain = (d.get("domain") or "").lower()
        if not domain:
            meta = d.get("metadata") or {}
            if isinstance(meta, dict):
                domain = (meta.get("domain") or "").lower()
        if not domain and d.get("url"):
            domain = (urlparse(str(d["url"])).hostname or "").lower()
        if domain:
            domains.add(domain)
            if domain.startswith("www."):
                domains.add(domain[4:])

    missing = []
    for req in expected.required_source_domains:
        req_l = req.lower()
        if not any(req_l in d or d.endswith(req_l) for d in domains):
            missing.append(req)
    if missing:
        return GateResult(
            name=name,
            passed=False,
            severity="soft",
            detail=f"missing domains={missing} observed={sorted(domains)}",
        )
    return GateResult(name=name, passed=True, severity="soft", detail=f"domains={sorted(domains)}")


def eval_volume_floors(state: dict[str, Any], expected: ExpectedBehavior) -> list[GateResult]:
    results: list[GateResult] = []
    cost = state.get("cost_metrics") or {}
    evidence_metrics = state.get("evidence_metrics") or {}
    claim_metrics = state.get("claim_metrics") or {}

    checks = [
        ("min_sources", expected.min_sources, cost.get("canonical_sources") or len(state.get("normalized_sources") or [])),
        ("min_evidence", expected.min_evidence, evidence_metrics.get("validated_count") or cost.get("evidence_items")),
        (
            "min_accepted_claims",
            expected.min_accepted_claims,
            claim_metrics.get("unique_claims_persisted") or len(state.get("validated_claims") or []),
        ),
        (
            "min_verification_results",
            expected.min_verification_results,
            len(state.get("verification_results") or []),
        ),
    ]
    for name, floor, actual in checks:
        if floor is None:
            results.append(GateResult(name=name, passed=True, severity="soft", detail="no floor", available=False))
            continue
        if actual is None:
            results.append(GateResult(name=name, passed=False, severity="soft", detail="metric unavailable"))
            continue
        ok = int(actual) >= int(floor)
        results.append(
            GateResult(
                name=name,
                passed=ok,
                severity="soft",
                detail=f"actual={actual} floor={floor}",
            )
        )

    iterations = state.get("iteration_count")
    if expected.min_research_iterations is not None:
        ok = iterations is not None and int(iterations) >= expected.min_research_iterations
        results.append(
            GateResult(
                name="min_research_iterations",
                passed=bool(ok),
                severity="soft",
                detail=f"actual={iterations} min={expected.min_research_iterations}",
            )
        )
    if expected.max_research_iterations is not None:
        ok = iterations is not None and int(iterations) <= expected.max_research_iterations
        results.append(
            GateResult(
                name="max_research_iterations",
                passed=bool(ok),
                severity="soft",
                detail=f"actual={iterations} max={expected.max_research_iterations}",
            )
        )
    return results


def eval_unsupported_material_claims(state: dict[str, Any], expected: ExpectedBehavior) -> GateResult:
    """
    Proxy for unsupported material claims: material claims lacking provenance.

    Full prose unsupported-claim scanning is not available without NLP; we gate
    on structured provenance which is the enforceable contract.
    """
    name = "unsupported_material_claims"
    linked = _claim_ids_with_provenance(state)
    unsupported = 0
    for claim in _material_claims(state):
        cid = claim.get("id")
        if cid is None or int(cid) not in linked:
            unsupported += 1
    ok = unsupported <= expected.max_unsupported_material_claims
    return GateResult(
        name=name,
        passed=ok,
        severity="hard",
        detail=f"unsupported={unsupported} max={expected.max_unsupported_material_claims}",
    )


def eval_route(state: dict[str, Any], case: BenchmarkCase) -> GateResult:
    name = "route_expectation"
    expected_route = case.route_expectation or case.expected.route
    if expected_route is None:
        return GateResult(name=name, passed=True, severity="soft", detail="no expectation", available=False)

    qc = state.get("query_classification")
    route = None
    if isinstance(qc, dict):
        route = qc.get("route")
    elif qc is not None and hasattr(qc, "route"):
        route = qc.route
    if hasattr(route, "value"):
        route = route.value
    if route is None:
        return GateResult(name=name, passed=False, severity="soft", detail="route unavailable")
    ok = str(route) == expected_route.value
    return GateResult(
        name=name,
        passed=ok,
        severity="soft",
        detail=f"got={route} expected={expected_route.value}",
    )


def evaluate_state(case: BenchmarkCase, state: dict[str, Any]) -> list[GateResult]:
    expected = case.expected
    gates: list[GateResult] = [
        eval_evidence_integrity(state, expected),
        eval_evidence_provenance(state),
        eval_claim_provenance(state, expected),
        eval_unsupported_material_claims(state, expected),
        eval_required_relations(state, expected),
        eval_abstention(state, expected),
        eval_decision_status(state, expected),
        eval_recommendation(state, expected),
        eval_knowledge_buckets(state, expected),
        eval_source_domains(state, expected),
        eval_decision_brief_lineage(state, expected),
        eval_route(state, case),
    ]
    gates.extend(eval_volume_floors(state, expected))
    return gates
