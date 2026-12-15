"use client";

import { useEffect, useState } from "react";
import { ProductNav } from "@/components/ProductNav";
import { teamColor } from "@/lib/nbaColors";
import {
  alertBadge,
  favoriteIsTrailing,
  formatSpread,
  formatStatus,
  isRadarPayload,
  kalshiPill,
  matchesFilter,
  teamMeta,
  threePointTone,
  type RadarFilter,
  type RadarGame,
  type RadarPayload,
  type TeamMeta,
} from "@/lib/radar";
import {
  formatSignalRoi,
  formatSignalTime,
  formatTeamSpread,
  isRadarSignalList,
  resultLine,
  signalTag,
  triggerLine,
  type RadarSignal,
} from "@/lib/signals";

const FILTERS: { id: RadarFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "live", label: "Live" },
  { id: "alerts", label: "Alerts" },
];

async function loadRecentSignals(): Promise<RadarSignal[]> {
  const response = await fetch("/api/radar/alerts", { cache: "no-store" });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !isRadarSignalList(body)) {
    const message = body && typeof body === "object" && "error" in body ? String((body as { error: unknown }).error) : `Signal request failed (${response.status})`;
    throw new Error(message);
  }
  return body;
}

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
  loadSignals = loadRecentSignals,
  intervalMs = 15_000,
}: {
  load?: () => Promise<RadarPayload>;
  loadSignals?: () => Promise<RadarSignal[]>;
  intervalMs?: number;
}) {
  const [board, setBoard] = useState<RadarPayload | null>(null);
  const [signals, setSignals] = useState<RadarSignal[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [signalsError, setSignalsError] = useState<string | null>(null);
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
    const pullSignals = () => {
      loadSignals()
        .then((rows) => {
          if (cancelled) return;
          setSignals(rows);
          setSignalsError(null);
        })
        .catch((reason: unknown) => {
          if (cancelled) return;
          setSignalsError(reason instanceof Error ? reason.message : "Signal request failed");
        });
    };
    pull();
    pullSignals();
    const poll = window.setInterval(() => {
      pull();
      pullSignals();
    }, intervalMs);
    const beat = window.setInterval(() => setNow(Date.now()), 1000);
    return () => {
      cancelled = true;
      window.clearInterval(poll);
      window.clearInterval(beat);
    };
  }, [load, loadSignals, intervalMs]);

  const seconds = fetchedAt === null ? null : Math.max(0, Math.floor((now - fetchedAt) / 1000));
  const games = board?.games ?? [];
  const counts = {
    all: games.length,
    live: games.filter((game) => game.game_status === 2).length,
    alerts: games.filter((game) => game.alerts.length > 0).length,
  };
  const visible = games.filter((game) => matchesFilter(game, filter));
  const sections = groupSections(visible, filter);

  const heartbeat = seconds === null ? (error ? "Update failed" : "Connecting") : `Updated ${seconds}s ago`;

  return (
    <div className="min-h-screen overflow-x-hidden text-ink">
      <header className="sticky top-0 z-30 border-b border-zinc-800 bg-zinc-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-col gap-2 px-3 py-2.5 sm:px-6">
          <div className="flex items-center justify-between gap-3">
            <h1 className="truncate text-sm font-semibold tracking-tight sm:text-base">NBA Live Radar</h1>
            <p className="flex shrink-0 items-center gap-1.5 text-[11px] text-zinc-500" data-testid="radar-heartbeat">
              <span className={`h-2 w-2 rounded-full ${error && !board ? "bg-rose-400" : "animate-pulse bg-emerald-400"}`} aria-hidden="true" />
              <span className="whitespace-nowrap tabular-nums sm:hidden">{seconds === null ? (error ? "Failed" : "Live") : `${seconds}s`}</span>
              <span className="hidden whitespace-nowrap tabular-nums sm:inline">{heartbeat}</span>
            </p>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <ProductNav current="radar" />
            <div className="grid grid-cols-3 gap-1 sm:flex sm:items-center" role="group" aria-label="Filter games">
              {FILTERS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-pressed={filter === item.id}
                  onClick={() => setFilter(item.id)}
                  className={
                    filter === item.id
                      ? "min-h-[40px] rounded-full bg-white px-2 text-[11px] font-medium tabular-nums text-zinc-950 sm:px-3 sm:text-xs"
                      : "min-h-[40px] rounded-full border border-zinc-700 bg-zinc-900 px-2 text-[11px] tabular-nums text-zinc-400 hover:text-zinc-200 sm:px-3 sm:text-xs"
                  }
                >
                  {item.label} ({counts[item.id]})
                </button>
              ))}
            </div>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-3 py-4 sm:px-6 sm:py-6">
        {error ? (
          <p role="alert" className="mb-4 rounded-xl border border-rose-400/30 bg-rose-400/10 px-4 py-3 text-sm text-rose-100">
            {error}
          </p>
        ) : null}
        <RecentSignals signals={signals} error={signalsError} />
        {board && visible.length === 0 ? (
          <p className="text-sm text-ink-3" data-testid="radar-empty">
            {board.games.length === 0 ? "No games on today's slate yet. The board fills in on the next tick." : "Nothing matches this filter."}
          </p>
        ) : null}
        <div className="space-y-6">
          {sections.map((section) => (
            <section key={section.key}>
              {section.label ? (
                <h2 className="mb-2 text-[10px] font-medium tracking-[0.16em] text-zinc-500">{section.label}</h2>
              ) : null}
              <div className="grid grid-cols-1 gap-3 sm:gap-4 md:grid-cols-2 xl:grid-cols-3">
                {section.games.map((game) => (
                  <RadarCard key={game.game_id} game={game} />
                ))}
              </div>
            </section>
          ))}
        </div>
      </main>
    </div>
  );
}

