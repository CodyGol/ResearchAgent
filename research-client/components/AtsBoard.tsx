"use client";

import { useEffect, useState } from "react";
import { ProductNav } from "@/components/ProductNav";
import { teamColor } from "@/lib/nbaColors";
import {
  bestTeam,
  formatCover,
  formatForm,
  formatRecord,
  formatRoi,
  formatSigned,
  formatUpdated,
  formatWinLoss,
  isTeamStatePayload,
  outlierCount,
  roiOf,
  roiTone,
  sortTeams,
  unitsOf,
  type BoardMode,
  type SortDir,
  type SortKey,
  type TeamRow,
  type TeamStatePayload,
} from "@/lib/ats";

const COLUMNS: { key: SortKey; label: string; featured?: boolean }[] = [
  { key: "team", label: "Team" },
  { key: "wl", label: "W–L" },
  { key: "form", label: "L10 / Streak" },
  { key: "ats", label: "ATS Record" },
  { key: "cover", label: "Cover %" },
  { key: "margin", label: "ATS +/-" },
  { key: "units", label: "Net Units", featured: true },
  { key: "roi", label: "ROI %", featured: true },
];

const TAG: Record<string, { label: string; className: string }> = {
  SURGING: { label: "SURGING", className: "bg-emerald-400/10 text-emerald-300" },
  PAPER_TIGER: { label: "PAPER TIGER", className: "bg-amber-400/10 text-amber-300" },
  SLUMPING: { label: "SLUMPING", className: "bg-rose-400/10 text-rose-300" },
};

