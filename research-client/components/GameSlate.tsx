"use client";

import { useMemo, useState } from "react";
import { GameCard } from "@/components/GameCard";
import { useNow } from "@/lib/useNow";
import { MarketShell } from "@/components/MarketShell";
import { RefreshPanel, type RefreshSummary } from "@/components/RefreshPanel";
import {
  DEFAULT_SLATE_DATE,
  NET_EDGE_HIGHLIGHT_PP,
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
          ? "border-accent/60 bg-accent/15 text-ink"
          : "border-line bg-surface text-ink-2 hover:border-ink-4 hover:text-ink"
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
  now,
}: {
  slate: NbaSlate;
  timeZone: string;
  refresh?: () => Promise<RefreshSummary>;
  /** Slate date to open on. Defaults to the Dec 6, 2026 slate. */
  initialDate?: string | null;
  onDateChange?: (date: string) => void;
  /** Epoch milliseconds that observation ages are measured against. Defaults to the current time. */
  now?: number;
}) {
  const clockNow = useNow(now);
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
      <div className="mx-auto max-w-5xl px-4 py-8" data-testid="game-slate">
        <nav aria-label="Slate dates" className="mb-8 flex items-center gap-2 overflow-x-auto pb-1">
          <button
            type="button"
            aria-label="Previous slate date"
            disabled={!previous}
            onClick={() => previous && choose(previous)}
            className="shrink-0 rounded-full border border-line bg-surface px-2.5 py-1 text-sm text-ink-2 hover:border-ink-4 disabled:opacity-30 disabled:hover:border-line"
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
            className="shrink-0 rounded-full border border-line bg-surface px-2.5 py-1 text-sm text-ink-2 hover:border-ink-4 disabled:opacity-30 disabled:hover:border-line"
          >
            ›
          </button>
        </nav>

        <section className="mb-6 flex flex-wrap items-end justify-between gap-4" data-testid="slate-summary">
          <div>
            <h1 className="text-3xl font-semibold tabular-nums tracking-tight sm:text-4xl">{formatSlateDate(selected)}</h1>
            <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm tabular-nums text-ink-2">
              <span className="rounded-full bg-white/5 px-2.5 py-0.5" data-testid="game-count">{plural(summary.total, "game")}</span>
              <span
                className={`rounded-full px-2.5 py-0.5 ${summary.executable > 0 ? "bg-emerald-400/10 text-emerald-300" : "bg-white/5"}`}
                data-testid="executable-count"
              >
                {summary.executable} with executable Kalshi books
              </span>
            </p>
          </div>
          {slate.refresh_enabled === true ? <RefreshPanel refresh={refresh} /> : null}
        </section>

        {games.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-line bg-surface/60 p-8 text-sm text-ink-2" data-testid="slate-empty">
            <p>
              No games loaded for {formatShortDate(selected)} yet — run{" "}
              <code className="rounded bg-white/10 px-1 py-0.5 text-xs">refresh_nba_slate.py</code> to populate.
            </p>
            {latest && latest !== selected ? (
              <button
                type="button"
                data-testid="latest-slate"
                onClick={() => choose(latest)}
                className="mt-3 rounded-full border border-line bg-surface px-3 py-1 text-sm tabular-nums text-ink-2 hover:border-ink-4 hover:text-ink"
              >
                View latest slate · {formatShortDate(latest)}
              </button>
            ) : null}
          </div>
        ) : (
          <>
            <ul className="space-y-4">
              {games.map((game) => (
                <li key={game.official_game_id}>
                  <GameCard game={game} timeZone={timeZone} now={clockNow} />
                </li>
              ))}
            </ul>
            <p className="mt-6 max-w-3xl text-xs leading-relaxed text-ink-4">
              Consensus is the no-vig sportsbook probability. Kalshi ask is the YES price for that team. Est. net edge is
              consensus minus the ask minus an estimated Kalshi fee, in points; the line beneath it shows the gross
              difference and the fee. The fee is an estimate (7% × price × (1 − price), rounded up to $0.0001, one
              contract) and can differ from the exchange. A figure is highlighted at {NET_EDGE_HIGHLIGHT_PP} pp or more, and
              only for executable in-window books whose Kalshi and sportsbook prices were observed within 5 minutes of
              each other. A muted Pre-window figure compares prices that were observed together before the window
              opened; it is historical and is not executable. It is a comparison, not a recommendation.
            </p>
          </>
        )}

        <footer className="mt-10 border-t border-line/70 pt-4 text-xs leading-relaxed text-ink-4">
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
