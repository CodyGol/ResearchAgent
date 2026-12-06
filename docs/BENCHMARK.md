# Phase 3C Benchmark (S0)

Frozen behavioral + performance contract for ResearchAgentv2 execution-simplification work.

**Goal:** answer *Did ResearchAgent become faster/cheaper without becoming epistemically worse?*

This harness does **not** change production intelligence. It extends measurement around the frozen Phase 3C system.

---

## Architecture

| Piece | Role |
|-------|------|
| `benchmarks/cases/phase3c_benchmark.json` | Typed case catalog (tiers + taxonomy A–J) |
| `benchmarks/schema.py` | Pydantic case/result/report models |
| `benchmarks/fixtures.py` | Deterministic AgentState fixtures (CI-safe) |
| `benchmarks/evaluators.py` | Hard invariants + soft behavioral agreement |
| `benchmarks/metrics.py` | Stage/volume metrics from `latency_profile` + `cost_metrics` |
| `benchmarks/harness.py` | Runner (fixture + optional live) |
| `benchmarks/compare.py` | BASELINE vs CURRENT + quality tolerances |
| `benchmarks/report.py` | JSON + Markdown artifacts |
| `scripts/run_benchmark.py` | CLI |
| `artifacts/benchmarks/phase3c_baseline.json` | Frozen S0 baseline |

Legacy `run_eval.py` + `tests/golden_dataset.json` remain for soft LLM-as-Judge prose checks. They are **not** the S0 gate.

---

## Tiers

| Tier | Intent | Live web? |
|------|--------|-----------|
| **smoke** | CI-safe epistemic invariants + negative controls | Optional (`--live`) |
| **core** | smoke + representative live/decision cases for optimization PRs | Yes with `--live` |
| **full** | core + slower DEEP / multi-option / loop cases | Yes with `--live` |

`core` automatically includes `smoke`. `full` includes `smoke` + `core`.

---

## Hard vs soft

### Hard failures (blocking)

- Evidence integrity (verbatim/normalized match vs source)
- Evidence provenance (source_id resolves)
- Claim provenance (material claims linked to evidence)
- Unsupported material claims (proxy: material claims without relations)
- Required verification relation types missing
- Abstention violated (`recommend` where `must_abstain`)
- Decision Brief lineage broken / empty citations

### Soft agreement (toleranced in compare)

- Decision status / recommendation / knowledge-bucket agreement
- Source-domain preferences
- Volume floors (min sources/evidence/claims)

### Non-gating

- Writer prose, sentence order, cosmetic formatting

### Unavailable metrics (explicitly not invented)

- Token usage
- Dollar cost

These are reported as `unavailable` until production instrumentation exists.

---

## Quality gates for S1+

> **No optimization can be declared successful based only on latency.**

Compare tolerances (`benchmarks/compare.py`):

| Metric | Tolerance |
|--------|-----------|
| Evidence integrity pass rate | 0 (any regression fails) |
| Decision Brief lineage pass rate | 0 |
| Required relations pass rate | 0 |
| Unsupported material claim count | 0 increase |
| Abstention hard fails | 0 increase |
| Decision-status agreement | ≤ 5 pp drop (live flakiness) |
| Recommendation agreement | ≤ 10 pp drop |
| Knowledge-state agreement | ≤ 10 pp drop |

Performance deltas are informational only.

---

## Commands

```bash
# Smoke (deterministic fixtures; CI-safe)
uv run python scripts/run_benchmark.py run --tier smoke

# Freeze S0 baseline artifact (smoke + Opt1 2-option latency seed)
uv run python scripts/run_benchmark.py freeze

# Core / full with live retrieval (API keys required; nondeterministic web)
uv run python scripts/run_benchmark.py run --tier core --live \
  --output artifacts/benchmarks/phase3c_core_live.json

uv run python scripts/run_benchmark.py run --tier full --live \
  --output artifacts/benchmarks/phase3c_full_live.json

# Compare a new run to the frozen baseline
uv run python scripts/run_benchmark.py compare \
  --baseline artifacts/benchmarks/phase3c_baseline.json \
  --current artifacts/benchmarks/phase3c_latest.json

# Unit tests for the harness
uv run pytest tests/test_benchmark_s0.py -v
```

---

## CI policy

| Surface | What runs |
|---------|-----------|
| GitHub CI (today) | Existing unit/logic tests; **not** live full research |
| Recommended addition | `uv run pytest tests/test_benchmark_s0.py` (fixture smoke) |
| Manual / pre-merge for S1 PRs | `freeze` or `run --tier smoke` always; `run --tier core --live` when measuring Opt changes |

Do **not** put expensive live `core`/`full` into every push (cost, latency, Tavily nondeterminism).

---

## Performance seed

`latency_profile_opt1.json` is attached on freeze as the canonical **2-option decision** wall/stage baseline (~349s wall, claim extract ~96s, verify ~88s). Live core freeze can later replace/augment this seed without changing fixture epistemic gates.

---

## Relation to S1

| Stage | Primary cases / metrics |
|-------|-------------------------|
| S1a verification concurrency | `cross_source_verification/*`, verification stage latency |
| S1b early exact dedup | `duplicate_claims/*`, raw vs accepted claims, `llm_validation_calls` |
| S1c incremental Critic loop | `critic_loop/*`, `research_iterations`, `INCREMENTAL_REFINE`, per-iteration stage ms |

Rollback flags: `VERIFICATION_MAX_CONCURRENCY=1`, `CLAIM_PREVALIDATE_EXACT_DEDUP=false`, `INCREMENTAL_REFINE=false`.

Post-S1 rebaseline (S1.5): see [`docs/S1_POST_OPTIMIZATION_PROFILE.md`](S1_POST_OPTIMIZATION_PROFILE.md). Canonical live 2-option wall after S1a–c: **308.52s** (`artifacts/benchmarks/latency_profile_post_s1_case_a.json`).

S1e (`EVIDENCE_MAX_CONCURRENCY`, default 3; `1` = serial rollback): controlled live evidence wall **14.81s → 4.63s (−68.8%)**; Case A evidence **45.2s → 14.35s**.
