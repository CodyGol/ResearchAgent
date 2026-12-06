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
  observationAge,
  preWindowComparison,
  preWindowLabel,
  preWindowNote,
  sideQuotes,
  type KalshiState,
  type PreWindowComparison,
  type SideQuote,
} from "@/lib/nbaMarket";
import type { SlateGame, SlateTeam } from "@/lib/nbaSlate";
import { useNow } from "@/lib/useNow";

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
  if (pill.kind === "rest") return "bg-emerald-400/10 text-emerald-300 ring-emerald-400/30";
  return pill.label === "B2B" ? "bg-rose-400/10 text-rose-300 ring-rose-400/30" : "bg-amber-400/10 text-amber-300 ring-amber-400/30";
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
          className={`${PILL} ${injury.hasOut ? "bg-rose-400/10 text-rose-300 ring-rose-400/30" : "bg-amber-400/10 text-amber-300 ring-amber-400/30"}`}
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
      ? "bg-white/5 text-ink-3"
      : status === "live" || status === "in_progress"
        ? "bg-rose-400/10 text-rose-300"
        : "bg-sky-400/10 text-sky-300";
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
  pre,
  now,
}: {
  quote: SideQuote;
  team: SlateTeam;
  state: KalshiState;
  /** Set when the ask is a stored pre-window observation. */
  pre: PreWindowComparison | null;
  now: number;
  rest: RestPill[];
  injury: InjuryFlag | null;
  movement: MovementLine | null;
  inlineRest: boolean;
}) {
  const muted = quote.snapshot || state !== "executable";
  return (
    <div className="grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.8fr)] items-center gap-2 py-3">
      <div className="min-w-0">
        <p className="truncate text-base font-semibold">
          {quote.tricode} <span className="text-sm font-normal text-ink-3">{quote.name}</span>
        </p>
        <p className="truncate text-xs tabular-nums text-ink-3">{formLine(team, inlineRest)}</p>
        <Pills side={quote.side} rest={rest} injury={injury} />
      </div>
      <div className={`tabular-nums ${quote.snapshot ? "text-ink-4" : ""}`} data-testid={`consensus-${quote.side}`}>
        <p className="text-base font-semibold">{formatPercent(quote.consensus)}</p>
        <p className="text-xs text-ink-3">{quote.consensus ? `fair ${fairAmerican(quote.consensus)}` : "—"}</p>
        {movement ? (
          <p
            className="whitespace-nowrap text-[11px] text-ink-4"
            data-testid="movement"
            data-direction={movement.direction}
            title="Home consensus, first stored observation to latest"
          >
            {movement.text}{" "}
            <span className={movement.direction === "up" ? "text-emerald-400" : "text-rose-400"} aria-hidden="true">
              {movement.direction === "up" ? "▲" : "▼"}
            </span>
          </p>
        ) : null}
      </div>
      <div data-testid={`ask-${quote.side}`} data-pre-window={pre != null && quote.ask != null}>
        <span
          className={`inline-block rounded-md px-2 py-0.5 text-base tabular-nums ${
            state === "executable" && quote.ask
              ? "bg-emerald-400/10 font-medium text-emerald-300 ring-1 ring-emerald-400/30"
              : muted
                ? "text-ink-4"
                : ""
          }`}
        >
          {formatCents(quote.ask)}
        </span>
        {pre != null && quote.ask != null ? (
          <p className="px-2 text-[11px] text-ink-4" data-testid={`ask-age-${quote.side}`} title={pre.kalshiAt ?? undefined}>
            {observationAge(pre.kalshiAt, now) ?? "time unknown"}
          </p>
        ) : null}
      </div>
      <div
        className={`text-sm tabular-nums ${quote.highlight ? "font-semibold text-amber-300" : quote.historicalDelta != null ? "text-ink-4" : "text-ink-3"}`}
        data-testid={`delta-${quote.side}`}
        data-highlight={quote.highlight}
        data-historical={quote.historicalDelta != null}
        title={quote.historicalDelta != null ? "Historical comparison of a pre-window observation" : undefined}
      >
        {quote.highlight ? (
          <span className="rounded-md bg-amber-400/10 px-2 py-0.5 ring-1 ring-amber-400/30">{formatDelta(quote.delta)}</span>
        ) : quote.historicalDelta != null ? (
          formatDelta(quote.historicalDelta)
        ) : (
          formatDelta(quote.delta)
        )}
      </div>
    </div>
  );
}

export function GameCard({ game, timeZone, now: pinnedNow }: { game: SlateGame; timeZone: string; now?: number }) {
  const now = useNow(pinnedNow);
  const state = kalshiState(game);
  const pre = preWindowComparison(game.market);
  const [away, home] = sideQuotes(game);
  const summary = game.matchup_summary;
  const schedule = summary?.schedule ?? null;
  const movement = movementLine(summary?.line_movement);
  const inlineRest = schedule == null;
  const score =
    game.home_score != null && game.away_score != null ? (
      <span className="ml-2 tabular-nums text-ink-2">
        {game.away_score}-{game.home_score}
      </span>
    ) : null;
  return (
    <a
      href={`/games/${game.official_game_id}`}
      className="group block rounded-2xl border border-line bg-surface p-5 shadow-[0_1px_0_0_rgb(255_255_255/0.03)_inset] transition hover:border-ink-4/50 hover:bg-surface-2 focus-visible:border-accent"
    >
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium tabular-nums text-ink-2">
          {tipTime(game.tipoff, timeZone)}
          {game.season_type && game.season_type !== "Regular Season" ? ` · ${game.season_type}` : ""}
        </p>
        <StatusBadge status={game.status} />
      </div>
      <h3 className="mt-1 text-xl font-semibold tracking-tight">
        {game.away.name} @ {game.home.name}
        {score}
      </h3>
      <div className="mt-4 divide-y divide-line/60 border-t border-line/60">
        <div className="grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.8fr)] gap-2 pt-3 text-[11px] font-medium uppercase tracking-wider text-ink-4">
          <span>Team</span>
          <span>Sportsbook consensus</span>
          <span>{state === "executable" ? "Kalshi executable ask" : "Kalshi ask"}</span>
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
          pre={pre}
          now={now}
        />
        <QuoteRow
          quote={home}
          team={game.home}
          state={state}
          rest={restPills(schedule?.home, sideRestEdge(schedule, "home"))}
          injury={injuryFlag(summary?.injury_summary?.home)}
          movement={movement}
          inlineRest={inlineRest}
          pre={pre}
          now={now}
        />
      </div>
      <p
        className={`mt-3 flex items-center gap-2 text-xs ${state === "executable" ? "text-emerald-300" : "text-ink-3"}`}
        data-freshness={game.market.freshness}
        data-testid="kalshi-state"
      >
        <span
          aria-hidden="true"
          className={`h-1.5 w-1.5 rounded-full ${state === "executable" ? "bg-emerald-400" : "bg-ink-4"}`}
        />
        {STATE_LABEL[state]}
      </p>
      {pre != null ? (
        <p className="mt-0.5 flex items-center gap-2 pl-3.5 text-xs text-ink-4" data-basis={pre.basis} data-testid="pre-window-note">
          <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-medium text-ink-3 ring-1 ring-line">
            {preWindowLabel(pre)}
          </span>
          {preWindowNote(pre, now)}
        </p>
      ) : null}
      {game.market.freshness === "in_window" && game.market.book_count > 0 ? (
        <p className="mt-0.5 pl-3.5 text-xs tabular-nums text-ink-4">{game.market.book_count} books in consensus</p>
      ) : null}
    </a>
  );
}
