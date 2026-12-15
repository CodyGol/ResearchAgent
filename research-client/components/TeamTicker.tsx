"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { SeasonChart } from "@/components/AtsCharts";
import { ProductNav } from "@/components/ProductNav";
import {
  formatCents,
  formatSigned,
  formatSplit,
  formatTipDate,
  isTeamHistory,
  regimeLabel,
  type TeamHistory,
} from "@/lib/screener";

async function loadHistory(abbr: string): Promise<TeamHistory> {
  const response = await fetch(`/api/team/${encodeURIComponent(abbr)}/history`, { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isTeamHistory(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : "Team history request failed";
    throw new Error(message);
  }
  return body;
}

export function TeamTicker({ abbr, load = loadHistory }: { abbr: string; load?: (abbr: string) => Promise<TeamHistory> }) {
  const [history, setHistory] = useState<TeamHistory | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    load(abbr)
      .then((payload) => {
        if (cancelled) return;
        setHistory(payload);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Team history request failed");
      });
    return () => {
      cancelled = true;
    };
  }, [abbr, load]);

  const recent = [...(history?.games ?? [])].reverse().slice(0, 10);
  const tag = history ? regimeLabel(history.state_tag) : "";
  const tagColor = history?.state_tag === "SURGING" ? "text-[#10B981]" : history?.state_tag === "PAPER_TIGER" || history?.state_tag === "SLUMPING" ? "text-[#EF4444]" : "text-[#8C96A8]";

  return (
    <div className="min-h-screen overflow-x-hidden bg-[#0B0E11] text-[#EEF1F6]">
      <header className="border-b border-[#1F2630] px-3 py-3 sm:px-6">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
          <Link href="/" className="font-mono text-xs text-[#8C96A8]">
            ← Screener
          </Link>
          <ProductNav current="ats" />
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-3 py-4 sm:px-6">
        {error ? <p className="text-sm text-[#EF4444]">{error}</p> : null}
        {history ? (
          <>
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h1 className="font-mono text-2xl font-semibold tracking-tight">{history.team_abbr}</h1>
                <p className="text-sm text-[#B9C1CE]">{history.team_name}</p>
              </div>
              <div className="flex flex-wrap items-center gap-4 font-mono text-sm tabular-nums">
                <Stat label="Season ATS ROI" value={`${formatSigned(history.ats_roi_pct, 1)}%`} tone={history.ats_roi_pct} />
                <Stat label="Cumulative Units" value={formatSigned(history.cumulative_units, 2)} tone={history.cumulative_units} />
                <p className={`text-[11px] tracking-wide ${tagColor}`}>{tag}</p>
                <NextLine history={history} />
              </div>
            </div>
            <section className="mt-4 overflow-x-auto rounded border border-[#1F2630] bg-[#12161C] p-2" aria-label="Season ATS units">
              <SeasonChart games={history.games} />
            </section>
            <section className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5" aria-label="ATS splits">
              <Metric label="Season ATS" value={formatSplit(history.season_ats)} />
              <Metric label="L10" value={formatSplit(history.l10)} />
              <Metric label="Home/Away" value={`${formatSplit(history.home_ats)} / ${formatSplit(history.away_ats)}`} />
              <Metric label="Fav/Dog" value={`${formatSplit(history.fav_ats)} / ${formatSplit(history.dog_ats)}`} />
              <Metric label="Avg ATS Margin" value={formatSigned(history.avg_margin, 1)} />
            </section>
            <section className="mt-4 overflow-x-auto rounded border border-[#1F2630]" aria-label="Recent games">
              <table className="w-full min-w-[640px] border-collapse text-left text-xs">
                <thead className="bg-[#12161C] text-[10px] tracking-wide text-[#8C96A8]">
                  <tr>
                    {["Date", "Opponent", "Spread", "Final", "Result", "Units"].map((label) => (
                      <th key={label} className="px-2 py-2 font-medium">{label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {recent.map((game) => (
                    <tr key={`${game.date}-${game.opponent}`} className="border-t border-[#1F2630] bg-[#12161C] font-mono tabular-nums">
                      <td className="px-2 py-1.5">{formatTipDate(game.date)}</td>
                      <td className="px-2 py-1.5">{game.home === false ? "@" : ""}{game.opponent}</td>
                      <td className="px-2 py-1.5">{formatSigned(game.spread, 1)}</td>
                      <td className="px-2 py-1.5">{game.team_score === null || game.opp_score === null ? "—" : `${game.team_score}–${game.opp_score}`}</td>
                      <td className={`px-2 py-1.5 ${game.result === "COVERED" ? "text-[#10B981]" : game.result === "MISSED" ? "text-[#EF4444]" : "text-[#8C96A8]"}`}>{game.result}</td>
                      <td className="px-2 py-1.5">{formatSigned(game.cumulative, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </>
        ) : null}
      </main>
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone: number | null }) {
  const color = tone === null || tone === 0 ? "text-[#EEF1F6]" : tone > 0 ? "text-[#10B981]" : "text-[#EF4444]";
  return (
    <p>
      <span className="block text-[10px] tracking-wide text-[#8C96A8]">{label}</span>
      <span className={color}>{value}</span>
    </p>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <article className="rounded border border-[#1F2630] bg-[#12161C] px-2 py-2">
      <p className="text-[10px] tracking-wide text-[#8C96A8]">{label}</p>
      <p className="mt-1 font-mono text-sm tabular-nums">{value}</p>
    </article>
  );
}

function NextLine({ history }: { history: TeamHistory }) {
  const next = history.next_game;
  if (!next) return <p className="text-[11px] text-[#77818F]">No line tonight</p>;
  const cents = formatCents(next.kalshi);
  return (
    <p className="text-[11px] text-[#F59E0B]">
      {next.home === false ? "@" : "vs"} {next.opponent} {formatSigned(next.spread, 1)}
      {cents ? ` · ${cents}` : ""}
    </p>
  );
}