function RecentSignals({ signals, error }: { signals: RadarSignal[] | null; error: string | null }) {
  const rows = signals ?? [];
  return (
    <section className="mb-6" aria-label="Recent signals">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="text-[10px] font-medium tracking-[0.16em] text-zinc-500">RECENT SIGNALS (48H)</h2>
        <span className="rounded-full bg-zinc-800 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-zinc-300">{rows.length}</span>
      </div>
      {error ? <p className="text-xs text-rose-200">{error}</p> : null}
      {signals && rows.length === 0 ? <p className="text-sm text-zinc-500">No signals in the last 48 hours.</p> : null}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {rows.map((signal) => (
          <SignalCard key={signal.id} signal={signal} />
        ))}
      </div>
    </section>
  );
}

function SignalCard({ signal }: { signal: RadarSignal }) {
  const tag = signalTag(signal.state_tag);
  const roi = formatSignalRoi(signal.ats_roi_pct);
  const roiClass = signal.ats_roi_pct !== null && signal.ats_roi_pct > 0 ? "text-emerald-400" : signal.ats_roi_pct !== null && signal.ats_roi_pct < 0 ? "text-rose-400" : "text-zinc-400";
  const tagClass =
    signal.state_tag === "SURGING" ? "bg-emerald-400/15 text-emerald-300" : signal.state_tag === "PAPER_TIGER" ? "bg-amber-400/15 text-amber-200" : signal.state_tag === "SLUMPING" ? "bg-rose-400/15 text-rose-200" : "bg-zinc-800 text-zinc-300";
  const won = signal.outcome === "COVERED" || signal.outcome === "WON";
  return (
    <article className="min-w-0 overflow-hidden rounded-xl border border-zinc-600 bg-zinc-950 px-3 py-3" data-testid={`signal-${signal.id}`}>
      <div className="flex items-center justify-between gap-2">
        <span
          className={`shrink-0 rounded px-2 py-1 text-[11px] font-bold tracking-wide ${signal.alert_type === "BUY_LOW_FAV" ? "bg-amber-400 text-black" : "bg-rose-500 text-white"}`}
        >
          {alertBadge(signal.alert_type)}
        </span>
        <time className="whitespace-nowrap text-[11px] tabular-nums text-zinc-300" dateTime={signal.created_at}>
          {formatSignalTime(signal.created_at)}
        </time>
      </div>
      <p className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold text-white">
        <span className="h-3.5 w-[3px] shrink-0 rounded-full" style={{ backgroundColor: teamColor(signal.team_abbr) }} aria-hidden="true" />
        <span className="tabular-nums">{formatTeamSpread(signal.team_abbr, signal.pregame_spread)}</span>
        {tag ? <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium tracking-wide ${tagClass}`}>{tag}</span> : null}
        {roi ? <span className={`tabular-nums ${roiClass}`}>{roi}</span> : null}
      </p>
      <dl className="mt-3 space-y-1.5 text-xs tabular-nums">
        <div className="flex flex-wrap gap-x-2">
          <dt className="text-zinc-500">Triggered:</dt>
          <dd className="text-zinc-100">{triggerLine(signal) || "—"}</dd>
        </div>
        <div className="flex flex-wrap gap-x-2">
          <dt className="text-zinc-500">Now / Final:</dt>
          <dd className="text-zinc-100">{resultLine(signal)}</dd>
        </div>
      </dl>
      {signal.game_status === 3 && signal.outcome ? (
        <p
          className={`mt-3 inline-flex rounded-full px-2 py-0.5 text-[11px] font-bold tracking-wide ${won ? "bg-emerald-400 text-zinc-950" : signal.outcome === "LOST" ? "bg-rose-500/20 text-rose-200" : "bg-zinc-800 text-zinc-300"}`}
        >
          {signal.outcome}
        </p>
      ) : null}
    </article>
  );
}

function groupSections(games: RadarGame[], filter: RadarFilter): { key: string; label: string | null; games: RadarGame[] }[] {
  if (filter !== "all") return [{ key: "flat", label: null, games }];
  const groups = [
    { key: "live", label: "LIVE", games: games.filter((game) => game.game_status === 2) },
    { key: "scheduled", label: "SCHEDULED", games: games.filter((game) => game.game_status === 1) },
    { key: "final", label: "FINAL", games: games.filter((game) => game.game_status === 3) },
  ].filter((group) => group.games.length > 0);
  const showHeaders = groups.length > 1;
  return groups.map((group) => ({ ...group, label: showHeaders ? group.label : null }));
}

function RadarCard({ game }: { game: RadarGame }) {
  const live = game.game_status === 2;
  const scheduled = game.game_status === 1;
  const hot = game.alerts.length > 0;
  const buyLow = game.alerts.some((alert) => alert.rule_type === "BUY_LOW_FAV");
  const spread = formatSpread(game.pregame_favorite, game.pregame_spread);
  const trailingFavorite = favoriteIsTrailing(game);
  const border = hot ? (buyLow ? "border-amber-400" : "border-rose-500") : live ? "border-zinc-700/80" : "border-zinc-800";
  const spreadClass = trailingFavorite
    ? "border-amber-500/40 text-amber-300"
    : "border-zinc-700 text-zinc-400";

  return (
    <article
      className={`overflow-hidden rounded-xl border bg-zinc-950 px-3 py-3 sm:px-4 ${border} ${scheduled ? "opacity-65" : "opacity-100"}`}
      data-testid={`radar-card-${game.game_id}`}
    >
      {hot ? (
        <div className="mb-2 flex flex-col gap-1.5">
          {game.alerts.map((alert) => (
            <span
              key={`${alert.rule_type}-${alert.created_at}`}
              className={`block w-full rounded px-2 py-1.5 text-center text-[11px] font-bold tracking-wide sm:inline-block sm:w-auto sm:px-1.5 sm:py-0.5 sm:text-left ${alert.rule_type === "BUY_LOW_FAV" ? "bg-amber-400 text-black" : "bg-rose-500 text-white"}`}
            >
              <span>{alertBadge(alert.rule_type)}</span>
              <AlertPrice game={game} alert={alert} />
            </span>
          ))}
        </div>
      ) : null}
      <div className="flex items-center justify-between gap-3 text-xs text-zinc-400">
        <p className="flex items-center gap-2 tabular-nums">
          {live ? <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" aria-hidden="true" /> : null}
          {formatStatus(game)}
        </p>
        {spread ? <p className={`whitespace-nowrap rounded-full border bg-zinc-900 px-2 py-0.5 ${spreadClass}`}>{spread}</p> : <span />}
      </div>
      <div className={`mt-3 grid items-center gap-y-2 ${scheduled ? "grid-cols-1" : "grid-cols-[1fr_4.5rem]"}`}>
        <TeamLine game={game} side="away" />
        <TeamLine game={game} side="home" />
      </div>
      {game.current_run_text ? (
        <p className="mt-2 inline-flex rounded-full bg-zinc-900 px-2 py-0.5 text-xs font-medium text-zinc-200">{game.current_run_text} run</p>
      ) : null}
      {scheduled ? null : <StatStrip game={game} />}
      {game.alerts.map((alert) => (
        <footer key={`${alert.rule_type}-${alert.expires_at}`} className="mt-3 border-t border-zinc-800/80 pt-2.5">
          <p className="text-sm font-semibold text-white">{alert.headline}</p>
          <p className="text-xs text-zinc-400">{alert.context_line}</p>
        </footer>
      ))}
    </article>
  );
}

function TeamLine({ game, side }: { game: RadarGame; side: "away" | "home" }) {
  const tricode = side === "away" ? game.away_team : game.home_team;
  const score = side === "away" ? game.away_score : game.home_score;
  const other = side === "away" ? game.home_score : game.away_score;
  const scheduled = game.game_status === 1;
  const trailing = !scheduled && score < other;
  const tone = trailing ? "text-zinc-400" : "font-semibold text-white";
  const meta = game.game_status === 3 ? null : teamMeta(side === "away" ? game.away_state : game.home_state);

  return (
    <>
      <div className="min-w-0">
        <p className={`flex items-center gap-2 whitespace-nowrap text-sm tracking-wide ${tone}`}>
          <span className="h-3.5 w-[3px] shrink-0 rounded-full" style={{ backgroundColor: teamColor(tricode) }} aria-hidden="true" />
          {tricode}
          <KalshiPrice game={game} side={side} />
        </p>
        {meta ? <TeamMetaLine meta={meta} /> : null}
      </div>
      {scheduled ? null : <p className={`text-right font-mono text-2xl tabular-nums leading-none sm:text-3xl ${tone}`}>{score}</p>}
    </>
  );
}

function KalshiPrice({ game, side }: { game: RadarGame; side: "away" | "home" }) {
  const pill = kalshiPill(
    side === "away" ? game.away_team : game.home_team,
    side === "away" ? game.kalshi_away_bid : game.kalshi_home_bid,
    side === "away" ? game.kalshi_away_ask : game.kalshi_home_ask,
  );
  if (!pill) return null;
  return <span className="rounded-full border border-zinc-700 bg-zinc-900 px-1.5 py-px font-mono text-[11px] font-medium tabular-nums text-amber-300">{pill}</span>;
}

function AlertPrice({ game, alert }: { game: RadarGame; alert: RadarGame["alerts"][number] }) {
  const away = kalshiPill(game.away_team, alert.kalshi_away_bid, alert.kalshi_away_ask);
  const home = kalshiPill(game.home_team, alert.kalshi_home_bid, alert.kalshi_home_ask);
  const text = [away, home].filter(Boolean).join(" · ");
  if (!text) return null;
  return <span className="mt-1 block font-mono text-[11px] font-medium tabular-nums">{text}</span>;
}

function TeamMetaLine({ meta }: { meta: TeamMeta }) {
  const tagClass =
    meta.tagTone === "surging" ? "text-emerald-400" : meta.tagTone === "slump" ? "text-rose-400" : meta.tagTone === "paper" ? "text-amber-300" : "";
  const roiClass = meta.roiTone === "hot" ? "text-emerald-400" : meta.roiTone === "cold" ? "text-rose-400" : "text-zinc-500";

  return (
    <p className="mt-0.5 whitespace-nowrap pl-[11px] text-[11px] leading-tight tracking-wide text-zinc-500 tabular-nums sm:text-xs">
      {meta.tag ? <span className={tagClass}>{meta.tag}</span> : null}
      {meta.tag && (meta.ats || meta.roi) ? <span> · </span> : null}
      {meta.ats ? <span>{meta.ats}</span> : null}
      {meta.roi ? <span className={roiClass}>{meta.ats ? " " : ""}{meta.roi}</span> : null}
    </p>
  );
}

function StatStrip({ game }: { game: RadarGame }) {
  return (
    <div className="mt-3 flex items-start justify-between gap-3 border-t border-zinc-800/80 pt-2.5 text-xs tabular-nums">
      <div className="min-w-0">
        <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-500">3PT</p>
        <ShootingLine tricode={game.away_team} line={game.away_3pt} />
        <ShootingLine tricode={game.home_team} line={game.home_3pt} />
      </div>
      <div className="text-right">
        <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-500">TO</p>
        <p className="text-zinc-300">
          {game.away_to} - {game.home_to}
        </p>
      </div>
    </div>
  );
}

function ShootingLine({ tricode, line }: { tricode: string; line: string }) {
  const tone = threePointTone(line);
  const color = tone === "hot" ? "text-emerald-400" : tone === "cold" ? "text-sky-300" : "text-zinc-400";
  return (
    <p className={color}>
      {tricode} {line || "—"}
    </p>
  );
}
