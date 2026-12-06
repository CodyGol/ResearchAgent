import Link from "next/link";
import type { Moneyline, MovementPoint, NbaGameView, RecentGame, TeamSide } from "@/lib/nbaGame";
import { MatchupSnapshotSection } from "@/components/MatchupSnapshot";
import { useNow } from "@/lib/useNow";
import {
  formatCents,
  formatDelta,
  formatPercent,
  formatShortDate,
  observationAge,
  orderKalshi,
  pairDelta,
  preWindowComparison,
  preWindowLabel,
  preWindowNote,
  slateDate,
} from "@/lib/nbaMarket";

function american(value: number | null | undefined): string {
  if (value == null) return "—";
  return value > 0 ? `+${value}` : String(value);
}

function clock(value: string | null | undefined, timeZone: string): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("en-US", {
    timeZone,
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(parsed);
}

function record(team: TeamSide): string {
  if (team.form_available === false || team.record == null) return "Record unavailable";
  if (team.games_counted === 0) return "No prior games";
  return `${team.record.wins}-${team.record.losses}`;
}

function rest(team: TeamSide): string {
  if (team.form_available === false) return "Unavailable";
  if (team.rest_days == null) return "No prior game in this season";
  const days = `${team.rest_days} day${team.rest_days === 1 ? "" : "s"}`;
  if (team.back_to_back) return `${days} · back-to-back`;
  return days;
}

function games(items: RecentGame[], empty: string) {
  if (items.length === 0) return <p className="text-sm text-ink-3">{empty}</p>;
  return (
    <ul className="space-y-1 text-sm">
      {items.map((game) => (
        <li key={`${game.league_date}-${game.opponent_name}-${game.location}`}>
          {game.result} {game.points_scored}-{game.points_allowed} {game.location} vs {game.opponent_name}
          <span className="text-ink-3"> · {game.league_date}</span>
        </li>
      ))}
    </ul>
  );
}

function TeamCard({ team }: { team: TeamSide }) {
  return (
    <section className="rounded-xl border border-line bg-surface-2 p-4" data-testid={`team-${team.team_id}`}>
      <h3 className="text-lg font-semibold">{team.name}</h3>
      <p className="mt-1 text-3xl font-semibold tabular-nums">{record(team)}</p>
      <p className="text-sm text-ink-2">
        {team.games_counted == null
          ? "Season form was not calculated"
          : `Season ${team.season_start_year} · ${team.games_counted} games before tipoff`}
      </p>
      {team.record == null ? (
        <p className="mt-3 text-sm text-ink-3">Season form is unavailable.</p>
      ) : (
      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
        <div>
          <dt className="text-xs uppercase tracking-wider text-ink-4">Last five</dt>
          <dd>{team.last_five.length ? team.last_five.join(" ") : "—"}</dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wider text-ink-4">Last ten</dt>
          <dd>{team.last_ten.length ? team.last_ten.map((game) => game.result).join(" ") : "—"}</dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wider text-ink-4">Home</dt>
          <dd>{team.record.home_wins}-{team.record.home_losses}</dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wider text-ink-4">Away</dt>
          <dd>{team.record.away_wins}-{team.record.away_losses}</dd>
        </div>
      </dl>
      )}
      <p className="mt-3 text-sm">Rest: {rest(team)}</p>
    </section>
  );
}

function quoteRow(book: Moneyline) {
  return (
    <tr key={`${book.bookmaker}-${book.observed_at}`} data-included={book.included_in_consensus} className="border-t border-line/60">
      <td className="py-2 pr-3 font-medium">{book.bookmaker}</td>
      <td className="py-2 pr-3 tabular-nums">{american(book.home_american)}</td>
      <td className="py-2 pr-3 tabular-nums">{american(book.away_american)}</td>
      <td className="py-2 pr-3">{book.window}</td>
      <td className="py-2 text-ink-3">{book.bookmaker_updated_at ?? "—"}</td>
    </tr>
  );
}

function latestOutside(view: NbaGameView): Moneyline[] {
  const priced = view.markets.moneylines.filter(
    (book) => book.window !== "inside" && book.home_american != null && book.away_american != null,
  );
  if (priced.length === 0) return [];
  const newestOutside = [...priced].sort((a, b) => a.observed_at.localeCompare(b.observed_at)).at(-1)?.observed_at;
  const newestAny = [...view.markets.moneylines]
    .filter((book) => book.home_american != null)
    .sort((a, b) => a.observed_at.localeCompare(b.observed_at))
    .at(-1)?.observed_at;
  if (view.markets.moneylines.some((book) => book.included_in_consensus) && newestOutside !== newestAny) return [];
  return priced.filter((book) => book.observed_at === newestOutside);
}

function movementLabel(point: MovementPoint): string {
  if (point.classification === "in_window") return "In window";
  if (point.classification === "outside_window") return "Outside window";
  if (point.classification === "in_window_invalid") return "In window, invalid";
  return point.classification;
}

export function GameDetail({ view, timeZone, now }: { view: NbaGameView; timeZone: string; now?: number }) {
  const clockNow = useNow(now);
  const pre = view.market ? preWindowComparison(view.market) : null;
  const included = view.markets.moneylines.filter((book) => book.included_in_consensus);
  const latest = latestOutside(view);
  const kalshi = orderKalshi(view.kalshi);
  const consensus = view.markets.consensus;
  return (
    <article className="mx-auto max-w-5xl space-y-6 px-4 py-8" data-testid="game-detail">
      <header className="rounded-2xl border border-line bg-surface p-5 sm:p-7">
        <Link
          href={`/?date=${slateDate(view.game)}`}
          className="mb-4 inline-block text-sm text-ink-3 hover:text-ink"
        >
          ← {formatShortDate(slateDate(view.game))} slate
        </Link>
        <p className="text-xs uppercase tracking-wider text-ink-4">Official game {view.game.official_game_id}</p>
        <h1 className="mt-1 text-3xl font-semibold tracking-tight sm:text-4xl">
          {view.game.away_name} at {view.game.home_name}
        </h1>
        <p className="mt-3 text-lg font-medium capitalize tabular-nums text-ink-2">
          {view.game.status}
          {view.game.home_score != null && view.game.away_score != null
            ? ` · ${view.game.away_score}-${view.game.home_score}`
            : ""}
        </p>
        <div className="mt-4 flex flex-wrap gap-x-6 gap-y-1 border-t border-line/60 pt-4 text-sm tabular-nums text-ink-2">
          <p>League date {view.game.league_date}</p>
          <p>Local tipoff {clock(view.game.tipoff, timeZone)}</p>
          <p className="text-ink-4">UTC {view.game.tipoff}</p>
        </div>
      </header>

      <MatchupSnapshotSection
        snapshot={view.matchup_snapshot}
        away={{ tricode: view.teams.away.tricode, name: view.game.away_name }}
        home={{ tricode: view.teams.home.tricode, name: view.game.home_name }}
      />

      <section className="rounded-2xl border border-line bg-surface p-5 sm:p-6">
        <h2 className="mb-4 text-xl font-semibold">Basketball matchup</h2>
        <div className="grid gap-4 md:grid-cols-2">
          <TeamCard team={view.teams.away} />
          <TeamCard team={view.teams.home} />
        </div>
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <div>
            <h3 className="mb-2 font-medium">Recent results · {view.teams.away.tricode}</h3>
            {games(view.history.away_recent, "No completed games before tipoff.")}
          </div>
          <div>
            <h3 className="mb-2 font-medium">Recent results · {view.teams.home.tricode}</h3>
            {games(view.history.home_recent, "No completed games before tipoff.")}
          </div>
        </div>
      </section>

      <section className="rounded-2xl border border-line bg-surface p-5 sm:p-6" data-testid="market-comparison">
        <h2 className="text-xl font-semibold">Market comparison</h2>
        <p className="mt-1 text-sm text-ink-2">Moneyline observations included in the consensus.</p>
        {included.length === 0 ? (
          <p className="mt-3 rounded-xl border border-amber-400/25 bg-amber-400/10 text-amber-100 p-3 text-sm" data-testid="markets-missing">
            {consensus.reason ?? "No in-window moneyline is stored."}
          </p>
        ) : (
          <table className="mt-4 w-full text-left text-sm">
            <thead className="text-xs uppercase tracking-wider text-ink-4">
              <tr>
                <th className="py-2 pr-3 font-medium">Book</th>
                <th className="py-2 pr-3 font-medium">Home</th>
                <th className="py-2 pr-3 font-medium">Away</th>
                <th className="py-2 pr-3 font-medium">Window</th>
                <th className="py-2 font-medium">Source time</th>
              </tr>
            </thead>
            <tbody>{included.map(quoteRow)}</tbody>
          </table>
        )}
        <dl className="mt-5 grid gap-x-6 gap-y-4 text-sm md:grid-cols-2">
          <div>
            <dt className="text-xs uppercase tracking-wider text-ink-4">Best home price</dt>
            <dd>{view.markets.best_home ? `${american(view.markets.best_home.american)} · ${view.markets.best_home.bookmaker}` : "—"}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-ink-4">Best away price</dt>
            <dd>{view.markets.best_away ? `${american(view.markets.best_away.american)} · ${view.markets.best_away.bookmaker}` : "—"}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-ink-4">Sportsbook consensus</dt>
            <dd data-testid="consensus" className="tabular-nums">
              {consensus.available
                ? `Home ${consensus.home_probability} · Away ${consensus.away_probability}`
                : consensus.reason}
            </dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-ink-4">Contributing books</dt>
            <dd>{consensus.book_count ? `${consensus.book_count}: ${consensus.bookmakers.join(", ")}` : "None"}</dd>
          </div>
        </dl>
        <p className="mt-3 text-sm text-ink-2">{consensus.method}</p>
        {consensus.observed_at ? <p className="text-sm text-ink-3">Consensus collected {consensus.observed_at}</p> : null}
        {latest.length > 0 ? (
          <div className="mt-4 rounded-xl border border-amber-400/25 bg-amber-400/10 text-amber-100 p-3 text-sm" data-testid="latest-market">
            <p className="font-medium">Latest observed market</p>
            <p>outside window · manual snapshot · not an in-window comparison</p>
            <ul className="mt-2 space-y-1">
              {latest.map((book) => (
                <li key={`${book.bookmaker}-${book.observed_at}`}>
                  {book.bookmaker} {american(book.home_american)} / {american(book.away_american)}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <p className="mt-3 rounded-xl border border-line bg-surface-2 p-3 text-sm text-ink-2" data-testid="spreads">
          Spreads: {view.markets.spreads.available ? "stored" : view.markets.spreads.reason}
        </p>
      </section>

      <section className="rounded-2xl border border-line bg-surface p-5 sm:p-6" data-testid="kalshi">
        <h2 className="text-xl font-semibold">Kalshi</h2>
        {pre != null && view.market ? (
          <div className="mt-3 rounded-xl border border-line bg-surface-2 p-3 text-sm" data-basis={pre.basis} data-testid="pre-window">
            <p className="flex flex-wrap items-center gap-2 text-ink-3">
              <span className="rounded-full bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-3 ring-1 ring-line">
                {preWindowLabel(pre)}
              </span>
              {preWindowNote(pre, clockNow)}
            </p>
            <table className="mt-2 w-full text-left tabular-nums text-ink-3">
              <thead>
                <tr className="text-xs uppercase tracking-wider text-ink-4">
                  <th className="font-medium">Team</th>
                  <th className="font-medium">Consensus</th>
                  <th className="font-medium">Kalshi ask</th>
                  <th className="font-medium">Edge Δ</th>
                </tr>
              </thead>
              <tbody>
                {(
                  [
                    ["away", view.game.away_name, view.market.latest_away, view.market.latest_kalshi_away_ask],
                    ["home", view.game.home_name, view.market.latest_home, view.market.latest_kalshi_home_ask],
                  ] as const
                ).map(([side, name, consensusValue, askValue]) => (
                  <tr key={side}>
                    <td className="py-0.5 pr-3">{name}</td>
                    <td data-testid={`pre-window-consensus-${side}`}>{formatPercent(consensusValue)}</td>
                    <td data-testid={`pre-window-ask-${side}`}>{formatCents(askValue)}</td>
                    <td className="text-ink-4" data-testid={`pre-window-delta-${side}`}>
                      {formatDelta(pre.basis === "comparable" ? pairDelta(askValue, consensusValue) : null)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-ink-4">
              Stored before the window opened. Not a live or closing price, and not an executable comparison.
            </p>
          </div>
        ) : null}
        {view.kalshi.length === 0 ? (
          <p className="mt-2 text-sm text-ink-3">No Kalshi order book is stored for this game.</p>
        ) : (
          <ul className="mt-3 space-y-3 tabular-nums">
            {kalshi.map((contract) => (
              <li
                key={`${contract.ticker}-${contract.observed_at}`}
                data-executable={contract.executable}
                className={`rounded-xl border p-3 text-sm ${
                  contract.executable ? "border-emerald-400/40 bg-emerald-400/5" : "border-line bg-surface-2 text-ink-2"
                }`}
              >
                <p className="font-medium">
                  {contract.ticker ?? "Unmatched contract"} · {contract.window} · {contract.status}
                  {contract.yes_team_id ? ` · YES ${contract.yes_team_id.toUpperCase()}` : ""}
                  {contract.executable ? (
                    <span className="ml-2 rounded-full bg-emerald-600 px-2 py-0.5 text-xs font-medium text-white">Executable</span>
                  ) : (
                    <span className="ml-2 rounded-full bg-white/10 px-2 py-0.5 text-xs font-medium text-ink-2">
                      Not executable
                    </span>
                  )}
                </p>
                {contract.window !== "inside" && contract.yes_ask ? (
                  <p data-testid="contract-age">
                    Latest observed book · outside window · observed {observationAge(contract.observed_at, clockNow) ?? "at an unknown time"} ·
                    manual snapshot. Not an in-window comparison.
                  </p>
                ) : null}
                <p>YES bid {contract.yes_bid ?? "—"} / ask {contract.yes_ask ?? "—"} · size {contract.yes_ask_size ?? "—"}</p>
                <p>NO bid {contract.no_bid ?? "—"} / ask {contract.no_ask ?? "—"} · size {contract.no_ask_size ?? "—"}</p>
                <p>Last trade {contract.last_trade_yes ?? "—"} at {contract.last_trade_at ?? "—"}</p>
                <p className="text-ink-3">Collected {contract.observed_at}. The last trade is not an executable price.</p>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-2xl border border-indigo-400/25 bg-indigo-400/10 p-5 sm:p-6" data-testid="model-reference">
        <h2 className="text-xl font-semibold">Model reference</h2>
        <p className="mt-1 text-sm">{view.model.label}</p>
        {view.model.available ? (
          <p className="mt-2 tabular-nums">
            {view.model.version} home {view.model.home_probability} · away {view.model.away_probability}
          </p>
        ) : (
          <p className="mt-2 text-sm">No model estimate is stored.</p>
        )}
        <p className="text-sm text-ink-2">Generated {view.model.generated_at ?? "—"} · {view.model.window ?? "no window"}</p>
      </section>

      <section className="rounded-2xl border border-line bg-surface p-5 sm:p-6" data-testid="movement">
        <h2 className="text-xl font-semibold">Market movement</h2>
        <p className="mt-1 text-sm text-ink-2">Stored observations in collection order. Each row is marked in window or outside window.</p>
        {view.movement.length === 0 ? (
          <p className="mt-2 text-sm text-ink-3">No market observations are stored.</p>
        ) : (
          <ol className="mt-3 space-y-2 text-sm">
            {view.movement.map((point) => (
              <li key={`${point.kind}-${point.label}-${point.observed_at}`} data-classification={point.classification}>
                <span className="font-medium">{movementLabel(point)}</span>
                {" · "}
                {point.label} · {point.kind} · collected {point.observed_at}
                {point.source_at ? ` · source ${point.source_at}` : ""}
              </li>
            ))}
          </ol>
        )}
      </section>
    </article>
  );
}
