"use client";

import { useState } from "react";

export interface RefreshSummary {
  ok: boolean;
  finals_added?: number;
  games_priced?: number;
  odds_credits_used?: number;
  credits_remaining?: number | null;
  last_refreshed_at?: string | null;
  warnings?: string[];
  errors?: string[];
}

async function postRefresh(): Promise<RefreshSummary> {
  const response = await fetch("/api/nba/refresh", { method: "POST" });
  const body: unknown = await response.json();
  if (!body || typeof body !== "object") throw new Error("Refresh did not return a summary.");
  return body as RefreshSummary;
}

/** Rendered by the slate only when the backend reports `refresh_enabled === true`. */
export function RefreshPanel({ refresh }: { refresh?: () => Promise<RefreshSummary> }) {
  const [phase, setPhase] = useState<"idle" | "confirm" | "running" | "done">("idle");
  const [summary, setSummary] = useState<RefreshSummary | null>(null);
  const [fault, setFault] = useState<string | null>(null);
  return (
    <div>
      <button
        type="button"
        className="rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm font-medium text-ink hover:border-ink-4 disabled:opacity-60"
        disabled={phase === "running"}
        onClick={() => {
          setFault(null);
          setPhase("confirm");
        }}
      >
        Refresh slate
      </button>
      {phase === "confirm" ? (
        <div className="mt-2 rounded-xl border border-amber-400/25 bg-amber-400/10 p-3 text-sm text-amber-100" data-testid="refresh-confirm">
          <p>Uses 1 Odds API credit</p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              className="rounded-full bg-accent px-3.5 py-1.5 text-sm font-medium text-canvas hover:brightness-110"
              onClick={() => {
                const run = refresh ?? postRefresh;
                setPhase("running");
                run()
                  .then((body) => {
                    setSummary(body);
                    setPhase("done");
                  })
                  .catch(() => {
                    setFault("Refresh failed before a summary was returned.");
                    setPhase("done");
                  });
              }}
            >
              Use 1 credit
            </button>
            <button type="button" className="rounded-full px-3 py-1 text-sm text-ink-2 hover:text-ink" onClick={() => setPhase("idle")}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {phase === "running" ? <p className="mt-2 text-sm">Refreshing slate…</p> : null}
      {summary ? (
        <p className="mt-2 text-sm tabular-nums" data-testid="refresh-summary">
          Refreshed {summary.last_refreshed_at ?? "—"}. Finals added {summary.finals_added ?? 0}. Games priced{" "}
          {summary.games_priced ?? 0}. Odds credits used {summary.odds_credits_used ?? 0}. Credits remaining{" "}
          {summary.credits_remaining ?? "—"}.
          {summary.errors?.length ? ` ${summary.errors.join(" ")}` : ""}
        </p>
      ) : null}
      {fault ? <p className="mt-2 text-sm">{fault}</p> : null}
    </div>
  );
}
