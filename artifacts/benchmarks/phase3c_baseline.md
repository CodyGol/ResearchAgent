# ResearchAgent Phase 3C Frozen Baseline (S0)

- Timestamp (UTC): 2026-09-02T19:01:52.979396+00:00
- Git commit: 5ccc6fd
- Model: claude-sonnet-4-5-20250929
- Tiers: smoke
- Cases: 16
- Hard gates: 15/15
- Verdict: PASS — all hard epistemic gates passed

## Coverage

- contradictory_evidence: 1
- critic_loop: 1
- cross_source_verification: 2
- date_sensitive: 1
- duplicate_claims: 1
- fast_simple: 3
- insufficient_abstention: 2
- multi_option_decision: 1
- standard_research: 3
- two_option_decision: 1

## Quality (derived only)

- Evidence integrity:          100.0%
- Decision Brief lineage:      100.0%
- Required relations:          100.0%
- Decision-status agreement:   100.0%
- Recommendation agreement:    100.0%
- Knowledge-state agreement:   100.0%
- Unsupported material claims: 0
- Abstention hard fails:       0

## Performance

- Cases with wall time:        15
- P50 wall:                    90.00s
- P95 wall:                    180.00s
- Mean wall:                   112.93s
- 2-option mean wall:          180.00s
- 2-option Opt1 seed wall:     348.98s
- Opt1 seed claim extract:     95.73s
- Opt1 seed verification:      87.81s
- Mean claim extraction:       48.18s
- Mean verification:           39.09s
- Average cost/run:            unavailable (not instrumented in cost_metrics)
- Token usage:                 unavailable (not instrumented in cost_metrics)

## Notes

- S0 benchmark: fixture cases are deterministic; live cases require --live.
- Token usage and dollar cost are unavailable in current cost_metrics.
- Frozen S0 contract for S1a/S1b/S1c gates.
- Artifact produced by `scripts/run_benchmark.py freeze`.
- Seeded 2-option performance from latency_profile_opt1.json: 348.98s wall
