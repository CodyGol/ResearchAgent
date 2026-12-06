# S1f — Claim Pipeline Decomposition Profile

**Date:** 2026-09-02  
**Scope:** Measurement and architectural analysis only. No claim-pipeline optimization implemented.  
**Frozen inputs:** S0, S1a, S1b, S1c, S1e unchanged.  
**Defaults measured:** `CLAIM_PROCESSING_MAX_CONCURRENCY=3`, S1b/S1c/S1e on.

**Artifacts**

| Artifact | Path |
|----------|------|
| Case A | `artifacts/benchmarks/latency_profile_s1f_case_a.json` |
| Case B | `artifacts/benchmarks/latency_profile_s1f_case_b.json` |
| Case C | `artifacts/benchmarks/latency_profile_s1f_case_c.json` |
| Case D | `artifacts/benchmarks/latency_profile_s1f_case_d.json` |
| Concurrency sweep | `artifacts/benchmarks/s1f_claim_concurrency_sensitivity.json` |
| Profiler | `scripts/profile_claim_pipeline.py`, `scripts/profile_claim_concurrency.py` |

**Quality gates:** `356` tests passed; S0 smoke **PASS** (15/15 hard gates).

---

## 1. Executive summary

Claim processing is expensive because each evidence unit still triggers a **serial pair of LLM phases** under a tight concurrency cap: **1 extract call per evidence**, then **LLM validation of leaders**, with peak concurrency stuck at **3**.

On Case A (2-option), claim wall was **78.5s** (~36% of run): **extract 54.7s (70%)**, **validate 18.6s (24%)**, serial accept/persist **4.9s (6%)**. Extraction dominates wall and cumulative LLM time (~149s cum across 15 tasks). Validation is smaller on the wall but **semantically essential**: ~50–57% of leaders fail as unsupported/over-specific relative to evidence.

Candidate waste is mostly **upstream of accept** (Case A: 101 raw → 58 post-filter → 56 leaders → 24 accepted). Once accepted, decision runs **use most claims** (Case A 20/24 referenced; Case D 28/28). Exact dedup (S1b) catches little on these runs; near-paraphrase clusters still burn validation.

Controlled equal-work concurrency: **c=1 → 67.5s, c=3 → 25.1s (−63%), c=5 → 16.9s (−33% vs c=3)** with identical accepts/failures. **c=3 is artificially limiting throughput**, not near saturation.

**Single next change (do not implement yet):** raise bounded claim concurrency default **3 → 5**.

---

## 2. Current architecture

```text
Evidence[]  (validated; S1c may subset to new evidence only)
   │
   ├── Phase 1 — bounded concurrent (max=3)
   │      evidence i
   │         ↓
   │      extract LLM  (1 call / evidence)
   │         ↓
   │      raw candidates
   │         ↓
   │      deterministic filters
   │         (non-direct, support_basis, modality, relevance gate)
   │         ↓
   │      pending candidates
   │
   ▼
candidate pool (evidence-index order)
   │
   ▼
Phase 2 — exact leader/follower plan (S1b; seeded keys on refine)
   │
   ▼
Phase 3 — bounded concurrent LLM validation (leaders only; batch when >1)
   │
   ▼
Phase 4 — serial accept / Deduplicator / provenance / persist
   │      followers skip LLM if leader accepted (S1b)
   │      else fallback single validate (serial)
   ▼
Claims + ClaimEvidenceRelation(SUPPORTS)
```

**Instrumentation added (behavior-neutral):** phase walls (`claim_extract_wall_ms`, `claim_validation_wall_ms`, `claim_serial_accept_ms`), peak concurrency per phase, leader/follower counts, per-evidence task profiles, `claim_validation_rejected`, config knob `CLAIM_PROCESSING_MAX_CONCURRENCY` (default still 3).

---

## 3. Stage decomposition

### Case A (representative 2-option)

| Component | Calls/tasks | Wall | Cumulative task LLM | Share of claim wall |
|-----------|------------:|-----:|--------------------:|--------------------:|
| Claim extraction | 15 | 54.67s | 149.4s | **69.7%** |
| Deterministic filtering | (in extract phase) | ≪1s | — | ~0% |
| Exact dedup planning | 56 leaders / 2 followers | ≪1s | — | ~0% |
| LLM validation | 14 calls (9 batch + 5 single) | 18.64s | 48.9s task / ~53.7s traced | **23.7%** |
| Serial accept/merge/persist | — | 4.89s | — | **6.2%** |
| **Claim stage total** | | **78.49s** | | **100%** |

**Bottleneck:** extraction, not validation.

### Case D (3-option)

| Component | Wall | Share |
|-----------|-----:|------:|
| Extract | 37.04s | 52.8% |
| Validate | 22.80s | 32.5% |
| Serial | 9.85s | 14.0% |
| **Claim stage** | **70.21s** | |

Serial is inflated when leader validation fails and followers fall back to **serial** single-claim LLM validation inside Phase 4.

---

## 4. Call volume

