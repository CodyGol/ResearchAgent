"""Tests for latency profiling instrumentation."""

import asyncio
import time

import pytest

from services.latency_profile import (
    LatencyProfile,
    bind_profile_from_state,
    build_latency_report,
    record_llm_if_active,
    record_search_if_active,
    search_timing_context,
    wrap_node,
)
from utils.observability import trace_llm_call


@pytest.mark.asyncio
async def test_wrap_node_records_timing():
    calls = {"count": 0}

    async def dummy_node(state):
        calls["count"] += 1
        await asyncio.sleep(0.01)
        return {**state, "done": True}

    wrapped = wrap_node(dummy_node, "test_node")
    state = {"iteration_count": 0, "latency_profile": {}}
    result = await wrapped(state)

    profile = result["latency_profile"]
    assert profile["node_ms"]["test_node"] >= 5
    assert profile["node_calls"]["test_node"] == 1
    assert calls["count"] == 1


def test_trace_llm_call_records_duration():
    state = {"latency_profile": {}}
    bind_profile_from_state(state)
    with trace_llm_call("planner", "generate_plan") as span:
        span.set_input({"q": "test"})
        time.sleep(0.01)
        span.set_output({"ok": True})

    from services.latency_profile import get_active_profile, sync_profile_to_state

    profile_obj = get_active_profile()
    assert profile_obj is not None
    sync_profile_to_state(state, profile_obj)
    profile = state["latency_profile"]
    assert profile["llm_calls"].get("planner.generate_plan", 0) == 1
    assert profile["llm_ms"]["planner.generate_plan"] >= 5


def test_search_timing_context_categories():
    state = {"latency_profile": {}}
    bind_profile_from_state(state)
    with search_timing_context("coverage_primary"):
        record_search_if_active(120.0, results=5)
    with search_timing_context("authoritative_retry"):
        record_search_if_active(80.0, results=3)

    from services.latency_profile import get_active_profile, sync_profile_to_state

    profile_obj = get_active_profile()
    assert profile_obj is not None
    sync_profile_to_state(state, profile_obj)
    profile = state["latency_profile"]
    assert profile["search_calls"]["coverage_primary"] == 1
    assert profile["search_calls"]["authoritative_retry"] == 1
    assert profile["search_results"]["coverage_primary"] == 5


def test_build_latency_report_ranked_stages():
    profile = LatencyProfile(
        node_ms={"researcher": 400.0, "claim_verifier": 250.0, "router": 1.0},
        node_calls={"researcher": 1, "claim_verifier": 1, "router": 1},
    )
    profile.run_started_at = time.perf_counter() - 1.0
    state = {
        "user_query": "test",
        "latency_profile": profile.to_dict(),
        "iteration_count": 0,
        "cost_metrics": {},
    }
    report = build_latency_report(state)
    assert report["stage_table"][0]["stage"] == "researcher"
    assert report["stage_table"][0]["time_ms"] == 400.0


def test_record_llm_without_active_profile_is_noop():
    record_llm_if_active("writer", "synthesize", 50.0)
