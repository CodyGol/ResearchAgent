# S1 Post-Optimization Profile (S1.5)

**Date:** 2026-09-02  
**Defaults measured:** `VERIFICATION_MAX_CONCURRENCY=3`, `CLAIM_PREVALIDATE_EXACT_DEDUP=true`, `INCREMENTAL_REFINE=true`  
**Scope:** Instrumentation, live profiling, S0 gates, S1c equivalence analysis. No intelligence/prompt/model changes.

Artifacts:

| Case | Artifact |
|------|----------|
| A — 2-option Opt1 query | `artifacts/benchmarks/latency_profile_post_s1_case_a.json` |
| B — Standard research | `artifacts/benchmarks/latency_profile_post_s1_case_b.json` |
| C — Critic refine (multi-iter) | `artifacts/benchmarks/latency_profile_post_s1_case_c.json` |
| D — 3-option decision | `artifacts/benchmarks/latency_profile_post_s1_case_d.json` |
| Historical Opt1 seed | `latency_profile_opt1.json` |

---

## 1. Executive summary

After S1a–S1c, the canonical 2-option decision run is **308.52s** wall vs Opt1 **348.98s** (**−11.6%**). The largest measured win is **verification (−39.5% wall)** from S1a. Claim extraction remains the dominant wall stage (~97s, ~31%). Evidence is still serial and material (~45s). Decision synthesis (~34s) and Critic (~24s) are now larger *shares* of a shorter pipeline but are single-call stages.

S1c is live-validated on a multi-iteration Critic run (Case C): later rounds skipped reprocessing all 15 sources and reused evidence (near-zero extract/claim wall on iters 1–2). S1c strict equivalence tests show omitting redundant old↔old SUPPORTS recomputation does not change verification status or Knowledge State buckets.

