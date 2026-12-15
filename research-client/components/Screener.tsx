"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { ProductNav } from "@/components/ProductNav";
import { Sparkline } from "@/components/AtsCharts";
import {
  formatCents,
  formatRecord,
  formatSigned,
  isScreenerPayload,
  matchesRegime,
  regimeLabel,
  type RegimeFilter,
  type ScreenerPayload,
  type ScreenerTeam,
} from "@/lib/screener";

const FILTERS: RegimeFilter[] = ["ALL", "SURGING", "COLD", "PAPER_TIGER", "TONIGHT"];
type SortKey = "ticker" | "ats" | "roi" | "l10" | "regime" | "tonight";

async function loadScreener(): Promise<ScreenerPayload> {
  const response = await fetch("/api/screener", { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isScreenerPayload(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : "Screener request failed";
    throw new Error(message);
  }
  return body;
}

export function Screener({ load = loadScreener }: { load?: () => Promise<ScreenerPayload> }) {
  const router = useRouter();
  const [payload, setPayload] = useState<ScreenerPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [regime, setRegime] = useState<RegimeFilter>("ALL");
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("roi");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  useEffect(() => {
    let cancelled = false;
    load()
      .then((board) => {
        if (cancelled) return;
        setPayload(board);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Screener request failed");
      });
    return () => {
      cancelled = true;
    };
  }, [load]);

  const teams = useMemo(() => {
    const needle = query.trim().toUpperCase();
    const rows = (payload?.teams ?? []).filter((team) => matchesRegime(team, regime) && (!needle || team.team_abbr.includes(needle) || team.team_name.toUpperCase().includes(needle)));
    return [...rows].sort((a, b) => compareTeams(a, b, sortKey, sortDir));
  }, [payload, regime, query, sortKey, sortDir]);

  function chooseSort(key: SortKey) {
    if (key === sortKey) {
      setSortDir((dir) => (dir === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDir(key === "ticker" ? "asc" : "desc");
  }

  return (
    <div className="min-h-screen overflow-x-hidden bg-[#0B0E11] text-[#EEF1F6]">
      <header className="sticky top-0 z-30 border-b border-[#1F2630] bg-[#0B0E11]/95 px-3 py-3 backdrop-blur sm:px-6">
        <div className="mx-auto flex max-w-6xl flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-sm font-semibold tracking-tight sm:text-base">NBA ATS Screener · 2026–27</h1>
              <p className="text-[11px] text-[#8C96A8]">Flat -110 cumulative units</p>
            </div>
            <ProductNav current="ats" />
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <div className="flex gap-1 overflow-x-auto" role="group" aria-label="Regime">
              {FILTERS.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-pressed={regime === item}
                  onClick={() => setRegime(item)}
                  className={`shrink-0 rounded-full border px-2.5 py-1 font-mono text-[10px] tracking-wide ${regime === item ? "border-[#F59E0B] bg-[#F59E0B] text-[#0B0E11]" : "border-[#1F2630] bg-[#12161C] text-[#B9C1CE]"}`}
                >
                  {item === "PAPER_TIGER" ? "PAPER TIGER" : item}
                </button>
              ))}
            </div>
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Ticker"
              aria-label="Team ticker"
              className="h-8 w-full rounded border border-[#1F2630] bg-[#12161C] px-2 font-mono text-xs uppercase outline-none placeholder:normal-case placeholder:text-[#77818F] sm:ml-auto sm:w-36"
            />
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-3 py-3 sm:px-6">
        {error ? <p className="mb-3 text-sm text-[#EF4444]">{error}</p> : null}
        <div className="overflow-x-auto rounded border border-[#1F2630]">
          <table className="w-full min-w-[720px] border-collapse text-left text-xs">
            <thead className="bg-[#12161C] text-[10px] tracking-wide text-[#8C96A8]">
              <tr>
                <SortHead label="Ticker" sortKey="ticker" active={sortKey} dir={sortDir} onSort={chooseSort} align="left" />
                <th className="px-2 py-2 font-medium">Season Trend</th>
                <SortHead label="ATS" sortKey="ats" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label="ROI%" sortKey="roi" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label="L10" sortKey="l10" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label="Regime" sortKey="regime" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label="Tonight" sortKey="tonight" active={sortKey} dir={sortDir} onSort={chooseSort} />
              </tr>
            </thead>
            <tbody>
              {teams.map((team) => (
                <tr
                  key={team.team_abbr}
                  className="cursor-pointer border-t border-[#1F2630] bg-[#12161C] hover:bg-[#1F2630]"
                  onClick={() => router.push(`/team/${team.team_abbr}`)}
                >
                  <td className="px-2 py-1.5">
                    <Link href={`/team/${team.team_abbr}`} className="font-mono font-semibold text-white" onClick={(event) => event.stopPropagation()}>
                      {team.team_abbr}
                    </Link>
                  </td>
                  <td className="px-2 py-1">
                    <Sparkline series={team.series} />
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono tabular-nums text-[#B9C1CE]">{formatRecord(team.ats_wins, team.ats_losses, team.ats_pushes ?? 0)}</td>
                  <td className={`px-2 py-1.5 text-right font-mono tabular-nums ${tone(team.ats_roi_pct)}`}>{formatSigned(team.ats_roi_pct, 1)}%</td>
                  <td className="px-2 py-1.5 text-right font-mono tabular-nums text-[#B9C1CE]">{formatRecord(team.l10_wins, team.l10_losses)}</td>
                  <td className="px-2 py-1.5 text-right">
                    <Regime tag={team.state_tag} />
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono tabular-nums text-[#EEF1F6]">
                    <Tonight team={team} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {payload && teams.length === 0 ? <p className="mt-3 text-sm text-[#8C96A8]">No tickers match this filter.</p> : null}
      </main>
    </div>
  );
}

function Tonight({ team }: { team: ScreenerTeam }) {
  if (!team.tonight_opponent) return <span className="text-[#77818F]">—</span>;
  const cents = formatCents(team.tonight_kalshi);
  return (
    <span>
      {formatSigned(team.tonight_spread, 1)}
      {cents ? <span className="text-[#F59E0B]"> · {cents}</span> : null}
    </span>
  );
}

function Regime({ tag }: { tag: string }) {
  const label = regimeLabel(tag);
  const color = tag === "SURGING" ? "text-[#10B981]" : tag === "PAPER_TIGER" || tag === "SLUMPING" ? "text-[#EF4444]" : "text-[#8C96A8]";
  return <span className={`font-mono text-[10px] tracking-wide ${color}`}>{label}</span>;
}

function SortHead({
  label,
  sortKey,
  active,
  dir,
  onSort,
  align = "right",
}: {
  label: string;
  sortKey: SortKey;
  active: SortKey;
  dir: "asc" | "desc";
  onSort: (key: SortKey) => void;
  align?: "left" | "right";
}) {
  const mark = active === sortKey ? (dir === "asc" ? " ↑" : " ↓") : "";
  return (
    <th className={`px-2 py-2 font-medium ${align === "right" ? "text-right" : "text-left"}`}>
      <button type="button" onClick={() => onSort(sortKey)} className="font-mono">
        {label}
        {mark}
      </button>
    </th>
  );
}

function tone(value: number | null): string {
  if (value === null || value === 0) return "text-[#B9C1CE]";
  return value > 0 ? "text-[#10B981]" : "text-[#EF4444]";
}

function compareTeams(a: ScreenerTeam, b: ScreenerTeam, key: SortKey, dir: "asc" | "desc"): number {
  const factor = dir === "asc" ? 1 : -1;
  const number = (left: number | null, right: number | null) => factor * ((left ?? -Infinity) - (right ?? -Infinity));
  if (key === "ticker" || key === "regime") {
    const left = key === "ticker" ? a.team_abbr : regimeLabel(a.state_tag);
    const right = key === "ticker" ? b.team_abbr : regimeLabel(b.state_tag);
    return factor * left.localeCompare(right);
  }
  if (key === "ats") return number(a.ats_wins, b.ats_wins);
  if (key === "l10") return number(a.l10_wins, b.l10_wins);
  if (key === "tonight") return number(a.tonight_spread, b.tonight_spread);
  return number(a.ats_roi_pct, b.ats_roi_pct);
}
