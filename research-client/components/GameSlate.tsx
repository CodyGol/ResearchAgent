"use client";

import { useMemo, useState } from "react";
import type { NbaSlate, SlateGame, SlateTeam } from "@/lib/nbaSlate";

function clock(value: string, timeZone: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("en-US", {
    timeZone,
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(parsed);
}

function formLine(team: SlateTeam): string {
  if (!team.form_available || team.wins == null || team.losses == null) return "Record unavailable";
  if (team.games_counted === 0) return "No prior games";
  const recent = team.last_five.length ? ` · ${team.last_five.join(" ")}` : "";
  const rest = team.back_to_back ? " · B2B" : team.rest_days == null ? "" : ` · ${team.rest_days}d`;
  return `${team.wins}-${team.losses}${recent}${rest}`;
}

export interface RefreshSummary {
  ok: boolean;
  finals_added?: number;
  games_priced?: number;
  odds_credits_used?: number;
  credits_remaining?: number | null;
  last_refreshed_at?: string | null;
  warnings?: string[];
  errors?: string[];
}

function marketLine(game: SlateGame): string {
  const market = game.market;
  if (market.freshness === "in_window" && market.consensus_home && market.consensus_away) {
    return `Consensus ${market.consensus_home} / ${market.consensus_away} · ${market.book_count} books · pregame window`;
  }
  if (market.freshness === "outside_window") {
    if (market.latest_home && market.latest_away) {
      return `Latest observed ${market.latest_home} / ${market.latest_away} · outside window · manual snapshot`;
    }
    return "Outside window";
  }
  return "No market";
}

function kalshiLine(game: SlateGame): string | null {
  const market = game.market;
  if (market.freshness === "outside_window") {
    if (!market.latest_kalshi_home_ask && !market.latest_kalshi_away_ask) return null;
    return `Latest Kalshi home ${market.latest_kalshi_home_ask ?? "—"} · away ${market.latest_kalshi_away_ask ?? "—"} · outside window`;
  }
  if (market.freshness !== "in_window") return null;
  if (!market.kalshi_home_ask && !market.kalshi_away_ask) return null;
  return `Kalshi home ${market.kalshi_home_ask ?? "—"} · away ${market.kalshi_away_ask ?? "—"}`;
}

function RefreshPanel({ refresh }: { refresh?: () => Promise<RefreshSummary> }) {
  const [phase, setPhase] = useState<"idle" | "confirm" | "running" | "done">("idle");
  const [summary, setSummary] = useState<RefreshSummary | null>(null);
  const [fault, setFault] = useState<string | null>(null);
  return (
    <div className="mt-3">
      <button
        type="button"
        className="rounded-full bg-stone-900 px-3 py-1 text-sm text-white disabled:opacity-60"
        disabled={phase === "running"}
        onClick={() => {
          setFault(null);
          setPhase("confirm");
        }}
      >
        Refresh slate
      </button>
      {phase === "confirm" ? (
        <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm" data-testid="refresh-confirm">
          <p>Uses 1 Odds API credit</p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              className="rounded-full bg-stone-900 px-3 py-1 text-sm text-white"
              onClick={() => {
                const run = refresh ?? postRefresh;
                setPhase("running");
                run()
                  .then((body) => {
                    setSummary(body);
                    setPhase("done");
                  })
                  .catch(() => {
                    setFault("Refresh failed before a summary was returned.");
                    setPhase("done");
                  });
              }}
            >
              Use 1 credit
            </button>
            <button type="button" className="rounded-full bg-white px-3 py-1 text-sm" onClick={() => setPhase("idle")}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {phase === "running" ? <p className="mt-2 text-sm">Refreshing slate…</p> : null}
      {summary ? (
        <p className="mt-2 text-sm" data-testid="refresh-summary">
          Refreshed {summary.last_refreshed_at ?? "—"}. Finals added {summary.finals_added ?? 0}. Games priced{" "}
          {summary.games_priced ?? 0}. Odds credits used {summary.odds_credits_used ?? 0}. Credits remaining{" "}
          {summary.credits_remaining ?? "—"}.
          {summary.errors?.length ? ` ${summary.errors.join(" ")}` : ""}
        </p>
      ) : null}
      {fault ? <p className="mt-2 text-sm">{fault}</p> : null}
    </div>
  );
}

export function GameSlate({
  slate,
  timeZone,
  refresh,
}: {
  slate: NbaSlate;
  timeZone: string;
  refresh?: () => Promise<RefreshSummary>;
}) {
  const [filter, setFilter] = useState<"upcoming" | "completed">("upcoming");
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();
  const visible = useMemo(
    () =>
      slate.games.filter((game) => {
        const upcoming = game.status !== "final";
        if (filter === "upcoming" && !upcoming) return false;
        if (filter === "completed" && game.status !== "final") return false;
        if (!needle) return true;
        const names = `${game.away.name} ${game.home.name} ${game.away.tricode} ${game.home.tricode}`.toLowerCase();
        return names.includes(needle);
      }),
    [slate.games, filter, needle],
  );
  const dates = [...new Set(visible.map((game) => game.league_date))];

  return (
    <div className="mx-auto max-w-3xl px-4 py-8" data-testid="game-slate">
      <header className="mb-6">
        <h1 className="text-3xl font-semibold">NBA games</h1>
        <p className="mt-2 text-sm text-stone-600">
          Schedule retrieved {slate.schedule.retrieved_at ?? "—"}. Coverage {slate.schedule.coverage_start ?? "—"} through{" "}
          {slate.schedule.coverage_end ?? "—"}.
        </p>
        <p className="mt-1 text-sm text-stone-500">{slate.schedule.limitation}</p>
        {slate.schedule.games_omitted > 0 ? (
          <p className="mt-1 text-sm text-stone-500">
            {slate.schedule.games_omitted} source rows were omitted because a team or game id was missing.
          </p>
        ) : null}
        {slate.refresh_enabled === true ? <RefreshPanel refresh={refresh} /> : null}
      </header>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={`rounded-full px-3 py-1 text-sm ${filter === "upcoming" ? "bg-stone-900 text-white" : "bg-white"}`}
          onClick={() => setFilter("upcoming")}
        >
          Upcoming
        </button>
        <button
          type="button"
          className={`rounded-full px-3 py-1 text-sm ${filter === "completed" ? "bg-stone-900 text-white" : "bg-white"}`}
          onClick={() => setFilter("completed")}
        >
          Completed
        </button>
        <input
          type="search"
          aria-label="Search teams"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search teams"
          className="min-w-40 flex-1 rounded-full border border-stone-300 bg-white px-3 py-1 text-sm"
        />
      </div>
      {visible.length === 0 ? <p className="text-sm text-stone-500">No games match this view.</p> : null}
      {dates.map((date) => (
        <section key={date} className="mb-6">
          <h2 className="mb-2 text-sm font-medium text-stone-500">League date {date}</h2>
          <ul className="space-y-2">
            {visible
              .filter((game) => game.league_date === date)
              .map((game) => (
                <li key={game.official_game_id}>
                  <a
                    href={`/games/${game.official_game_id}`}
                    className="block rounded-lg border border-stone-200 bg-white p-3 hover:border-stone-400"
                  >
                    <p className="text-sm text-stone-500">{clock(game.tipoff, timeZone)} · {game.status}</p>
                    <p className="mt-1 text-lg font-medium">
                      {game.away.name} at {game.home.name}
                      {game.home_score != null && game.away_score != null ? ` · ${game.away_score}-${game.home_score}` : ""}
                    </p>
                    {game.season_type && game.season_type !== "Regular Season" ? (
                      <p className="text-xs uppercase tracking-wide text-stone-400">{game.season_type}</p>
                    ) : null}
                    <p className="mt-1 text-sm">{game.away.tricode} {formLine(game.away)}</p>
                    <p className="text-sm">{game.home.tricode} {formLine(game.home)}</p>
                    <p className="mt-2 text-sm" data-freshness={game.market.freshness}>{marketLine(game)}</p>
                    {kalshiLine(game) ? <p className="text-sm">{kalshiLine(game)}</p> : null}
                    {game.market.observed_at ? (
                      <p className="text-xs text-stone-400">Market observation {game.market.observed_at}</p>
                    ) : null}
                  </a>
                </li>
              ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

async function postRefresh(): Promise<RefreshSummary> {
  const response = await fetch("/api/nba/refresh", { method: "POST" });
  const body: unknown = await response.json();
  if (!body || typeof body !== "object") throw new Error("Refresh did not return a summary.");
  return body as RefreshSummary;
}
