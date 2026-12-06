import {
  injuryFlag,
  movementLine,
  restPills,
  sideRestEdge,
  type InjuryFlag,
  type MovementLine,
  type RestPill,
} from "@/lib/nbaMatchup";
import {
  fairAmerican,
  formatCents,
  formatDelta,
  formatPercent,
  kalshiState,
  sideQuotes,
  type KalshiState,
  type SideQuote,
} from "@/lib/nbaMarket";
import type { SlateGame, SlateTeam } from "@/lib/nbaSlate";

function tipTime(value: string, timeZone: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("en-US", {
    timeZone,
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(parsed);
}

/** Record and last five. Rest is shown as pills when the schedule context is present, else inline. */
function formLine(team: SlateTeam, inlineRest: boolean): string {
  if (!team.form_available || team.wins == null || team.losses == null) return "Record unavailable";
  if (team.games_counted === 0) return "No prior games";
  const recent = team.last_five.length ? ` · ${team.last_five.join(" ")}` : "";
  const rest = !inlineRest ? "" : team.back_to_back ? " · B2B" : team.rest_days == null ? "" : ` · ${team.rest_days}d`;
  return `${team.wins}-${team.losses}${recent}${rest}`;
}

const PILL = "rounded-full px-1.5 py-0.5 text-[11px] font-medium tabular-nums ring-1";

function pillTone(pill: RestPill): string {
  if (pill.kind === "rest") return "bg-emerald-50 text-emerald-700 ring-emerald-200";
  return pill.label === "B2B" ? "bg-rose-50 text-rose-700 ring-rose-200" : "bg-amber-50 text-amber-700 ring-amber-200";
}

function Pills({ side, rest, injury }: { side: "away" | "home"; rest: RestPill[]; injury: InjuryFlag | null }) {
  if (rest.length === 0 && !injury) return null;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1">
      {rest.length > 0 ? (
        <span className="contents" data-testid={`rest-${side}`}>
          {rest.map((pill) => (
            <span key={pill.label} className={`${PILL} ${pillTone(pill)}`}>
              {pill.label}
            </span>
          ))}
        </span>
      ) : null}
      {injury ? (
        <span
          className={`${PILL} ${injury.hasOut ? "bg-rose-50 text-rose-700 ring-rose-200" : "bg-amber-50 text-amber-700 ring-amber-200"}`}
          data-testid={`injury-${side}`}
          title={injury.names.length ? `Notable: ${injury.names.join(", ")}` : undefined}
        >
          {injury.counts}
          {injury.names.length ? <span className="ml-1 font-normal">{injury.names.join(", ")}</span> : null}
        </span>
      ) : null}
    </div>
  );
}

const STATE_LABEL: Record<KalshiState, string> = {
  executable: "Executable Kalshi book · pregame window",
  partial: "Incomplete Kalshi book · one side missing · not executable",
  no_book: "No executable Kalshi book",
  outside_window: "Outside window · manual snapshot · not an in-window comparison",
  none: "No market",
};

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "final"
      ? "bg-stone-100 text-stone-600"
      : status === "live" || status === "in_progress"
        ? "bg-red-50 text-red-700"
        : "bg-sky-50 text-sky-700";
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${tone}`} data-testid="game-status">
      {status.replace("_", " ")}
    </span>
  );
}

function QuoteRow({
  quote,
  team,
  state,
  rest,
  injury,
  movement,
  inlineRest,
}: {
  quote: SideQuote;
  team: SlateTeam;
  state: KalshiState;
  rest: RestPill[];
  injury: InjuryFlag | null;
  movement: MovementLine | null;
  inlineRest: boolean;
}) {
  const muted = quote.snapshot || state !== "executable";
  return (
    <div className="grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.8fr)] items-center gap-2 py-2">
      <div className="min-w-0">
        <p className="truncate text-sm font-semibold">
          {quote.tricode} <span className="font-normal text-stone-500">{quote.name}</span>
        </p>
        <p className="truncate text-xs tabular-nums text-stone-500">{formLine(team, inlineRest)}</p>
        <Pills side={quote.side} rest={rest} injury={injury} />
      </div>
      <div className={`tabular-nums ${quote.snapshot ? "text-stone-400" : ""}`} data-testid={`consensus-${quote.side}`}>
        <p className="text-sm font-medium">{formatPercent(quote.consensus)}</p>
        <p className="text-xs text-stone-500">{quote.consensus ? `fair ${fairAmerican(quote.consensus)}` : "—"}</p>
        {movement ? (
          <p
            className="whitespace-nowrap text-[11px] text-stone-400"
            data-testid="movement"
            data-direction={movement.direction}
            title="Home consensus, first stored observation to latest"
          >
            {movement.text}{" "}
            <span className={movement.direction === "up" ? "text-emerald-600/70" : "text-rose-500/70"} aria-hidden="true">
              {movement.direction === "up" ? "▲" : "▼"}
            </span>
          </p>
        ) : null}
      </div>
      <div data-testid={`ask-${quote.side}`}>
        <span
          className={`inline-block rounded-md px-2 py-0.5 text-sm tabular-nums ${
            state === "executable" && quote.ask
              ? "bg-emerald-50 font-medium text-emerald-800 ring-1 ring-emerald-200"
              : muted
                ? "text-stone-400"
                : ""
          }`}
        >
          {formatCents(quote.ask)}
        </span>
      </div>
      <div
        className={`text-sm tabular-nums ${quote.highlight ? "font-semibold text-amber-800" : "text-stone-500"}`}
        data-testid={`delta-${quote.side}`}
        data-highlight={quote.highlight}
      >
        {quote.highlight ? (
          <span className="rounded-md bg-amber-50 px-2 py-0.5 ring-1 ring-amber-200">{formatDelta(quote.delta)}</span>
        ) : (
          formatDelta(quote.delta)
        )}
      </div>
    </div>
  );
}

export function GameCard({ game, timeZone }: { game: SlateGame; timeZone: string }) {
  const state = kalshiState(game);
  const [away, home] = sideQuotes(game);
  const summary = game.matchup_summary;
  const schedule = summary?.schedule ?? null;
  const movement = movementLine(summary?.line_movement);
  const inlineRest = schedule == null;
  const score =
    game.home_score != null && game.away_score != null ? (
      <span className="ml-2 tabular-nums text-stone-500">
        {game.away_score}-{game.home_score}
      </span>
    ) : null;
  return (
    <a
      href={`/games/${game.official_game_id}`}
      className="block rounded-xl border border-stone-200 bg-white p-4 shadow-sm transition hover:border-stone-400 hover:shadow"
    >
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm tabular-nums text-stone-500">
          {tipTime(game.tipoff, timeZone)}
          {game.season_type && game.season_type !== "Regular Season" ? ` · ${game.season_type}` : ""}
        </p>
        <StatusBadge status={game.status} />
      </div>
      <h3 className="mt-1 text-lg font-semibold">
        {game.away.name} @ {game.home.name}
        {score}
      </h3>
      <div className="mt-3 divide-y divide-stone-100 border-t border-stone-100">
        <div className="grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.8fr)] gap-2 pt-2 text-[11px] font-medium uppercase tracking-wide text-stone-400">
          <span>Team</span>
          <span>Sportsbook consensus</span>
          <span>Kalshi executable ask</span>
          <span title="Kalshi ask minus consensus, in percentage points">Edge Δ</span>
        </div>
        <QuoteRow
          quote={away}
          team={game.away}
          state={state}
          rest={restPills(schedule?.away, sideRestEdge(schedule, "away"))}
          injury={injuryFlag(summary?.injury_summary?.away)}
          movement={null}
          inlineRest={inlineRest}
        />
        <QuoteRow
          quote={home}
          team={game.home}
          state={state}
          rest={restPills(schedule?.home, sideRestEdge(schedule, "home"))}
          injury={injuryFlag(summary?.injury_summary?.home)}
          movement={movement}
          inlineRest={inlineRest}
        />
      </div>
      <p
        className={`mt-2 text-xs ${state === "executable" ? "text-emerald-700" : "text-stone-500"}`}
        data-freshness={game.market.freshness}
        data-testid="kalshi-state"
      >
        {STATE_LABEL[state]}
      </p>
      {game.market.freshness === "in_window" && game.market.book_count > 0 ? (
        <p className="text-xs tabular-nums text-stone-400">{game.market.book_count} books in consensus</p>
      ) : null}
    </a>
  );
}
