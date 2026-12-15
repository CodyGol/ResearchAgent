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

const COLUMNS: { key: SortKey; label: string; wideLabel?: string; featured?: boolean; desktopOnly?: boolean }[] = [
  { key: "team", label: "Team" },
  { key: "wl", label: "W–L", desktopOnly: true },
  { key: "form", label: "L10 / Streak", desktopOnly: true },
  { key: "ats", label: "ATS", wideLabel: "ATS Record" },
  { key: "cover", label: "Cover %", desktopOnly: true },
  { key: "margin", label: "ATS +/-", desktopOnly: true },
  { key: "units", label: "Units", wideLabel: "Net Units", featured: true },
  { key: "roi", label: "ROI %", featured: true },
];

const TAG: Record<string, { label: string; className: string }> = {
  SURGING: { label: "SURGING", className: "bg-emerald-400/10 text-emerald-300" },
  PAPER_TIGER: { label: "PAPER TIGER", className: "bg-amber-400/10 text-amber-300" },
  SLUMPING: { label: "SLUMPING", className: "bg-rose-400/10 text-rose-300" },
};

export type League = "nba" | "nfl";

async function loadBoard(league: League = "nba"): Promise<TeamStatePayload> {
  const response = await fetch(`/api/team-state?league=${league}`, { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isTeamStatePayload(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : `Team state request failed (${response.status})`;
    throw new Error(message);
  }
  return body;
}

/** One fetch. Sorting and the back/fade toggle stay on the client. */
export function AtsBoard({ load = loadBoard }: { load?: (league: League) => Promise<TeamStatePayload> }) {
  const [league, setLeague] = useState<League>("nba");
  const [board, setBoard] = useState<TeamStatePayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<BoardMode>("back");
  const [sortKey, setSortKey] = useState<SortKey>("roi");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [openTeam, setOpenTeam] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    load(league)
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
  }, [load, league]);

  const nfl = league === "nfl";
  const teams = board?.teams ?? [];
  const ranked = sortTeams(teams, mode, sortKey, sortDir);
  const back = bestTeam(teams, "back");
  const fade = bestTeam(teams, "fade");

  function chooseLeague(next: League) {
    setLeague(next);
    setOpenTeam(null);
    setSortKey("roi");
    setSortDir("desc");
  }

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
    <div className="min-h-screen overflow-x-hidden text-ink">
      <header className="sticky top-0 z-30 border-b border-zinc-800 bg-zinc-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-col gap-3 px-3 py-2.5 sm:flex-row sm:items-start sm:justify-between sm:px-6">
          <div className="min-w-0">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-3">
              <h1 className="text-sm font-semibold tracking-tight sm:text-base">
                {nfl ? "NFL ATS Profitability · 2026" : "NBA ATS Profitability · 2026–27"}
              </h1>
              <div className="grid w-full grid-cols-2 overflow-hidden rounded-full border border-zinc-800 sm:inline-flex sm:w-auto" role="group" aria-label="League">
                <LeagueButton pressed={league === "nba"} onClick={() => chooseLeague("nba")} edge="left">
                  NBA
                </LeagueButton>
                <LeagueButton pressed={league === "nfl"} onClick={() => chooseLeague("nfl")} edge="right">
                  NFL
                </LeagueButton>
              </div>
            </div>
            <p className="mt-1 text-[11px] leading-snug text-zinc-500 sm:text-xs">
              {nfl ? "2026 NFL Season" : "Flat -110 unit ROI — who to back and who to fade this season"}
            </p>
            <div className="mt-2.5">
              <ProductNav current="ats" />
            </div>
          </div>
          <div className="flex w-full flex-col gap-2 sm:w-auto sm:items-end">
            <div className="grid w-full grid-cols-2 overflow-hidden rounded-full border border-zinc-800 sm:inline-flex sm:w-auto sm:gap-1 sm:overflow-visible sm:rounded-none sm:border-0" role="group" aria-label="Profit mode">
              <ModeButton pressed={mode === "back"} onClick={() => chooseMode("back")} edge="left">
                Best to Back
              </ModeButton>
              <ModeButton pressed={mode === "fade"} onClick={() => chooseMode("fade")} edge="right">
                Best to Fade
              </ModeButton>
            </div>
            <p className="text-right text-[11px] tabular-nums text-zinc-500 sm:text-xs" data-testid="ats-updated">
              {board ? formatUpdated(board.updated_at) : error ? "Update failed" : "Loading"}
            </p>
          </div>
        </div>
      </header>
      <main className="mx-auto min-w-0 max-w-6xl px-3 py-4 sm:px-6 sm:py-6">
        {error ? <p className="mb-4 text-sm text-rose-300">{error}</p> : null}
        <section className="flex snap-x gap-2.5 overflow-x-auto pb-1 sm:grid sm:grid-cols-3 sm:overflow-visible" aria-label="Season summary">
          <SummaryCard label="#1 Most Profitable to Back" team={back} mode="back" league={league} />
          <SummaryCard label="#1 Most Profitable to Fade" team={fade} mode="fade" league={league} />
          <article className="min-w-[220px] shrink-0 snap-start rounded-xl border border-zinc-800 bg-zinc-950 px-4 py-3 sm:min-w-0">
            <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-500">ACTIVE OUTLIERS</p>
            <p className="mt-2 font-mono text-3xl tabular-nums text-white" data-testid="outlier-count">
              {outlierCount(teams)}
            </p>
            <p className="mt-1 text-xs text-zinc-500">Surging and paper tiger</p>
          </article>
        </section>
        <div className="mt-4 overflow-hidden rounded-xl border border-zinc-800">
          <table className="w-full border-collapse text-left text-sm">
            <thead className="bg-zinc-950 text-[10px] tracking-[0.12em] text-zinc-500">
              <tr>
                <th className="px-2 py-2.5 font-medium sm:px-4 sm:py-3">Rank</th>
                {COLUMNS.map((column) => {
                  const label = column.key === "form" && nfl ? "Streak" : column.label;
                  const wideLabel = column.key === "form" && nfl ? "Streak" : (column.wideLabel ?? column.label);
                  return (
                  <th
                    key={column.key}
                    className={`${cellPad} font-medium ${column.key === "team" ? "text-left" : "text-right"} ${column.desktopOnly ? "hidden md:table-cell" : ""}`}
                    aria-sort={sortKey === column.key ? (sortDir === "asc" ? "ascending" : "descending") : "none"}
                  >
                    <button
                      type="button"
                      onClick={() => chooseSort(column.key)}
                      className={`tabular-nums ${column.featured ? "font-semibold text-zinc-200" : "text-zinc-500 hover:text-zinc-300"}`}
                    >
                      <span className="md:hidden">{label}</span>
                      <span className="hidden md:inline">{wideLabel}</span>
                      {sortKey === column.key ? (sortDir === "asc" ? " ↑" : " ↓") : ""}
                    </button>
                  </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {ranked.map((team, index) => (
                <TeamTableRow
                  key={team.team_abbr}
                  team={team}
                  rank={index + 1}
                  mode={mode}
                  league={league}
                  open={openTeam === team.team_abbr}
                  onToggle={() => setOpenTeam((current) => (current === team.team_abbr ? null : team.team_abbr))}
                />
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

const cellPad = "px-2 py-2.5 sm:px-4 sm:py-3";

function ModeButton({ pressed, onClick, edge, children }: { pressed: boolean; onClick: () => void; edge: "left" | "right"; children: string }) {
  const shape = edge === "left" ? "rounded-l-full sm:rounded-full" : "rounded-r-full sm:rounded-full";
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={`min-h-[44px] px-3 text-xs font-medium ${shape} ${
        pressed ? "bg-white text-zinc-950" : "bg-zinc-900 text-zinc-400 hover:text-zinc-200 sm:border sm:border-zinc-700"
      }`}
    >
      {children}
    </button>
  );
}

function LeagueButton({ pressed, onClick, edge, children }: { pressed: boolean; onClick: () => void; edge: "left" | "right"; children: string }) {
  const shape = edge === "left" ? "rounded-l-full" : "rounded-r-full";
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={`min-h-[40px] px-4 text-xs font-medium ${shape} ${pressed ? "bg-white text-zinc-950" : "bg-zinc-900 text-zinc-400"}`}
    >
      {children}
    </button>
  );
}

function SummaryCard({ label, team, mode, league }: { label: string; team: TeamRow | null; mode: BoardMode; league: League }) {
  const roi = team ? roiOf(team, mode) : null;
  return (
    <article className="min-w-[220px] shrink-0 snap-start rounded-xl border border-zinc-800 bg-zinc-950 px-4 py-3 sm:min-w-0">
      <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-500">{label.toUpperCase()}</p>
      {team ? (
        <>
          <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-white">
            <span className="h-3.5 w-[3px] rounded-full" style={{ backgroundColor: teamColor(team.team_abbr, league) }} aria-hidden="true" />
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

function TeamTableRow({
  team,
  rank,
  mode,
  league,
  open,
  onToggle,
}: {
  team: TeamRow;
  rank: number;
  mode: BoardMode;
  league: League;
  open: boolean;
  onToggle: () => void;
}) {
  const tag = TAG[team.state_tag];
  const roi = roiOf(team, mode);
  const tone = roiTone(roi);
  const roiClass = tone === "hot" ? "font-semibold text-emerald-400" : tone === "cold" ? "font-semibold text-rose-400" : "font-semibold text-zinc-400";
  return (
    <>
      <tr
        className="cursor-pointer border-t border-zinc-800/80 odd:bg-zinc-950 even:bg-zinc-900/40"
        onClick={onToggle}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onToggle();
          }
        }}
        tabIndex={0}
        aria-expanded={open}
      >
        <td className={`${cellPad} tabular-nums text-zinc-500`}>{rank}</td>
        <td className={cellPad}>
          <span className="flex items-center gap-1.5 sm:gap-2">
            <span className="h-3.5 w-[3px] shrink-0 rounded-full" style={{ backgroundColor: teamColor(team.team_abbr, league) }} aria-hidden="true" />
            <span className="font-medium text-white">{team.team_abbr}</span>
            {tag ? <span className={`shrink-0 rounded px-1 py-0.5 text-[9px] font-medium tracking-wide sm:px-1.5 sm:text-[10px] ${tag.className}`}>{tag.label}</span> : null}
          </span>
        </td>
        <td className={`${cellPad} hidden text-right tabular-nums text-zinc-300 md:table-cell`}>{formatWinLoss(team)}</td>
        <td className={`${cellPad} hidden text-right tabular-nums text-zinc-400 md:table-cell`}>{league === "nfl" ? team.streak || "—" : formatForm(team)}</td>
        <td className={`${cellPad} text-right tabular-nums text-zinc-300`}>{formatRecord(team)}</td>
        <td className={`${cellPad} hidden text-right tabular-nums text-zinc-400 md:table-cell`}>{formatCover(team.ats_win_pct)}</td>
        <td className={`${cellPad} hidden text-right tabular-nums text-zinc-300 md:table-cell`}>{formatSigned(team.ats_margin, 1)}</td>
        <td className={`${cellPad} text-right tabular-nums text-zinc-200`}>{formatSigned(unitsOf(team, mode), 2)}</td>
        <td className={`${cellPad} text-right tabular-nums ${roiClass}`}>{formatRoi(roi)}</td>
      </tr>
      {open ? (
        <tr className="border-t border-zinc-800/80 bg-zinc-900/70">
          <td colSpan={9} className="px-3 py-3 sm:px-4">
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-4" data-testid={`team-detail-${team.team_abbr}`}>
              <Detail label="Team" value={team.team_name} />
              <Detail label={league === "nfl" && (team.ties ?? 0) > 0 ? "W–L–T" : "W–L"} value={formatWinLoss(team)} />
              {league === "nfl" ? null : <Detail label="L10" value={team.l10_wins === null || team.l10_losses === null ? "—" : `${team.l10_wins}-${team.l10_losses}`} />}
              <Detail label="Streak" value={team.streak || "—"} />
              <Detail label="Point diff" value={formatSigned(team.point_diff, 1)} />
              <Detail label="Cover %" value={formatCover(team.ats_win_pct)} />
              <Detail label="ATS +/-" value={formatSigned(team.ats_margin, 1)} />
            </dl>
          </td>
        </tr>
      ) : null}
    </>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[10px] tracking-[0.12em] text-zinc-500">{label.toUpperCase()}</dt>
      <dd className="mt-0.5 tabular-nums text-zinc-200">{value}</dd>
    </div>
  );
}

function RoiValue({ value }: { value: number | null }) {
  const tone = roiTone(value);
  const color = tone === "hot" ? "text-emerald-400" : tone === "cold" ? "text-rose-400" : "text-zinc-400";
  return <span className={`font-semibold ${color}`}>{formatRoi(value)}</span>;
}
