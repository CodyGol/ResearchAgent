"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  formatCents,
  formatRecord,
  formatSigned,
  isScreenerPayload,
  matchesRegime,
  recentRecord,
  regimeLabel,
  viewedSplit,
  type League,
  type LocationFilter,
  type RegimeFilter,
  type ScreenerPayload,
  type ScreenerTeam,
} from "@/lib/screener";

const REGIMES: RegimeFilter[] = ["ALL", "SURGING", "COLD", "PAPER_TIGER", "TONIGHT"];
const LOCATIONS: { id: LocationFilter; label: string }[] = [
  { id: "ALL", label: "All" },
  { id: "HOME", label: "Home" },
  { id: "AWAY", label: "Away" },
];
type SortKey = "ticker" | "ats" | "roi" | "l10" | "units" | "regime" | "tonight";

async function loadScreener(league: League): Promise<ScreenerPayload> {
  const response = await fetch(`/api/screener?league=${league}`, { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isScreenerPayload(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : "Screener request failed";
    throw new Error(message);
  }
  return body;
}

export function Screener({
  initialLeague = "nba",
  load = loadScreener,
}: {
  initialLeague?: League;
  load?: (league: League) => Promise<ScreenerPayload>;
}) {
  const router = useRouter();
  const [league, setLeague] = useState<League>(initialLeague);
  const [payload, setPayload] = useState<ScreenerPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [regime, setRegime] = useState<RegimeFilter>("ALL");
  const [split, setSplit] = useState<LocationFilter>("ALL");
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("roi");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  useEffect(() => {
    setLeague(initialLeague);
  }, [initialLeague]);

  useEffect(() => {
    let cancelled = false;
    load(league)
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
  }, [load, league]);

  const teams = useMemo(() => {
    const needle = query.trim().toUpperCase();
    const rows = (payload?.teams ?? []).filter((team) => matchesRegime(team, regime) && (!needle || team.team_abbr.includes(needle) || team.team_name.toUpperCase().includes(needle)));
    return [...rows].sort((a, b) => compareTeams(a, b, sortKey, sortDir, split, league));
  }, [payload, regime, query, sortKey, sortDir, split, league]);

  function chooseSort(key: SortKey) {
    if (key === sortKey) {
      setSortDir((dir) => (dir === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDir(key === "ticker" ? "asc" : "desc");
  }

  const recentLabel = league === "nfl" ? "L5" : "L10";
  const slateLabel = league === "nfl" ? "This Week" : "Tonight";

  return (
    <div className="min-h-screen overflow-x-hidden bg-[#0B0E11] text-[#EEF1F6]">
      <h1 className="sr-only">{league === "nfl" ? "NFL ATS Screener" : "NBA ATS Screener"}</h1>
      <header className="sticky top-0 z-30 border-b border-[#1F2630] bg-[#0B0E11]/95 px-3 py-2 backdrop-blur sm:px-6">
        <div className="mx-auto flex max-w-6xl flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <Segmented
              label="League"
              value={league}
              options={[
                { id: "nba", label: "NBA" },
                { id: "nfl", label: "NFL" },
              ]}
              onChange={(next) => {
                setLeague(next);
                router.replace(next === "nfl" ? "/?league=nfl" : "/");
              }}
            />
            <nav aria-label="Products" className="inline-flex h-9 shrink-0 items-center rounded-full border border-[#1F2630] bg-[#12161C] p-0.5">
              <Link href={league === "nfl" ? "/?league=nfl" : "/"} aria-current="page" className="inline-flex h-full items-center rounded-full bg-[#EEF1F6] px-3 text-[11px] font-medium text-[#0B0E11]">
                Screener
              </Link>
              <Link href="/radar" className="inline-flex h-full items-center rounded-full px-3 text-[11px] text-[#B9C1CE]">
                Radar
              </Link>
            </nav>
          </div>
          <div className="flex items-center gap-2">
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Ticker"
              aria-label="Team ticker"
              className="h-9 min-w-0 flex-1 rounded border border-[#1F2630] bg-[#12161C] px-2 font-mono text-xs uppercase outline-none placeholder:normal-case placeholder:text-[#77818F]"
            />
            <Segmented label="Location" value={split} options={LOCATIONS} onChange={setSplit} />
          </div>
          <div className="no-scrollbar -mx-3 flex gap-1 overflow-x-auto px-3 sm:mx-0 sm:px-0" role="group" aria-label="Regime">
            {REGIMES.map((item) => (
              <button
                key={item}
                type="button"
                aria-pressed={regime === item}
                onClick={() => setRegime(item)}
                className={`shrink-0 rounded-full border px-2.5 py-1 font-mono text-[11px] tracking-wide ${regime === item ? "border-[#F59E0B] bg-[#F59E0B] text-[#0B0E11]" : "border-[#1F2630] bg-[#12161C] text-[#B9C1CE]"}`}
              >
                {regimeName(item, league)}
              </button>
            ))}
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-3 py-2 sm:px-6">
        {error ? <p className="mb-3 text-sm text-[#EF4444]">{error}</p> : null}
        <div className="overflow-hidden rounded border border-[#1F2630]">
          <table className="w-full table-fixed border-collapse text-left text-[11px] md:table-auto md:text-xs">
            <thead className="bg-[#12161C] text-[10px] tracking-wide text-[#8C96A8]">
              <tr>
                <SortHead label="Team" desktop="Ticker" sortKey="ticker" active={sortKey} dir={sortDir} onSort={chooseSort} align="left" />
                <SortHead label="ATS" sortKey="ats" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label={recentLabel} sortKey="l10" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label="Units" sortKey="units" active={sortKey} dir={sortDir} onSort={chooseSort} className="hidden md:table-cell" />
                <SortHead label="ROI" sortKey="roi" active={sortKey} dir={sortDir} onSort={chooseSort} />
                <SortHead label="Regime" sortKey="regime" active={sortKey} dir={sortDir} onSort={chooseSort} className="hidden md:table-cell" />
                <SortHead label={slateLabel} sortKey="tonight" active={sortKey} dir={sortDir} onSort={chooseSort} className="hidden md:table-cell" />
              </tr>
            </thead>
            <tbody>
              {teams.map((team) => {
                const view = viewedSplit(team, split);
                const recent = recentRecord(team, league);
                return (
                  <tr
                    key={team.team_abbr}
                    className="cursor-pointer border-t border-[#1F2630] bg-[#12161C] hover:bg-[#1F2630]"
                    onClick={() => router.push(teamHref(team.team_abbr, league))}
                  >
                    <td className="px-1.5 py-2 md:px-2">
                      <Link href={teamHref(team.team_abbr, league)} aria-label={team.team_abbr} className="block min-w-0" onClick={(event) => event.stopPropagation()}>
                        <span className="font-mono text-sm font-semibold text-white">{team.team_abbr}</span>
                        <span className="mt-0.5 block truncate text-[11px] leading-none md:hidden">
                          <SlateOrRegime team={team} />
                        </span>
                      </Link>
                    </td>
                    <td className="px-1 py-2 text-right font-mono tabular-nums text-[#B9C1CE] md:px-2">{formatRecord(view.wins, view.losses, view.pushes)}</td>
                    <td className="px-1 py-2 text-right font-mono tabular-nums text-[#B9C1CE] md:px-2">{formatRecord(recent.wins, recent.losses)}</td>
                    <td className="hidden px-2 py-2 text-right font-mono tabular-nums text-[#B9C1CE] md:table-cell">{formatSigned(view.units, 2)}</td>
                    <td className="px-1 py-2 text-right md:px-2">
                      <span className={`inline-block rounded px-1.5 py-0.5 font-mono tabular-nums ${roiBadge(view.roi)}`}>{formatSigned(view.roi, 1)}%</span>
                      <span className="mt-0.5 block font-mono text-[11px] tabular-nums leading-none text-[#8C96A8] md:hidden">{formatUnits(view.units)}</span>
                    </td>
                    <td className="hidden px-2 py-2 text-right md:table-cell">
                      <Regime tag={team.state_tag} />
                    </td>
                    <td className="hidden px-2 py-2 text-right font-mono tabular-nums text-[#EEF1F6] md:table-cell">
                      <Tonight team={team} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {payload && teams.length === 0 ? <p className="mt-3 text-sm text-[#8C96A8]">No tickers match this filter.</p> : null}
        <p className="mt-3 text-center text-[11px] text-[#77818F]">Flat -110 cumulative units</p>
      </main>
    </div>
  );
}

function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { id: T; label: string }[];
  onChange: (next: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex h-9 shrink-0 items-center rounded-md border border-[#1F2630] bg-[#12161C] p-0.5">
      {options.map((item) => (
        <button
          key={item.id}
          type="button"
          aria-pressed={value === item.id}
          onClick={() => onChange(item.id)}
          className={`h-full rounded px-2.5 font-mono text-[11px] tracking-wide ${value === item.id ? "bg-[#EEF1F6] text-[#0B0E11]" : "text-[#B9C1CE]"}`}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

function SlateOrRegime({ team }: { team: ScreenerTeam }) {
  if (!team.tonight_opponent) return <Regime tag={team.state_tag} />;
  return <Tonight team={team} />;
}

function Tonight({ team }: { team: ScreenerTeam }) {
  if (!team.tonight_opponent) return <span className="text-[#77818F]">—</span>;
  const cents = formatCents(team.tonight_kalshi);
  return (
    <span className="font-mono tabular-nums text-[#EEF1F6]">
      {formatSigned(team.tonight_spread, 1)}
      {cents ? <span className="text-[#F59E0B]"> · {cents}</span> : null}
    </span>
  );
}

function Regime({ tag }: { tag: string }) {
  const label = regimeLabel(tag);
  const color = tag === "SURGING" ? "text-[#10B981]" : tag === "PAPER_TIGER" || tag === "SLUMPING" ? "text-[#EF4444]" : "text-[#8C96A8]";
  return <span className={`font-mono text-[11px] tracking-wide ${color}`}>{label}</span>;
}

function SortHead({
  label,
  desktop,
  sortKey,
  active,
  dir,
  onSort,
  align = "right",
  className = "",
}: {
  label: string;
  desktop?: string;
  sortKey: SortKey;
  active: SortKey;
  dir: "asc" | "desc";
  onSort: (key: SortKey) => void;
  align?: "left" | "right";
  className?: string;
}) {
  const mark = active === sortKey ? (dir === "asc" ? " ↑" : " ↓") : "";
  return (
    <th className={`px-1 py-2 font-medium md:px-2 ${align === "right" ? "text-right" : "text-left"} ${className}`}>
      <button type="button" onClick={() => onSort(sortKey)} className="font-mono">
        {desktop ? (
          <>
            <span className="md:hidden">{label}</span>
            <span className="hidden md:inline">{desktop}</span>
          </>
        ) : (
          label
        )}
        {mark}
      </button>
    </th>
  );
}

function regimeName(filter: RegimeFilter, league: League): string {
  if (filter === "ALL") return "All";
  if (filter === "SURGING") return "Surging";
  if (filter === "COLD") return "Cold";
  if (filter === "PAPER_TIGER") return "Paper Tiger";
  return league === "nfl" ? "This Week" : "Tonight";
}

function roiBadge(value: number | null): string {
  if (value === null || value === 0) return "bg-[#1F2630] text-[#B9C1CE]";
  return value > 0 ? "bg-[#10B981]/15 text-[#10B981]" : "bg-[#EF4444]/15 text-[#EF4444]";
}

function formatUnits(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${formatSigned(value, 2)}u`;
}

function teamHref(abbr: string, league: League): string {
  return league === "nfl" ? `/team/${abbr}?league=nfl` : `/team/${abbr}`;
}

function compareTeams(a: ScreenerTeam, b: ScreenerTeam, key: SortKey, dir: "asc" | "desc", split: LocationFilter, league: League): number {
  const factor = dir === "asc" ? 1 : -1;
  const number = (left: number | null, right: number | null) => factor * ((left ?? -Infinity) - (right ?? -Infinity));
  const leftView = viewedSplit(a, split);
  const rightView = viewedSplit(b, split);
  if (key === "ticker" || key === "regime") {
    const left = key === "ticker" ? a.team_abbr : regimeLabel(a.state_tag);
    const right = key === "ticker" ? b.team_abbr : regimeLabel(b.state_tag);
    return factor * left.localeCompare(right);
  }
  if (key === "ats") return number(leftView.wins, rightView.wins);
  if (key === "l10") return number(recentRecord(a, league).wins, recentRecord(b, league).wins);
  if (key === "units") return number(leftView.units, rightView.units);
  if (key === "tonight") return number(a.tonight_spread, b.tonight_spread);
  return number(leftView.roi, rightView.roi);
}