| Case | Evidence in | Extract LLM | Raw | After filter | Leaders | Followers | Val LLM | Accepted unique |
|------|------------:|------------:|----:|-------------:|--------:|----------:|--------:|----------------:|
| A | 15 | 15 | 101 | 58 | 56 | 2 | 14 | 24 |
| B | 2 | 2 | 7 | 1 | 1 | 0 | 1 | 1 |
| C (cum; mostly iter 0) | 49 | 49 | 256 | 225 | 205 | 20 | 63 | 118 |
| D | 15 | 15 | 64 | 61 | 57 | 4 | 19 | 28 |

Pattern: **1 evidence → 1 extract call** always. Validation calls ≈ evidence tasks with leaders (batched when multiple leaders share evidence).

---

## 5. Concurrency utilization

### Live cases (default c=3)

| Case | Extract tasks | Extract peak | Validate peak | Approx extract waves |
|------|--------------:|-------------:|--------------:|---------------------:|
| A | 15 | **3** | **3** | ~5 |
| C | 49 | **3** | **3** | ~17 |
| D | 15 | **3** | **3** | ~5 |

Case A cumulative extract 149s / wall 55s ≈ **2.7×** parallelism — bound is saturated.

### Task latency distribution

| Case | Extract P50 / P90 / max | Validate P50 / P90 / max |
|------|-------------------------|--------------------------|
| A | 7.7s / 20.4s / **30.6s** | 3.4s / 6.9s / 8.4s |
| C | 6.9s / 11.2s / 17.0s | 4.1s / 5.8s / 7.6s |
| D | 6.8s / 8.8s / 9.2s | 3.8s / 5.1s / 5.6s |

Case A has **stragglers** (max ≫ P50). Wall is a mix of many medium tasks **and** a few slow extracts — not one single straggler alone.

### Controlled sensitivity (n=9 evidence, live, equal work)

| Metric | c=1 | c=3 | c=5 |
|--------|----:|----:|----:|
| Claim wall | 67.48s | 25.13s | **16.86s** |
| Extract wall | 38.29s | 13.97s | 10.33s |
| Validate wall | 29.17s | 11.16s | 6.52s |
| Calls (extract/val) | 9/9 | 9/9 | 9/9 |
| Peak conc | 1/1 | 3/3 | 5/5 |
| Failures | 7 | 7 | 7 |
| Accepted | 11 | 11 | 11 |

**Verdict:** max=3 **is limiting throughput**. c=5 delivered **−33%** claim wall vs c=3 with unchanged accepts/failures on this microbench. No rate-limit failures observed at c=5 for n=9.

Diminishing returns remain (c=1→3 is larger than c=3→5), but headroom is real for 15–49 evidence workloads.

---

## 6. Candidate quality

### Acceptance funnel (Case A)

```text
101 raw → 58 after filter (−43 det/relevance)
       → 56 leaders (2 exact followers)
       → 24 accepted after LLM validation
```

- Deterministic/relevance rejects: 43  
- LLM validation rejects: 32 leaders (~57% of leaders)  
- Extract→accept yield: **24/101 ≈ 24%**

### Case D validation outcomes

- Leaders 57; LLM validation rejected **29** (~51%); accepted unique **28**  
- Rejection categories (from reasons): **not supported by evidence / over-specific** dominant; some `Missing from batch validation response`; rare deterministic modality strengthen; few relevance rejects  

**If validation disappeared tomorrow:** large numbers of over-specific / unsupported extract candidates (e.g. “AWS Cost Explorer forecasts can be used to set alarms…” when evidence only says “a forecast”) would enter the accepted set, pollute verification/KS/decision citations, and weaken epistemic guarantees. Validation is **high-value safety**, not a no-op second pass.

**Pass-unchanged rate is not >95%.** Two-pass architecture is paying for real filtering — do **not** drop validation based on this data.

---

## 7. Duplicate pressure

| Kind | Observation |
|------|-------------|
| Exact (S1b) | Low on A/D (2–4 followers). Case C: 20 followers / 5 prevalidate hits. |
| Near paraphrase | Visible in Case D reject texts: many AWS Cost Explorer forecast variants that are not exact-normalized equals — each still paid extract+validate. |
| Distinct | Majority of accepted claims on decision runs appear distinct propositions. |

Semantic/near-dedup would reduce **validation** spend on paraphrase clusters but adds semantic risk. Not the safest next lever while c=3 is saturated.

---

## 8. Critic-refine claim behavior (Case C)

| Iteration | Claim wall | Why |
|----------:|-----------:|-----|
| 0 | **229.62s** | Full claim pass on **49** evidence units (extract+validate at c=3) |
| 1 | **0.00s** | S1c: no new evidence → claim LLM skipped |
| 2 | **0.00s** | Same |

**Why historical ~273.9s cumulative:** pre-S1c refine rounds **replayed** claim extraction over the growing evidence set. S1c removed that replay; remaining cost is the **initial large evidence inventory** (49 extracts). Cumulative extract+validate walls in cost_metrics: ~128s + ~70s + ~30s serial ≈ claim node 230s.

