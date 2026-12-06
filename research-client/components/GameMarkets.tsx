import type { KalshiContract, Moneyline, NbaGameView } from "@/lib/nbaGame";
import { bookmakerName, formatMoment, formatSize } from "@/lib/nbaFormat";
import { formatCents, formatPercent, observationAge, orderKalshi } from "@/lib/nbaMarket";

const CARD = "rounded-2xl border border-line bg-surface p-4 sm:p-5";
const LABEL = "text-[11px] font-medium uppercase tracking-wider text-ink-4";

function american(value: number | null | undefined): string {
  if (value == null) return "—";
  return value > 0 ? `+${value}` : String(value);
}

/** The newest outside-window snapshot when no in-window books exist. Empty when a newer in-window set supersedes it. */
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

/** One contract per team: the executable book first, else the newest. The rest are listed under "other rows". */
function splitBooks(view: NbaGameView): { away: KalshiContract | null; home: KalshiContract | null; other: KalshiContract[] } {
  const ordered = orderKalshi(view.kalshi);
  const pick = (teamId: string): KalshiContract | null => ordered.find((c) => c.yes_team_id === teamId) ?? null;
  const away = pick(view.teams.away.team_id);
  const home = pick(view.teams.home.team_id);
  return { away, home, other: ordered.filter((c) => c !== away && c !== home) };
}

function BookRow({ label, bid, ask, size }: { label: string; bid: string | null; ask: string | null; size: string | null }) {
  return (
    <tr>
      <th className="py-1 pr-2 text-left text-xs font-medium text-ink-3" scope="row">
        {label}
      </th>
      <td className="py-1 pr-2 text-right">{formatCents(bid)}</td>
      <td className="py-1 pr-2 text-right font-medium">{formatCents(ask)}</td>
      <td className="py-1 text-right text-ink-2">{formatSize(size)}</td>
    </tr>
  );
}

function OrderBookCard({
  side,
  tricode,
  contract,
  now,
}: {
  side: "away" | "home";
  tricode: string;
  contract: KalshiContract | null;
  now: number;
}) {
  if (!contract) {
    return (
      <div className="rounded-xl border border-line bg-surface-2 p-3 text-sm text-ink-3" data-testid={`kalshi-card-${side}`}>
        <p className="text-base font-semibold text-ink">{tricode} YES</p>
        <p className="mt-1">No order book is stored for this side.</p>
      </div>
    );
  }
  const age = observationAge(contract.observed_at, now) ?? "at an unknown time";
  const preWindow = contract.window !== "inside" && contract.yes_ask != null;
  return (
    <div
      className={`rounded-xl border p-3 text-sm tabular-nums ${
        contract.executable ? "border-emerald-400/40 bg-emerald-400/5" : "border-line bg-surface-2"
      }`}
      data-executable={contract.executable}
      data-testid={`kalshi-card-${side}`}
    >
      <div className="flex items-center justify-between gap-2">
        <p className="text-base font-semibold">{tricode} YES</p>
        {contract.executable ? (
          <span className="rounded-full bg-emerald-400/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300 ring-1 ring-emerald-400/30">
            Executable
          </span>
        ) : (
          <span className="rounded-full bg-white/5 px-2 py-0.5 text-[11px] font-medium text-ink-3 ring-1 ring-line">
            Not executable
          </span>
        )}
      </div>
      <p className="mt-0.5 text-xs text-ink-4" data-testid={preWindow ? "contract-age" : "contract-observed"}>
        {preWindow ? `Pre-window · observed ${age}` : `Observed ${age}`}
      </p>
      <table className="mt-2 w-full">
        <thead>
          <tr className={LABEL}>
            <th className="py-1 text-left font-medium" scope="col">
              <span className="sr-only">Side</span>
            </th>
            <th className="py-1 pr-2 text-right font-medium" scope="col">
              Bid
            </th>
            <th className="py-1 pr-2 text-right font-medium" scope="col">
              Ask
            </th>
            <th className="py-1 text-right font-medium" scope="col">
              Size
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line/40">
          <BookRow label="YES" bid={contract.yes_bid} ask={contract.yes_ask} size={contract.yes_ask_size} />
          <BookRow label="NO" bid={contract.no_bid} ask={contract.no_ask} size={contract.no_ask_size} />
        </tbody>
      </table>
      <p className="mt-2 text-xs text-ink-3" title="The last trade is not an executable price">
        Last trade {formatCents(contract.last_trade_yes)}
        {contract.last_trade_at ? ` · ${observationAge(contract.last_trade_at, now) ?? "time unknown"}` : ""}
      </p>
      <p className="mt-1 truncate font-mono text-[11px] text-ink-4">
        {contract.ticker ?? "Unmatched contract"} · {contract.status}
      </p>
    </div>
  );
}

function OtherRows({ rows, now }: { rows: KalshiContract[]; now: number }) {
  if (rows.length === 0) return null;
  return (
    <details className="mt-3 rounded-xl border border-line/60 bg-surface-2 px-3 py-2 text-sm" data-testid="kalshi-other">
      <summary className="cursor-pointer text-ink-3">Other Kalshi rows ({rows.length})</summary>
      <ul className="mt-2 space-y-1.5 tabular-nums text-ink-2">
        {rows.map((contract) => (
          <li key={`${contract.ticker}-${contract.observed_at}`} data-executable={contract.executable}>
            <span className="font-mono text-xs text-ink-4">{contract.ticker ?? "Unmatched contract"}</span>
            <br />
            {contract.executable ? "Executable" : "Not executable"} · YES {formatCents(contract.yes_ask)} / NO{" "}
            {formatCents(contract.no_ask)} · observed {observationAge(contract.observed_at, now) ?? "at an unknown time"}
          </li>
        ))}
      </ul>
    </details>
  );
}

