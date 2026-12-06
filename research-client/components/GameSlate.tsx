"use client";

import { useMemo, useState } from "react";
import { GameCard } from "@/components/GameCard";
import { MarketShell } from "@/components/MarketShell";
import { RefreshPanel, type RefreshSummary } from "@/components/RefreshPanel";
import {
  DEFAULT_SLATE_DATE,
  EDGE_HIGHLIGHT_PP,
  dateWindow,
  formatShortDate,
  formatSlateDate,
  formatWeekday,
  groupByDate,
  isDateKey,
  latestAvailableDate,
  sortedDates,
  summarize,
} from "@/lib/nbaMarket";
import type { NbaSlate } from "@/lib/nbaSlate";

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function DatePill({
  date,
  active,
  onSelect,
}: {
  date: string;
  active: boolean;
  onSelect: (date: string) => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      aria-label={formatSlateDate(date)}
      data-date={date}
      onClick={() => onSelect(date)}
      className={`shrink-0 rounded-full border px-3 py-1 text-center text-sm tabular-nums transition ${
        active
          ? "border-stone-900 bg-stone-900 text-white"
          : "border-stone-200 bg-white text-stone-700 hover:border-stone-400"
      }`}
    >
      <span className="mr-1 text-xs opacity-70">{formatWeekday(date)}</span>
      {formatShortDate(date)}
    </button>
  );
}

export function GameSlate({
  slate,
  timeZone,
  refresh,
  initialDate,
  onDateChange,
}: {
  slate: NbaSlate;
  timeZone: string;
  refresh?: () => Promise<RefreshSummary>;
  /** Slate date to open on. Defaults to the Dec 6, 2026 slate. */
  initialDate?: string | null;
  onDateChange?: (date: string) => void;
}) {
  const [selected, setSelected] = useState(isDateKey(initialDate) ? initialDate : DEFAULT_SLATE_DATE);
  const groups = useMemo(() => groupByDate(slate.games), [slate.games]);
  const dates = useMemo(() => sortedDates(groups), [groups]);
  const games = groups.get(selected) ?? [];
  const summary = summarize(games);
  const pills = dateWindow(dates, selected);
  const previous = [...dates].reverse().find((date) => date < selected);
  const next = dates.find((date) => date > selected);
  const latest = latestAvailableDate(groups);

  const choose = (date: string) => {
    setSelected(date);
    onDateChange?.(date);
  };

  return (
    <MarketShell dateLabel={formatSlateDate(selected)}>
      <div className="mx-auto max-w-5xl px-4 py-6" data-testid="game-slate">
        <nav aria-label="Slate dates" className="mb-5 flex items-center gap-2 overflow-x-auto pb-1">
          <button
            type="button"
            aria-label="Previous slate date"
            disabled={!previous}
            onClick={() => previous && choose(previous)}
            className="shrink-0 rounded-full border border-stone-200 bg-white px-2.5 py-1 text-sm disabled:opacity-40"
          >
            ‹
          </button>
          {pills.map((date) => (
            <DatePill key={date} date={date} active={date === selected} onSelect={choose} />
          ))}
          <button
            type="button"
            aria-label="Next slate date"
            disabled={!next}
            onClick={() => next && choose(next)}
            className="shrink-0 rounded-full border border-stone-200 bg-white px-2.5 py-1 text-sm disabled:opacity-40"
          >
            ›
          </button>
        </nav>

        <section className="mb-5 flex flex-wrap items-start justify-between gap-4" data-testid="slate-summary">
          <div>
            <h1 className="text-2xl font-semibold tabular-nums tracking-tight">{formatSlateDate(selected)}</h1>
            <p className="mt-1 text-sm tabular-nums text-stone-600">
              <span data-testid="game-count">{plural(summary.total, "game")}</span>
              {" · "}
              <span data-testid="executable-count">{summary.executable} with executable Kalshi books</span>
            </p>
          </div>
          {slate.refresh_enabled === true ? <RefreshPanel refresh={refresh} /> : null}
        </section>

        {games.length === 0 ? (
          <div className="rounded-xl border border-dashed border-stone-300 bg-white p-6 text-sm" data-testid="slate-empty">
            <p>
              No games loaded for {formatShortDate(selected)} yet — run{" "}
              <code className="rounded bg-stone-100 px-1 py-0.5 text-xs">refresh_nba_slate.py</code> to populate.
            </p>
            {latest && latest !== selected ? (
              <button
                type="button"
                data-testid="latest-slate"
                onClick={() => choose(latest)}
                className="mt-3 rounded-full border border-stone-300 bg-white px-3 py-1 text-sm tabular-nums hover:border-stone-500"
              >
                View latest slate · {formatShortDate(latest)}
              </button>
            ) : null}
          </div>
        ) : (
          <>
            <ul className="space-y-3">
              {games.map((game) => (
                <li key={game.official_game_id}>
                  <GameCard game={game} timeZone={timeZone} />
                </li>
              ))}
            </ul>
            <p className="mt-4 text-xs text-stone-500">
              Consensus is the no-vig sportsbook probability. Kalshi ask is the YES price for that team. Edge Δ is ask minus
              consensus in points, highlighted at {EDGE_HIGHLIGHT_PP} pp or more, and only for executable in-window books. It
              is a comparison, not a recommendation.
            </p>
          </>
        )}

        <footer className="mt-8 border-t border-stone-200 pt-3 text-xs text-stone-500">
          <p>
            Schedule retrieved {slate.schedule.retrieved_at ?? "—"}. Coverage {slate.schedule.coverage_start ?? "—"} through{" "}
            {slate.schedule.coverage_end ?? "—"}. {slate.schedule.limitation}
          </p>
          {slate.schedule.games_omitted > 0 ? (
            <p className="mt-1">
              {slate.schedule.games_omitted} source rows were omitted because a team or game id was missing.
            </p>
          ) : null}
        </footer>
      </div>
    </MarketShell>
  );
}
