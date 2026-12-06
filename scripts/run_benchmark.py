#!/usr/bin/env python3
"""CLI for Phase 3C S0 benchmark freeze / comparison."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.compare import compare_reports, format_comparison
from benchmarks.harness import run_benchmark, seed_performance_from_opt1
from benchmarks.report import (
    format_summary_markdown,
    load_report_json,
    save_report_json,
    save_summary_markdown,
)
from benchmarks.schema import BenchmarkTier

DEFAULT_OUT = ROOT / "artifacts" / "benchmarks"
OPT1_SEED = ROOT / "latency_profile_opt1.json"
FROZEN_BASELINE = DEFAULT_OUT / "phase3c_baseline.json"


def _parse_tiers(name: str) -> set[BenchmarkTier]:
    name = name.lower().strip()
    mapping = {
        "smoke": {BenchmarkTier.SMOKE},
        "core": {BenchmarkTier.CORE},
        "full": {BenchmarkTier.FULL},
    }
    if name not in mapping:
        raise SystemExit(f"Unknown tier: {name} (use smoke|core|full)")
    return mapping[name]


async def run_and_write(args: argparse.Namespace) -> int:
    tiers = _parse_tiers(args.tier)
    notes = [
        "S0 benchmark: fixture cases are deterministic; live cases require --live.",
        "Token usage and dollar cost are unavailable in current cost_metrics.",
    ]
    if args.note:
        notes.append(args.note)
    if args.command == "freeze":
        notes.append("Artifact produced by `scripts/run_benchmark.py freeze`.")

    report = await run_benchmark(
        tiers=tiers,
        include_live=args.live,
        max_concurrency=args.concurrency,
        label=args.label,
        notes=notes,
    )
    if args.seed_opt1:
        report = seed_performance_from_opt1(report, Path(args.seed_opt1))

    out_json = Path(args.output)
    out_md = out_json.with_suffix(".md")
    save_report_json(report, out_json)
    save_summary_markdown(report, out_md)
    print(format_summary_markdown(report))
    print(f"\nWrote {out_json}")
    print(f"Wrote {out_md}")
    return 0 if report.verdict.startswith("PASS") else 1


def cmd_compare(args: argparse.Namespace) -> int:
    baseline = load_report_json(Path(args.baseline))
    current = load_report_json(Path(args.current))
    comparison = compare_reports(
        baseline,
        current,
        label=args.label or "CURRENT vs BASELINE",
    )
    text = format_comparison(comparison)
    print(text)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"\nWrote {out}")
    return 0 if str(comparison.get("verdict", "")).startswith("PASS") else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="ResearchAgent Phase 3C S0 benchmark")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_run_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--tier", choices=["smoke", "core", "full"], default="smoke")
        p.add_argument(
            "--live",
            action="store_true",
            help="Execute live pipeline cases (API keys; nondeterministic web)",
        )
        p.add_argument("--concurrency", type=int, default=2)
        p.add_argument(
            "--seed-opt1",
            default=str(OPT1_SEED),
            help="Attach Opt1 2-option latency seed; pass '' to disable",
        )
        p.add_argument("--note", default="")

    run_p = sub.add_parser("run", help="Run benchmark tier and write artifacts")
    add_run_flags(run_p)
    run_p.add_argument("--output", default=str(DEFAULT_OUT / "phase3c_latest.json"))
    run_p.add_argument("--label", default="Phase 3C Benchmark")
    run_p.set_defaults(handler="run")

    freeze_p = sub.add_parser(
        "freeze",
        help="Freeze S0 baseline (default: smoke fixtures + Opt1 performance seed)",
    )
    add_run_flags(freeze_p)
    freeze_p.add_argument("--output", default=str(FROZEN_BASELINE))
    freeze_p.add_argument("--label", default="Phase 3C Frozen Baseline (S0)")
    freeze_p.set_defaults(handler="run", note="Frozen S0 contract for S1a/S1b/S1c gates.")

    cmp_p = sub.add_parser("compare", help="Compare current report to frozen baseline")
    cmp_p.add_argument("--baseline", default=str(FROZEN_BASELINE))
    cmp_p.add_argument("--current", required=True)
    cmp_p.add_argument("--output", default="")
    cmp_p.add_argument("--label", default="")
    cmp_p.set_defaults(handler="compare")

    args = parser.parse_args()
    if getattr(args, "seed_opt1", None) == "":
        args.seed_opt1 = None

    if args.handler == "run":
        raise SystemExit(asyncio.run(run_and_write(args)))
    raise SystemExit(cmd_compare(args))


if __name__ == "__main__":
    main()