function BookTable({ books, away, home }: { books: Moneyline[]; away: string; home: string }) {
  return (
    <table className="w-full text-left text-sm tabular-nums" data-testid="sportsbook-quotes">
      <thead className={LABEL}>
        <tr>
          <th className="py-2 pr-3 font-medium" scope="col">
            Book
          </th>
          <th className="py-2 pr-3 text-right font-medium" scope="col">
            {away}
          </th>
          <th className="py-2 text-right font-medium" scope="col">
            {home}
          </th>
        </tr>
      </thead>
      <tbody className="divide-y divide-line/50">
        {books.map((book) => (
          <tr key={`${book.bookmaker}-${book.observed_at}`} data-included={book.included_in_consensus}>
            <th className="py-2 pr-3 text-left font-medium" scope="row">
              {bookmakerName(book.bookmaker)}
            </th>
            <td className="py-2 pr-3 text-right">{american(book.away_american)}</td>
            <td className="py-2 text-right">{american(book.home_american)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Tab 2: the Kalshi order book per team, the sportsbook quotes, and how the consensus is built. */
export function GameMarkets({ view, timeZone, now }: { view: NbaGameView; timeZone: string; now: number }) {
  const { away, home } = view.teams;
  const consensus = view.markets.consensus;
  const included = view.markets.moneylines.filter((book) => book.included_in_consensus);
  const latest = included.length === 0 ? latestOutside(view) : [];
  const books = splitBooks(view);
  const bestAway = view.markets.best_away;
  const bestHome = view.markets.best_home;

  return (
    <div className="space-y-3 sm:space-y-4">
      <section className={CARD} data-testid="kalshi">
        <h2 className="text-lg font-semibold">Kalshi order book</h2>
        {view.kalshi.length === 0 ? (
          <p className="mt-2 text-sm text-ink-3">No Kalshi order book is stored for this game.</p>
        ) : (
          <>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <OrderBookCard side="away" tricode={away.tricode} contract={books.away} now={now} />
              <OrderBookCard side="home" tricode={home.tricode} contract={books.home} now={now} />
            </div>
            <OtherRows rows={books.other} now={now} />
          </>
        )}
      </section>

      <section className={CARD} data-testid="market-comparison">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Sportsbook quotes</h2>
          {included.length > 0 ? (
            <p className="text-xs text-ink-4">{included.length} in consensus</p>
          ) : latest.length > 0 ? (
            <p className="text-xs text-ink-4" data-testid="latest-market">
              Pre-window snapshot · observed {observationAge(latest[0].observed_at, now) ?? "at an unknown time"}
            </p>
          ) : null}
        </div>
        {included.length === 0 && latest.length === 0 ? (
          <p
            className="mt-3 rounded-xl border border-amber-400/25 bg-amber-400/10 p-3 text-sm text-amber-100"
            data-testid="markets-missing"
          >
            {consensus.reason ?? "No in-window moneyline is stored."}
          </p>
        ) : (
          <BookTable books={included.length > 0 ? included : latest} away={away.tricode} home={home.tricode} />
        )}
        <dl className="mt-3 grid grid-cols-2 gap-3 border-t border-line/50 pt-3 text-sm tabular-nums" data-testid="best-prices">
          <div>
            <dt className={LABEL}>Best {away.tricode}</dt>
            <dd>{bestAway ? `${american(bestAway.american)} · ${bookmakerName(bestAway.bookmaker)}` : "—"}</dd>
          </div>
          <div>
            <dt className={LABEL}>Best {home.tricode}</dt>
            <dd>{bestHome ? `${american(bestHome.american)} · ${bookmakerName(bestHome.bookmaker)}` : "—"}</dd>
          </div>
        </dl>
        <p className="mt-3 text-xs text-ink-4" data-testid="spreads">
          Spreads: {view.markets.spreads.available ? "stored" : view.markets.spreads.reason}
        </p>
        <details className="mt-3 rounded-xl border border-line/60 bg-surface-2 px-3 py-2 text-sm" data-testid="consensus-method">
          <summary className="cursor-pointer text-ink-3">How consensus is calculated</summary>
          <div className="mt-2 space-y-1.5 text-ink-2">
            <p>{consensus.method}</p>
            <p className="tabular-nums" data-testid="consensus">
              {consensus.available
                ? `${away.tricode} ${formatPercent(consensus.away_probability)} · ${home.tricode} ${formatPercent(consensus.home_probability)}`
                : consensus.reason}
            </p>
            <p className="text-ink-3">
              {consensus.book_count ? `${consensus.book_count} books: ${consensus.bookmakers.map(bookmakerName).join(", ")}` : "No books in the consensus."}
            </p>
            {consensus.observed_at ? <p className="text-ink-3">Collected {formatMoment(consensus.observed_at, timeZone)}</p> : null}
          </div>
        </details>
      </section>

      <section className="rounded-2xl border border-indigo-400/25 bg-indigo-400/10 p-4 sm:p-5" data-testid="model-reference">
        <h2 className="text-lg font-semibold">Model reference</h2>
        <p className="mt-1 text-sm text-ink-2">{view.model.label}</p>
        {view.model.available ? (
          <p className="mt-2 tabular-nums">
            <span className="text-ink-3">{view.model.version}</span> · {away.tricode} {formatPercent(view.model.away_probability)} ·{" "}
            {home.tricode} {formatPercent(view.model.home_probability)}
          </p>
        ) : (
          <p className="mt-2 text-sm">No model estimate is stored.</p>
        )}
        {view.model.generated_at ? (
          <p className="mt-0.5 text-xs text-ink-3">Generated {formatMoment(view.model.generated_at, timeZone)}</p>
        ) : null}
      </section>
    </div>
  );
}