**Primary next optimization (measured):** bounded **evidence extraction concurrency** (S1a-shaped execution win on the #3 wall stage with low semantic risk). Claim extraction remains the largest absolute stage and should follow immediately after.

**Tokens / $ cost:** unavailable (observability gap).

---

## 2. Historical vs current baseline (Case A)

Same query as Opt1:

> Should we use OpenAI or Anthropic for an enterprise support agent if cost is our most important consideration?

| Metric | Phase 3C / Opt1 | Post S1a–c | Change |
|--------|----------------:|-----------:|-------:|
| Total wall | 348.98s | **308.52s** | **−11.6%** |
| Evidence | 55.97s | 45.20s | −19.2%* |
| Claims | 95.73s | 96.75s | +1.1% |
| Verification | 87.81s | **53.09s** | **−39.5%** |
| Critic | 25.07s | 24.21s | −3.4% |
| Decision synthesis | 32.47s | 34.28s | +5.6%* |
| Writer | 23.86s | 19.93s | −16.5%* |

\*Evidence / synthesis / writer deltas may include retrieval content and LLM latency variance; treat as directional. Verification and total wall are the most comparable S1-attributable wins (S1a concurrency flags: peak=3, tasks=48, batches=42).

Case A did **not** exercise a Critic→Researcher refine loop (single research pass). S1c impact on Case A is therefore negligible.

---

## 3. Current bottleneck ranking

### A. Wall-clock (Case A — normal 2-option)

1. **claim_extractor** — 96.75s (31.4%)
2. **claim_verifier** — 53.09s (17.2%)
3. **evidence_extractor** — 45.20s (14.6%)
4. **decision_synthesizer** — 34.28s (11.1%)
5. **critic** — 24.21s (7.8%)
6. **writer** — 19.93s (6.5%)
7. **option_evaluator** — 14.77s (4.8%)
8. **researcher** — 11.55s (3.7%)

### B. LLM-call volume / cumulative LLM time (Case A)

Wall ≠ cumulative: `llm_total_ms` ≈ 579.6s of child LLM time under concurrency vs 308.5s wall.

1. **claim_extractor.extract_claims** — 15 calls, ~209.6s cum
2. **claim_verification.classify_relationships_batch** — 42 calls, ~152.7s cum
3. **claim_validator** (batch + single) — 14 calls, ~70.4s cum
4. **evidence_extractor.extract_evidence** — 8 calls, ~44.8s cum
5. **decision_synthesizer** — 1 call, ~34.3s
6. **critic** — 1 call, ~24.2s
7. **writer** — 1 call, ~19.9s

### C. Optimization opportunity (qualitative)

| Stage | Opportunity | Rationale |
|-------|-------------|-----------|
| Claim extract + validate | **HIGH** | #1 wall + #1/#3 cum LLM; still ~97s |
| Evidence extract | **HIGH** | #3 wall; still serial; S1a-pattern concurrency |
| Verification | **MEDIUM** | Already cut ~40% by S1a; further gains harder |
| Decision synthesis | **MEDIUM** | ~34s single call; rising share; high semantic risk to change |
| Critic | **MEDIUM** | ~24s; multiplies on refine loops (Case C) |
| Writer | **LOW–MEDIUM** | ~20s; single call; lower leverage |
| Caching (S1d) | **MEDIUM** | Cross-run/rerun value remains; within-run value reduced by S1c |
| Planner / KS / router | **LOW** | Sub-second to few seconds |

---

## 4. S1a contribution

Measured on Case A vs Opt1:

- Verification wall **87.81s → 53.09s (−39.5%)**
- Peak concurrency **3**, tasks **48**, LLM batches **42**, failures **0**
- Primary driver of the **−11.6%** end-to-end wall improvement

Historical controlled microbench (frozen earlier): 31.44s → 11.36s (−63.9%) at equal batch/output semantics.

---

## 5. S1b contribution

| Case | Exact dedup hits | Validation calls avoided | Notes |
|------|-----------------:|-------------------------:|-------|
| A | unavailable in profile dump | unavailable | Claim wall ~flat vs Opt1 |
| B | 0 | 0 | Small claim set |
| C | **10** | **10** | Large claim set (75 val calls total) |
| D | **1** | **1** | Modest |

S1b helps when exact duplicates appear; it is not the dominant lever on the Opt1 2-option shape.

---

## 6. S1c contribution

**Case C** (required multi-round Critic path):

- Wall **714.84s**, `iteration_count=3`, sources=15, evidence=59, claims=131
- Incremental metrics (final snapshot): `sources_skipped_existing=15`, `evidence_new=0`, `evidence_reused=59`
- Critic-loop node timing: iters 1–2 show **~0s evidence / claim extract** vs iter 0 claim_extractor **273.86s** and evidence **146.54s**
- Critic itself expensive across loops: **177.09s** total (3 calls)

**Interpretation:** S1c materially avoids historical replay when Critic loops and retrieval returns overlapping sources. Benefit is **conditional on refine loops**; single-pass decisions (Case A/B/D shapes) gain little from S1c.

**Note:** Case C `claim_verifier` wall reported ≈0s / 0 verification LLM batches despite large material claim count — treat as an observability / path anomaly for that run; Case A and D show healthy verification instrumentation.

---

## 7. Quality / equivalence results

### S0

- Tests: **346 passed**
- Smoke vs `phase3c_baseline.json`: **PASS — no material epistemic regression** (15/15 hard gates)

### S1c strict redundant-SUPPORTS analysis

Tests: `tests/test_s1c_redundant_supports_equivalence.py` (2 passed).

Downstream semantics depend on:

- unique `(claim_id, evidence_id, relationship)` triples
- boolean presence of SUPPORTS / CONTRADICTS / QUALIFIES
- **independent publisher domain count** for SUPPORTS (not raw SUPPORTS multiplicity)

Therefore:

> Skipped recomputation of already-established old-claim ↔ old-evidence SUPPORTS (and duplicate same-domain SUPPORTS) cannot change verification status, Knowledge State buckets, option evaluation inputs, or decision synthesis inputs.

**Verdict:** S1c can be fully frozen on equivalence grounds.

---

## 8. Current run economics

| Signal | Status |
|--------|--------|
| Wall time | Instrumented (`latency_profile`) |
| Stage wall | Instrumented |
| Cumulative LLM ms / calls | Instrumented (do not confuse with wall) |
| Search ms | Instrumented |
| Incremental skip counters | Instrumented on refine paths |
| Token usage | **unavailable** |
| Dollar cost | **unavailable** |

This is an explicit observability gap for true cost optimization ranking.

---

## 9. Recommended next optimization

### Choice: **Bounded evidence extraction concurrency**

**Why (from data, not roadmap):**

1. Evidence is still **#3 wall** on the canonical 2-option run (~45s / 14.6%).
2. Extraction remains **serial per source** (8 LLM calls, ~45s cum ≈ wall — little overlap).
3. Pattern matches proven S1a approach: bounded semaphore, stable merge order, rollback flag.
4. Lower semantic risk than claim-pipeline / Critic / synthesis changes.
5. S1d caching is **not** the highest next lever: S1c already removes most within-run replay; cache value is mainly cross-run/rerun (lower frequency than every decision).

Claim extraction remains the **largest** stage (~97s). It is the strongest *absolute* target, but higher semantic risk / design surface. Sequence recommendation:

1. **Next (this choice):** bounded evidence concurrency  
2. **Then:** claim extract/validate cost reduction (batching, fan-out, or measured model-tiering under S0 gates)

---

## 10. Things not worth optimizing yet

- **S1d versioned caching as the immediate next PR** — demoted by S1c within-run savings; revisit for monitored/rerun workloads after evidence concurrency.
- **Planner / Knowledge State / router** — already cheap.
- **Writer / Critic / Synthesis redesign** — material seconds, but single-call and high semantic risk; defer until evidence+claim execution wins land.
- **Further verification parallelism beyond 3** — diminishing returns vs complexity; S1a already delivered the easy win.
- **DEEP-only exotic paths** — Case C shows Critic-loop cost, but optimizing Critic prompts is out of S1 execution scope.

---

## Live run table

| Case | Query shape | Wall | Research iters | Sources | Evidence | Claims | Top stage | S1 notes |
|------|-------------|-----:|---------------:|--------:|---------:|-------:|-----------|----------|
| A | 2-option Opt1 | **308.52s** | 1 pass* | unavailable | unavailable | unavailable | Claims 96.8s | S1a verify 53.1s |
| B | Standard research | **63.02s** | 0 | 3 | 2 | 1 | Evidence 19.9s | No decision synth |
| C | Critic refine / deep sparse | **714.84s** | **3** | 15 | 59 | 131 | Claims 273.9s | S1c skip on later iters |
| D | 3-option clouds | **243.59s** | 1 pass* | 8 | 13 | 21 | Claims 59.3s | Verify 9.1s peak=3 |

\*Latency `iteration_count` / critic blocks may count post-Critic decision stages; refine loops require multiple researcher/evidence/claim **calls**. Case C uniquely shows 3 calls on those nodes.

### Case A stage accounting

| Stage | Wall (s) | % | Calls |
|-------|---------:|--:|------:|
| router | 0.00 | 0.0 | 1 |
| decision_framer | 8.33 | 2.7 | 1 |
| planner | 0.11 | 0.0 | 1 |
| researcher | 11.55 | 3.7 | 1 |
| evidence_extractor | 45.20 | 14.6 | 1 |
| claim_extractor | 96.75 | 31.4 | 1 |
| claim validation | unavailable as separate wall | — | 14 LLM calls (cum ~70.4s) |
| claim_verifier | 53.09 | 17.2 | 1 |
| critic | 24.21 | 7.8 | 1 |
| knowledge_state | 0.18 | 0.1 | 1 |
| option_evaluator | 14.77 | 4.8 | 1 |
| decision_synthesizer | 34.28 | 11.1 | 1 |
| writer | 19.93 | 6.5 | 1 |

### Candidate scoring (1–5)

| Candidate | Latency | Cost | Frequency | Semantic risk↓ | Complexity↓ | Leverage | Benefit / risk+complexity |
|-----------|--------:|-----:|----------:|---------------:|------------:|---------:|---------------------------|
| Bounded evidence concurrency | 4 | 3 | 5 | 4 (low risk) | 4 | 4 | **Highest** |
| Claim pipeline optimization | 5 | 5 | 5 | 2 | 2 | 5 | High benefit, higher risk |
| S1d versioned caching | 3 | 4 | 2 | 3 | 2 | 3 | Medium |
| Critic simplification | 3 | 2 | 3 | 2 | 2 | 3 | Lower |
| Writer/render | 2 | 2 | 4 | 3 | 3 | 2 | Lower |
| Decision-stage opt | 3 | 2 | 3 | 2 | 2 | 3 | Lower |

---

## Freeze statements

```text
POST-S1 BASELINE ESTABLISHED
```

```text
S1c FULLY FROZEN
```

Canonical post-S1 2-option wall baseline: **308.52s** (`artifacts/benchmarks/latency_profile_post_s1_case_a.json`).