---

## 9. Optimization candidates (scored 1–5)

Risk 5 = high semantic risk. Leverage = overall expected value given measurements.

| ID | Candidate | Latency | Cost | Semantic risk | Effort | Leverage |
|----|-----------|--------:|-----:|--------------:|-------:|---------:|
| A | Increase claim concurrency (3→5) | 4 | 1 | **1** | 1 | **5** |
| B | Batch multi-evidence extract | 4 | 4 | 4 | 4 | 3 |
| C | Skip/conditional validation | 3 | 3 | **5** | 3 | 2 |
| D | Improve extraction precision | 5 | 5 | 3 | 4 | 4 |
| E | Combine extract+validate pass | 4 | 4 | **5** | 4 | 2 |
| F | Semantic/near-duplicate dedup | 3 | 3 | 4 | 4 | 2 |
| G | Model tiering | 3 | 4 | 4 | 3 | 2 |
| H | Caching | 2 | 2 | 2 | 3 | 2 |

---

## 10. Recommended next change

**ONE recommendation:** raise default `CLAIM_PROCESSING_MAX_CONCURRENCY` from **3 to 5** (keep env override; document rate-limit rollback to 3).

**Why this one**

1. Measured Tier-1 win: same calls, same accepts, **−33%** claim wall c=3→c=5 on equal-work live microbench; **−63%** vs serial.  
2. Production cases already saturate peak=3 with 15–49 tasks — scheduling headroom exists.  
3. Lower risk than batching, prompt changes, or validation skip while extraction still dominates wall.  
4. Complements (does not replace) a later Tier-3 push on extraction precision, which is the largest *structural* waste (low raw→accept yield).

**Explicitly not next:** dropping validation (safety-critical on measured rejects); semantic dedup; extract batching (provenance/context risk); claim relevance pruning (decision runs already use most accepted claims).

---

## Critical answers

### If claim validation disappeared tomorrow, what would break?

Unsupported/over-specific extract candidates would be accepted. Case D alone rejected ~half of leaders for missing support in the evidence passage. Downstream verification, Knowledge State, OptionEvaluation, and Writer would inherit false “supported” atomic claims.

### Is ResearchAgent extracting more claims than downstream reasoning needs?

**Pre-accept: yes.** Large raw/leader populations are discarded by filters+validation.  
**Post-accept: mostly no on decision runs.** Case A: 20/24 accepted referenced by OE/synthesis; Case D: 28/28. Materiality ≈ 100% of accepted. Biggest opportunity long-term is **fewer low-quality candidates**, not pruning accepted decision-relevant claims.

### Decision relevance

| Case | Accepted | Decision-referenced | Fraction |
|------|---------:|--------------------:|---------:|
| A | 24 | 20 | 0.83 |
| D | 28 | 28 | 1.00 |

No strong signal for immediate decision-aware claim budgets on these runs.

### Model latency vs call count

Both matter. Extract is **call-count bound** (1:1 with evidence) **and** latency-bound (P50 ~7s). Concurrency attacks latency overlap; precision/batching attack call count. Data says **do concurrency first**.

### Extraction + validation redundancy

Validation is **not** redundant: ~50%+ leader reject rate for unsupported claims. Extraction quality problems are real; validation is catching them. Do not merge passes without new evidence that a single constrained pass preserves reject semantics.

### Batching extraction (analysis only)

| Dimension | Score (qualitative) |
|-----------|---------------------|
| Expected latency win | High (fewer round-trips) |
| Cost win | Medium–high (less request overhead; risk of larger prompts) |
| Semantic risk | High (provenance mix-ups, attribution errors) |
| Implementation complexity | High |

Defer until after concurrency lift.

---

## Case table (deliverable)

| Case | Claim wall | Extract wall | Validate wall | Evidence inputs | Raw candidates | Validation calls | Accepted |
|------|----------:|-------------:|--------------:|----------------:|---------------:|-----------------:|---------:|
| A | 78.49s | 54.67s | 18.64s | 15 | 101 | 14 | 24 |
| B | 8.32s | 5.75s | 2.05s | 2 | 7 | 1 | 1 |
| C | 229.62s (iter0; later 0) | 128.49s cum | 70.09s cum | 49 | 256 | 63 | 118 |
| D | 70.21s | 37.04s | 22.80s | 15 | 64 | 19 | 28 |

---

## Ranking (next work)

1. **A — raise claim concurrency to 5** ← next  
2. D — improve extraction precision (Tier 3; largest structural waste)  
3. B — batch evidence extract (Tier 2/3 hybrid; higher risk)  
4. F — near-duplicate dedup (after exact S1b)  
5. C/E/G/H — only with stronger evidence

---

```text
CLAIM PIPELINE PROFILE COMPLETE
NEXT OPTIMIZATION: Raise CLAIM_PROCESSING_MAX_CONCURRENCY default from 3 to 5 (same semantics; measured −33% claim wall vs c=3 on equal-work live microbench)
```
