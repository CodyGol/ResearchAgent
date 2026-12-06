"use client";

import Link from "next/link";
import { useRef, useState, type KeyboardEvent } from "react";
import { GameHistory } from "@/components/GameHistory";
import { GameMarkets } from "@/components/GameMarkets";
import { MarketSummaryBar } from "@/components/MarketSummaryBar";
import { MatchupSnapshotSection } from "@/components/MatchupSnapshot";
import type { NbaGameView, TeamSide } from "@/lib/nbaGame";
import { formatForm, formatTipoff } from "@/lib/nbaFormat";
import { marketSummary, slateDate } from "@/lib/nbaMarket";
import { useNow } from "@/lib/useNow";

const TABS = [
  { id: "matchup", label: "Matchup" },
  { id: "markets", label: "Markets" },
  { id: "history", label: "History" },
] as const;

type TabId = (typeof TABS)[number]["id"];

/** The tab lives in `?tab=` so a link opens on it. Matchup is the default and leaves the URL clean. */
function tabFromLocation(): TabId {
  if (typeof window === "undefined") return "matchup";
  const requested = new URLSearchParams(window.location.search).get("tab");
  return TABS.find((tab) => tab.id === requested)?.id ?? "matchup";
}

function record(team: TeamSide): string {
  if (team.form_available === false || team.record == null) return "Record unavailable";
  if (team.games_counted === 0) return "No prior games";
  return `${team.record.wins}-${team.record.losses}`;
}

/** `Away 4-5` for the road team, `Home 6-3` for the home team. */
function split(team: TeamSide, side: "away" | "home"): string | null {
  if (team.record == null) return null;
  return side === "home"
    ? `Home ${team.record.home_wins}-${team.record.home_losses}`
    : `Away ${team.record.away_wins}-${team.record.away_losses}`;
}

function FormChip({ team, side }: { team: TeamSide; side: "away" | "home" }) {
  const form = formatForm(team.last_five);
  const venue = split(team, side);
  return (
    <div className="min-w-0 rounded-xl bg-surface-2 px-3 py-2" data-testid={`form-${side}`}>
      <p className="flex items-baseline gap-2 tabular-nums">
        <span className="text-base font-semibold">{team.tricode}</span>
        <span className="text-sm text-ink-2">
          {record(team)}
          {form ? ` · ${form}` : ""}
        </span>
      </p>
      {venue ? <p className="text-xs tabular-nums text-ink-4">{venue}</p> : null}
    </div>
  );
}

function StatusPill({ view }: { view: NbaGameView }) {
  const { status, home_score: homeScore, away_score: awayScore } = view.game;
  const tone =
    status === "final"
      ? "bg-white/5 text-ink-3"
      : status === "live" || status === "in_progress"
        ? "bg-rose-400/10 text-rose-300"
        : "bg-sky-400/10 text-sky-300";
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize tabular-nums ${tone}`} data-testid="game-status">
      {status.replace("_", " ")}
      {homeScore != null && awayScore != null ? ` · ${awayScore}-${homeScore}` : ""}
    </span>
  );
}

function Tabs({ active, onSelect }: { active: TabId; onSelect: (id: TabId) => void }) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});

  function move(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const last = TABS.length - 1;
    const next =
      event.key === "ArrowRight" ? (index + 1) % TABS.length
      : event.key === "ArrowLeft" ? (index + last) % TABS.length
      : event.key === "Home" ? 0
      : event.key === "End" ? last
      : null;
    if (next == null) return;
    event.preventDefault();
    onSelect(TABS[next].id);
    refs.current[TABS[next].id]?.focus();
  }

  return (
    <div className="sticky top-[53px] z-10 -mx-4 bg-canvas/85 px-4 py-2 backdrop-blur-md">
      <div className="grid grid-cols-3 gap-1 rounded-xl border border-line bg-surface p-1" role="tablist" aria-label="Game sections">
        {TABS.map((tab, index) => {
          const selected = tab.id === active;
          return (
            <button
              key={tab.id}
              ref={(node) => {
                refs.current[tab.id] = node;
              }}
              type="button"
              role="tab"
              id={`tab-${tab.id}`}
              aria-selected={selected}
              aria-controls={`panel-${tab.id}`}
              tabIndex={selected ? 0 : -1}
              className={`rounded-lg px-3 py-2 text-sm font-medium transition ${
                selected ? "bg-surface-2 text-ink ring-1 ring-line" : "text-ink-3 hover:text-ink"
              }`}
              onClick={() => onSelect(tab.id)}
              onKeyDown={(event) => move(event, index)}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/**
 * The game page: a compact hero that is always visible, then Matchup, Markets and History as tabs.
 * Only the active tab is mounted. Every number is read from the view; nothing here is a recommendation.
 */
export function GameDetail({ view, timeZone, now }: { view: NbaGameView; timeZone: string; now?: number }) {
  const clockNow = useNow(now);
  const [tab, setTab] = useState<TabId>(tabFromLocation);
  const summary = marketSummary(view);
  const { away, home } = view.teams;

  function select(id: TabId) {
    setTab(id);
    const url = new URL(window.location.href);
    if (id === "matchup") url.searchParams.delete("tab");
    else url.searchParams.set("tab", id);
    window.history.replaceState(window.history.state, "", url);
  }

  return (
    <article className="mx-auto max-w-5xl px-4 pb-10 pt-4 sm:pt-6" data-testid="game-detail">
      <header className="rounded-2xl border border-line bg-surface p-4 sm:p-6" data-testid="game-hero">
        <Link href={`/?date=${slateDate(view.game)}`} className="inline-block text-sm text-ink-3 hover:text-ink">
          ← Slate
        </Link>
        <h1 className="mt-2 text-xl font-semibold tracking-tight sm:text-3xl">
          {view.game.away_name} at {view.game.home_name}
        </h1>
        <p className="mt-1.5 flex flex-wrap items-center gap-2 text-sm tabular-nums text-ink-2" data-testid="game-meta">
          <span>{formatTipoff(view.game.tipoff, timeZone)}</span>
          <StatusPill view={view} />
        </p>
        <div className="mt-3 grid grid-cols-2 gap-2">
          <FormChip team={away} side="away" />
          <FormChip team={home} side="home" />
        </div>
        <div className="mt-4 border-t border-line/60 pt-3">
          <MarketSummaryBar summary={summary} now={clockNow} />
        </div>
      </header>

      <Tabs active={tab} onSelect={select} />

      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} className="mt-1" tabIndex={0}>
        {tab === "matchup" ? (
          <MatchupSnapshotSection
            snapshot={view.matchup_snapshot}
            away={{ tricode: away.tricode, name: view.game.away_name }}
            home={{ tricode: home.tricode, name: view.game.home_name }}
            timeZone={timeZone}
          />
        ) : null}
        {tab === "markets" ? <GameMarkets view={view} timeZone={timeZone} now={clockNow} /> : null}
        {tab === "history" ? <GameHistory view={view} timeZone={timeZone} /> : null}
      </div>

      <p className="mt-6 text-center text-xs text-ink-4">Official game {view.game.official_game_id}</p>
    </article>
  );
}
