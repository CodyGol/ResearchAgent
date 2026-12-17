"use client";

import { useEffect, useState } from "react";
import { ProductNav } from "@/components/ProductNav";
import {
  HISTORICAL_BACKTEST,
  formatAge,
  formatCents,
  formatDrawdown,
  formatLedgerDate,
  formatPercentPoints,
  formatRoi,
  isLedgerPayload,
  outcomeLabel,
  parseHealth,
  type HealthReport,
  type LedgerPayload,
} from "@/lib/ledger";

type Source = "live" | "historical";

async function loadHealth(): Promise<HealthReport> {
  const response = await fetch("/api/health/radar", { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  const report = parseHealth(body);
  if (!response.ok || !report || report.status === "stale") {
    throw new Error("health unavailable");
  }
  return report;
}

async function loadLedger(): Promise<LedgerPayload> {
  const response = await fetch("/api/ledger", { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isLedgerPayload(body)) {
    throw new Error("ledger unavailable");
  }
  return body;
}

export function RadarScreen({
  loadHealthReport = loadHealth,
  loadSettled = loadLedger,
  intervalMs = 30_000,
}: {
  loadHealthReport?: () => Promise<HealthReport>;
  loadSettled?: () => Promise<LedgerPayload>;
  intervalMs?: number;
}) {
  const [source, setSource] = useState<Source>("live");
  const [health, setHealth] = useState<HealthReport | null>(null);
  const [healthFailed, setHealthFailed] = useState(false);
  const [ledger, setLedger] = useState<LedgerPayload | null>(null);
  const [ledgerFailed, setLedgerFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const pull = () => {
      loadHealthReport()
        .then((report) => {
          if (cancelled) return;
          setHealth(report);
          setHealthFailed(false);
        })
        .catch(() => {
          if (cancelled) return;
          setHealthFailed(true);
        });
    };
    pull();
    const timer = window.setInterval(pull, intervalMs);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [intervalMs, loadHealthReport]);

  useEffect(() => {
    let cancelled = false;
    const pull = () => {
      loadSettled()
        .then((payload) => {
          if (cancelled) return;
          setLedger(payload);
          setLedgerFailed(false);
        })
        .catch(() => {
          if (cancelled) return;
          setLedgerFailed(true);
        });
    };
    pull();
    const timer = window.setInterval(pull, intervalMs);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [intervalMs, loadSettled]);

  const status = healthFailed || !health ? "ERROR" : health.status === "ok" ? "LIVE" : "IDLE";
  const summary = ledger?.summary;
  const receipts = ledger?.receipts ?? [];

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-200">
      <header className="border-b border-zinc-800" aria-label="Pipeline heartbeat">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <dl className="flex flex-wrap items-center gap-x-8 gap-y-2 text-xs tracking-wide">
            <div>
              <dt className="text-zinc-500">Status</dt>
              <dd className="mt-1 font-medium text-zinc-100">{status}</dd>
            </div>
            <div>
              <dt className="text-zinc-500">Last Tick</dt>
              <dd className="mt-1 tabular-nums text-zinc-100">
                {health ? formatAge(health.age_seconds, health.last_tick_at) : "—"}
              </dd>
            </div>
            <div>
              <dt className="text-zinc-500">Pipeline</dt>
              <dd className="mt-1 text-zinc-100">NBA Dead-Ball TIER_1</dd>
            </div>
          </dl>
          <ProductNav current="radar" />
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-6 py-10">
        <section aria-label="Scoreboard">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div role="group" aria-label="Ledger source" className="inline-flex border border-zinc-800">
              <button
                type="button"
                aria-pressed={source === "live"}
                onClick={() => setSource("live")}
                className={source === "live" ? tabOn : tabOff}
              >
                Live Production
              </button>
              <button
                type="button"
                aria-pressed={source === "historical"}
                onClick={() => setSource("historical")}
                className={source === "historical" ? tabOn : tabOff}
              >
                Historical Backtest
              </button>
            </div>
            {source === "historical" ? (
              <p className="text-xs text-zinc-500">
                Historical backtest · {HISTORICAL_BACKTEST.snapshots.toLocaleString("en-US")} snapshots / {HISTORICAL_BACKTEST.games} games
              </p>
            ) : null}
          </div>

          <div className="mt-6 grid gap-px border border-zinc-800 bg-zinc-800 sm:grid-cols-2 lg:grid-cols-4">
            {source === "live" ? (
              <>
                <Metric label="Settled Receipts" value={summary ? String(summary.settled_count) : "—"} />
                <Metric label="Fee-Adjusted ROI" value={summary ? formatRoi(summary.fee_adjusted_roi) : "—"} />
                <Metric label="Avg Entry vs. Close" value={summary ? formatCents(summary.avg_entry_vs_close) : "—"} />
                <Metric label="Max Drawdown" value={summary ? formatDrawdown(summary.max_drawdown) : "—"} />
              </>
            ) : (
              <>
                <Metric label="Settled Receipts" value={String(HISTORICAL_BACKTEST.games)} />
                <Metric
                  label="Fee-Adjusted ROI"
                  value={`Wave 1 ${formatPercentPoints(HISTORICAL_BACKTEST.wave1Roi)}`}
                  detail={`Wave 2 ${formatPercentPoints(HISTORICAL_BACKTEST.wave2Roi)}`}
                />
                <Metric label="Avg Entry vs. Close" value="—" />
                <Metric label="Max Drawdown" value="—" />
              </>
            )}
          </div>
          {ledgerFailed ? <p className="mt-3 text-xs text-zinc-500">Settled receipts are unavailable.</p> : null}
        </section>

        <section className="mt-12" aria-label="Immutable tape">
          {receipts.length === 0 ? (
            <p className="border border-zinc-800 px-4 py-10 text-center font-mono text-sm text-zinc-500">
              Awaiting first settled TIER_1 receipt
            </p>
          ) : (
            <div className="overflow-x-auto border border-zinc-800">
              <table className="w-full min-w-[720px] border-collapse font-mono text-sm tabular-nums">
                <caption className="sr-only">Settled TIER_1 receipts, newest first</caption>
                <thead>
                  <tr className="border-b border-zinc-800 text-left text-xs tracking-wide text-zinc-500">
                    <th scope="col" className="px-4 py-3 font-normal">Date</th>
                    <th scope="col" className="px-4 py-3 font-normal">Team</th>
                    <th scope="col" className="px-4 py-3 font-normal">Entry Ask</th>
                    <th scope="col" className="px-4 py-3 font-normal">Close Fair</th>
                    <th scope="col" className="px-4 py-3 font-normal">Max Bid After</th>
                    <th scope="col" className="px-4 py-3 font-normal">Outcome</th>
                    <th scope="col" className="px-4 py-3 font-normal">Net P&amp;L</th>
                  </tr>
                </thead>
                <tbody>
                  {receipts.map((receipt) => {
                    const outcome = outcomeLabel(receipt.outcome);
                    return (
                      <tr key={`${receipt.game_id}-${receipt.team}-${receipt.timestamp}`} className="border-b border-zinc-800 last:border-b-0">
                        <td className="px-4 py-3 text-zinc-300">{formatLedgerDate(receipt.timestamp)}</td>
                        <td className="px-4 py-3 text-zinc-100">{receipt.team}</td>
                        <td className="px-4 py-3">{formatCents(receipt.entry_ask, false)}</td>
                        <td className="px-4 py-3">{formatCents(receipt.close_ask, false)}</td>
                        <td className="px-4 py-3">{formatCents(receipt.max_bid_after, false)}</td>
                        <td className={`px-4 py-3 ${outcome === "WIN" ? "text-emerald-400/80" : outcome === "LOSS" ? "text-rose-400/80" : "text-zinc-400"}`}>
                          {outcome ?? "—"}
                        </td>
                        <td className={pnlClass(receipt.net_pnl)}>{formatCents(receipt.net_pnl)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <footer className="mt-12 border-t border-zinc-800 pt-6">
          <p className="max-w-3xl text-sm leading-6 text-zinc-500">
            Signals are generated automatically by an unattended deterministic pipeline. A dead-ball window, an orderbook
            liquidity check, and a fee-adjusted spread decide whether a receipt is recorded. This page publishes a receipt
            only after the game is settled. Nothing here is edited by hand.
          </p>
        </footer>
      </main>
    </div>
  );
}

function Metric({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <article className="bg-zinc-950 px-4 py-5">
      <h2 className="text-xs tracking-wide text-zinc-500">{label}</h2>
      <p className="mt-3 text-2xl tabular-nums text-zinc-100">{value}</p>
      {detail ? <p className="mt-1 text-sm tabular-nums text-zinc-400">{detail}</p> : null}
    </article>
  );
}

function pnlClass(value: number | null): string {
  const base = "px-4 py-3 tabular-nums";
  if (typeof value !== "number" || !Number.isFinite(value) || value === 0) return `${base} text-zinc-300`;
  return `${base} ${value > 0 ? "text-emerald-400/80" : "text-rose-400/80"}`;
}

const tabOn = "bg-zinc-100 px-4 py-2 text-xs text-zinc-950";
const tabOff = "bg-zinc-950 px-4 py-2 text-xs text-zinc-400";
