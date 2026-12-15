"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { SeasonChart } from "@/components/AtsCharts";
import { ProductNav } from "@/components/ProductNav";
import {
  formatAtsLine,
  formatCents,
  formatSigned,
  formatSplit,
  formatTipDate,
  isTeamHistory,
  regimeLabel,
  withCumulative,
  type AtsGame,
  type League,
  type LocationFilter,
  type TeamHistory,
} from "@/lib/screener";

const LOCATIONS: LocationFilter[] = ["ALL", "HOME", "AWAY"];

async function loadHistory(abbr: string, league: League): Promise<TeamHistory> {
  const response = await fetch(`/api/team/${encodeURIComponent(abbr)}/history?league=${league}`, { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isTeamHistory(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : "Team history request failed";
    throw new Error(message);
  }
  return body;
}

export function TeamTicker({
  abbr,
  league = "nba",
  load = loadHistory,
}: {
  abbr: string;
  league?: League;
  load?: (abbr: string, league: League) => Promise<TeamHistory>;
}) {
  const [history, setHistory] = useState<TeamHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [split, setSplit] = useState<LocationFilter>("ALL");

  useEffect(() => {
    let cancelled = false;
    load(abbr, league)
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
  }, [abbr, league, load]);

  const games = useMemo(() => {
    const season = history?.games ?? [];
    const chosen = split === "ALL" ? season : season.filter((game) => game.location === split);
    return withCumulative(chosen);
  }, [history, split]);
  const tag = history ? regimeLabel(history.state_tag) : "";
  const tagColor = history?.state_tag === "SURGING" ? "text-[#10B981]" : history?.state_tag === "PAPER_TIGER" || history?.state_tag === "SLUMPING" ? "text-[#EF4444]" : "text-[#8C96A8]";

  return (
    <div className="min-h-screen overflow-x-hidden bg-[#0B0E11] text-[#EEF1F6]">
      <header className="border-b border-[#1F2630] px-3 py-3 sm:px-6">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
          <Link href={league === "nfl" ? "/?league=nfl" : "/"} className="font-mono text-xs text-[#8C96A8]">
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
                <Stat label={split === "HOME" ? "Home ATS ROI" : split === "AWAY" ? "Away ATS ROI" : "Season ATS ROI"} value={`${formatSigned(splitRoi(history, split), 1)}%`} tone={splitRoi(history, split)} />
                <Stat label="Cumulative Units" value={formatSigned(splitUnits(history, split), 2)} tone={splitUnits(history, split)} />
                <p className={`text-[11px] tracking-wide ${tagColor}`}>{tag}</p>
                <NextLine history={history} />
              </div>
            </div>
            <div className="mt-4 flex gap-1" role="group" aria-label="Location">
              {LOCATIONS.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-pressed={split === item}
                  onClick={() => setSplit(item)}
                  className={`rounded-full border px-2.5 py-1 font-mono text-[10px] tracking-wide ${split === item ? "border-[#10B981] bg-[#10B981] text-[#0B0E11]" : "border-[#1F2630] bg-[#12161C] text-[#B9C1CE]"}`}
                >
                  {item}
                </button>
              ))}
            </div>
            <section className="mt-3 overflow-x-auto rounded border border-[#1F2630] bg-[#12161C] p-2" aria-label="Season ATS units">
              <SeasonChart games={games} />
            </section>
            <section className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5" aria-label="ATS splits">
              <Metric label="Season ATS" value={formatSplit(history.season_ats)} />
              <Metric label="L10" value={formatSplit(history.l10)} />
              <Metric label="Home ATS" value={formatAtsLine(history.home_ats)} tone={history.home_ats.roi_pct} />
              <Metric label="Away ATS" value={formatAtsLine(history.away_ats)} tone={history.away_ats.roi_pct} />
              <Metric label="Avg ATS Margin" value={formatSigned(history.avg_margin, 1)} />
            </section>
            <section className="mt-4 overflow-x-auto rounded border border-[#1F2630]" aria-label="Season games">
              <table className="w-full min-w-[640px] border-collapse text-left text-xs">
                <thead className="bg-[#12161C] text-[10px] tracking-wide text-[#8C96A8]">
                  <tr>
                    {["Date", "Opponent", "Spread", "Final", "Result", "Units"].map((label) => (
                      <th key={label} className="px-2 py-2 font-medium">{label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[...games].reverse().map((game) => (
                    <tr key={`${game.date}-${game.opponent}-${game.location}`} className="border-t border-[#1F2630] bg-[#12161C] font-mono tabular-nums">
                      <td className="px-2 py-1.5">{formatTipDate(game.date)}</td>
                      <td className="px-2 py-1.5"><Opponent game={game} /></td>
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

function Metric({ label, value, tone }: { label: string; value: string; tone?: number | null }) {
  const color = tone === undefined || tone === null || tone === 0 ? "text-[#EEF1F6]" : tone > 0 ? "text-[#10B981]" : "text-[#EF4444]";
  return (
    <article className="rounded border border-[#1F2630] bg-[#12161C] px-2 py-2">
      <p className="text-[10px] tracking-wide text-[#8C96A8]">{label}</p>
      <p className={`mt-1 font-mono text-sm tabular-nums ${color}`}>{value}</p>
    </article>
  );
}

function Opponent({ game }: { game: AtsGame }) {
  const prefix = game.location === "AWAY" ? "@" : "vs";
  return (
    <span className="inline-flex items-center gap-1.5">
      <span>
        {prefix} {game.opponent}
      </span>
      <span className="rounded border border-[#1F2630] px-1 py-px text-[9px] tracking-wide text-[#8C96A8]">{game.location}</span>
    </span>
  );
}

function splitRoi(history: TeamHistory, split: LocationFilter): number | null {
  if (split === "HOME") return history.home_ats.roi_pct;
  if (split === "AWAY") return history.away_ats.roi_pct;
  return history.ats_roi_pct;
}

function splitUnits(history: TeamHistory, split: LocationFilter): number | null {
  if (split === "HOME") return history.home_ats.units;
  if (split === "AWAY") return history.away_ats.units;
  return history.cumulative_units;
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
