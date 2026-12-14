"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  alertBadge,
  formatSpread,
  formatStatus,
  isRadarPayload,
  matchesFilter,
  type RadarFilter,
  type RadarGame,
  type RadarPayload,
} from "@/lib/radar";

const FILTERS: { id: RadarFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "live", label: "Live" },
  { id: "alerts", label: "Alerts" },
];

async function loadBoard(): Promise<RadarPayload> {
  const response = await fetch("/api/radar", { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isRadarPayload(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : `Radar request failed (${response.status})`;
    throw new Error(message);
  }
  return body;
}

/** Polls the radar board every 15 seconds. `load` and `intervalMs` exist so tests can drive it. */
export function RadarScreen({
  load = loadBoard,
  intervalMs = 15_000,
}: {
  load?: () => Promise<RadarPayload>;
  intervalMs?: number;
}) {
  const [board, setBoard] = useState<RadarPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<RadarFilter>("all");
  const [fetchedAt, setFetchedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    let cancelled = false;
    const pull = () => {
      load()
        .then((payload) => {
          if (cancelled) return;
          setBoard(payload);
          setError(null);
          setFetchedAt(Date.now());
        })
        .catch((reason: unknown) => {
          if (cancelled) return;
          setError(reason instanceof Error ? reason.message : "Radar request failed");
        });
    };
    pull();
    const poll = window.setInterval(pull, intervalMs);
    const beat = window.setInterval(() => setNow(Date.now()), 1000);
    return () => {
      cancelled = true;
      window.clearInterval(poll);
      window.clearInterval(beat);
    };
  }, [load, intervalMs]);

  const seconds = fetchedAt === null ? null : Math.max(0, Math.floor((now - fetchedAt) / 1000));
  const visible = (board?.games ?? []).filter((game) => matchesFilter(game, filter));

  return (
    <div className="min-h-screen text-ink">
      <header className="sticky top-0 z-20 border-b border-line/70 bg-canvas/80 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3.5">
          <div className="flex items-baseline gap-3">
            <h1 className="text-base font-semibold tracking-tight">NBA Live Radar</h1>
            <Link href="/" className="text-xs text-ink-3 hover:text-ink-2">
              Market Edge
            </Link>
          </div>
          <div className="flex items-center gap-1" role="group" aria-label="Filter games">
            {FILTERS.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed={filter === item.id}
                onClick={() => setFilter(item.id)}
                className={
                  filter === item.id
                    ? "rounded-full bg-ink px-3 py-1 text-xs font-medium text-canvas"
                    : "rounded-full border border-line bg-surface px-3 py-1 text-xs text-ink-2 hover:text-ink"
                }
              >
                {item.label}
              </button>
            ))}
          </div>
          <p className="flex items-center gap-2 text-xs text-ink-3" data-testid="radar-heartbeat">
            <span className={`h-2.5 w-2.5 rounded-full ${error && !board ? "bg-rose-400" : "animate-pulse bg-emerald-400"}`} aria-hidden="true" />
            {seconds === null ? (error ? "Update failed" : "Connecting") : `Updated ${seconds}s ago`}
          </p>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        {error ? (
          <p role="alert" className="mb-4 rounded-xl border border-rose-400/30 bg-rose-400/10 px-4 py-3 text-sm text-rose-100">
            {error}
          </p>
        ) : null}
        {board && visible.length === 0 ? (
          <p className="text-sm text-ink-3" data-testid="radar-empty">
            {board.games.length === 0 ? "No games on today's slate yet. The board fills in on the next tick." : "Nothing matches this filter."}
          </p>
        ) : null}
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {visible.map((game) => (
            <RadarCard key={game.game_id} game={game} />
          ))}
        </div>
      </main>
    </div>
  );
}

function RadarCard({ game }: { game: RadarGame }) {
  const hot = game.alerts.length > 0;
  const buyLow = game.alerts.some((alert) => alert.rule_type === "BUY_LOW_FAV");
  const spread = formatSpread(game.pregame_favorite, game.pregame_spread);
  const border = !hot ? "border-line" : buyLow ? "border-amber-400" : "border-rose-500";
  const awayThree = game.away_3pt || "—";
  const homeThree = game.home_3pt || "—";

  return (
    <article className={`rounded-xl border bg-surface px-4 py-3 ${border}`} data-testid={`radar-card-${game.game_id}`}>
      <div className="flex items-center justify-between gap-3 text-xs text-ink-3">
        <p className="tabular-nums">{formatStatus(game)}</p>
        {spread ? <p className="rounded-full border border-line bg-surface-2 px-2 py-0.5 text-ink-2">{spread}</p> : <span />}
      </div>
      {hot ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {game.alerts.map((alert) => (
            <span
              key={`${alert.rule_type}-${alert.created_at}`}
              className={`rounded px-1.5 py-0.5 text-[11px] font-bold tracking-wide ${alert.rule_type === "BUY_LOW_FAV" ? "bg-amber-400 text-black" : "bg-rose-500 text-white"}`}
            >
              {alertBadge(alert.rule_type)}
            </span>
          ))}
        </div>
      ) : null}
      <div className="mt-2 grid grid-cols-[1fr_auto] items-baseline gap-x-4">
        <p className="text-sm font-medium tracking-wide">{game.away_team}</p>
        <p className="font-mono text-3xl font-semibold tabular-nums leading-none">{game.away_score}</p>
        <p className="text-sm font-medium tracking-wide">{game.home_team}</p>
        <p className="font-mono text-3xl font-semibold tabular-nums leading-none">{game.home_score}</p>
      </div>
      {game.current_run_text ? (
        <p className="mt-2 inline-flex rounded-full bg-surface-2 px-2 py-0.5 text-xs font-medium text-ink">{game.current_run_text} run</p>
      ) : null}
      <p className="mt-2 text-xs tabular-nums text-ink-3">
        3PT: {game.away_team} {awayThree} | {game.home_team} {homeThree}
        <span className="mx-2 text-ink-4">·</span>
        TO: {game.away_to} - {game.home_to}
      </p>
      {game.alerts.map((alert) => (
        <footer key={`${alert.rule_type}-${alert.expires_at}`} className="mt-2 border-t border-line/80 pt-2">
          <p className="text-sm font-semibold text-ink">{alert.headline}</p>
          <p className="text-xs text-ink-2">{alert.context_line}</p>
        </footer>
      ))}
    </article>
  );
}