async function loadBoard(): Promise<TeamStatePayload> {
  const response = await fetch("/api/team-state", { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isTeamStatePayload(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : `Team state request failed (${response.status})`;
    throw new Error(message);
  }
  return body;
}

/** One fetch. Sorting and the back/fade toggle stay on the client. */
export function AtsBoard({ load = loadBoard }: { load?: () => Promise<TeamStatePayload> }) {
  const [board, setBoard] = useState<TeamStatePayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<BoardMode>("back");
  const [sortKey, setSortKey] = useState<SortKey>("roi");
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  useEffect(() => {
    let cancelled = false;
    load()
      .then((payload) => {
        if (cancelled) return;
        setBoard(payload);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(reason instanceof Error ? reason.message : "Team state request failed");
      });
    return () => {
      cancelled = true;
    };
  }, [load]);

  const teams = board?.teams ?? [];
  const ranked = sortTeams(teams, mode, sortKey, sortDir);
  const back = bestTeam(teams, "back");
  const fade = bestTeam(teams, "fade");

  function chooseMode(next: BoardMode) {
    setMode(next);
    setSortKey("roi");
    setSortDir("desc");
  }

  function chooseSort(key: SortKey) {
    if (key === sortKey) {
      setSortDir((dir) => (dir === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDir(key === "team" ? "asc" : "desc");
  }

  return (
    <div className="min-h-screen text-ink">
      <header className="sticky top-0 z-20 border-b border-line/70 bg-canvas/80 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl flex-wrap items-start justify-between gap-4 px-4 py-3.5">
          <div>
            <h1 className="text-base font-semibold tracking-tight">NBA ATS Profitability · 2026–27</h1>
            <p className="mt-1 text-xs text-zinc-500">Flat -110 unit ROI — who to back and who to fade this season</p>
            <div className="mt-3">
              <ProductNav current="ats" />
            </div>
          </div>
          <div className="flex flex-col items-end gap-2">
            <div className="flex items-center gap-1" role="group" aria-label="Profit mode">
              <ModeButton pressed={mode === "back"} onClick={() => chooseMode("back")}>
                Best to Back
              </ModeButton>
              <ModeButton pressed={mode === "fade"} onClick={() => chooseMode("fade")}>
                Best to Fade
              </ModeButton>
            </div>
            <p className="text-xs tabular-nums text-zinc-500" data-testid="ats-updated">
              {board ? formatUpdated(board.updated_at) : error ? "Update failed" : "Loading"}
            </p>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        {error ? <p className="mb-4 text-sm text-rose-300">{error}</p> : null}
        <section className="grid gap-3 sm:grid-cols-3" aria-label="Season summary">
          <SummaryCard label="#1 Most Profitable to Back" team={back} mode="back" />
          <SummaryCard label="#1 Most Profitable to Fade" team={fade} mode="fade" />
          <article className="rounded-xl border border-zinc-800 bg-zinc-950 px-4 py-3">
            <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-500">ACTIVE OUTLIERS</p>
            <p className="mt-2 font-mono text-3xl tabular-nums text-white" data-testid="outlier-count">
              {outlierCount(teams)}
            </p>
            <p className="mt-1 text-xs text-zinc-500">Surging and paper tiger</p>
          </article>
        </section>
        <div className="mt-4 overflow-x-auto rounded-xl border border-zinc-800">
          <table className="w-full min-w-[760px] border-collapse text-left text-sm">
            <thead className="bg-zinc-950 text-[10px] tracking-[0.12em] text-zinc-500">
              <tr>
                <th className="px-3 py-2 font-medium">Rank</th>
                {COLUMNS.map((column) => (
                  <th key={column.key} className={`px-3 py-2 font-medium ${column.key === "team" ? "text-left" : "text-right"}`} aria-sort={sortKey === column.key ? (sortDir === "asc" ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => chooseSort(column.key)}
                      className={`tabular-nums ${column.featured ? "font-semibold text-zinc-200" : "text-zinc-500 hover:text-zinc-300"}`}
                    >
                      {column.label}
                      {sortKey === column.key ? (sortDir === "asc" ? " ↑" : " ↓") : ""}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ranked.map((team, index) => (
                <TeamTableRow key={team.team_abbr} team={team} rank={index + 1} mode={mode} />
              ))}
              {board && ranked.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-3 py-8 text-center text-sm text-zinc-500">
                    No team state yet.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </main>
    </div>
  );
}

function ModeButton({ pressed, onClick, children }: { pressed: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={
        pressed
          ? "rounded-full bg-white px-3 py-1 text-xs font-medium text-zinc-950"
          : "rounded-full border border-zinc-700 bg-zinc-900 px-3 py-1 text-xs text-zinc-400 hover:text-zinc-200"
      }
    >
      {children}
    </button>
  );
}

function SummaryCard({ label, team, mode }: { label: string; team: TeamRow | null; mode: BoardMode }) {
  const roi = team ? roiOf(team, mode) : null;
  return (
    <article className="rounded-xl border border-zinc-800 bg-zinc-950 px-4 py-3">
      <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-500">{label.toUpperCase()}</p>
      {team ? (
        <>
          <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-white">
            <span className="h-3.5 w-[3px] rounded-full" style={{ backgroundColor: teamColor(team.team_abbr) }} aria-hidden="true" />
            {team.team_abbr}
          </p>
          <p className="mt-1 text-xs tabular-nums text-zinc-400">
            {formatRecord(team)} ATS <RoiValue value={roi} />
          </p>
        </>
      ) : (
        <p className="mt-2 text-sm text-zinc-500">—</p>
      )}
    </article>
  );
}

function TeamTableRow({ team, rank, mode }: { team: TeamRow; rank: number; mode: BoardMode }) {
  const tag = TAG[team.state_tag];
  const roi = roiOf(team, mode);
  const tone = roiTone(roi);
  const roiClass = tone === "hot" ? "font-semibold text-emerald-400" : tone === "cold" ? "font-semibold text-rose-400" : "font-semibold text-zinc-400";
  return (
    <tr className="border-t border-zinc-800/80 odd:bg-zinc-950 even:bg-zinc-900/40">
      <td className="px-3 py-2.5 tabular-nums text-zinc-500">{rank}</td>
      <td className="px-3 py-2.5">
        <span className="flex items-center gap-2">
          <span className="h-3.5 w-[3px] shrink-0 rounded-full" style={{ backgroundColor: teamColor(team.team_abbr) }} aria-hidden="true" />
          <span className="font-medium text-white">{team.team_abbr}</span>
          {tag ? <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium tracking-wide ${tag.className}`}>{tag.label}</span> : null}
        </span>
      </td>
      <td className="px-3 py-2.5 text-right tabular-nums text-zinc-300">{formatWinLoss(team)}</td>
      <td className="px-3 py-2.5 text-right tabular-nums text-zinc-400">{formatForm(team)}</td>
      <td className="px-3 py-2.5 text-right tabular-nums text-zinc-300">{formatRecord(team)}</td>
      <td className="px-3 py-2.5 text-right tabular-nums text-zinc-400">{formatCover(team.ats_win_pct)}</td>
      <td className="px-3 py-2.5 text-right tabular-nums text-zinc-300">{formatSigned(team.ats_margin, 1)}</td>
      <td className="px-3 py-2.5 text-right tabular-nums text-zinc-200">{formatSigned(unitsOf(team, mode), 2)}</td>
      <td className={`px-3 py-2.5 text-right tabular-nums ${roiClass}`}>{formatRoi(roi)}</td>
    </tr>
  );
}

function RoiValue({ value }: { value: number | null }) {
  const tone = roiTone(value);
  const color = tone === "hot" ? "text-emerald-400" : tone === "cold" ? "text-rose-400" : "text-zinc-400";
  return <span className={`font-semibold ${color}`}>{formatRoi(value)}</span>;
}
