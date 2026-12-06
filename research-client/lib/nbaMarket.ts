/**
 * Pure helpers for the NBA Market Edge slate view.
 *
 * Slate date: the Eastern calendar date of the tip-off. NBA league dates are Eastern, and the stored
 * 2026-27 schedule agrees with this rule for all 1,296 games (a Pacific rule disagrees for 2 of them).
 *
 * Prices: probabilities and Kalshi asks arrive from the backend as decimal strings in [0, 1]. Nothing
 * here creates a price. The edge column is a display difference between stored numbers and carries no
 * recommendation. The estimated Kalshi fee is computed by the backend and arrives beside each ask; the
 * client only subtracts it.
 */

import type { KalshiContract, NbaGameView } from "@/lib/nbaGame";
import type { SlateGame, SlateMarket } from "@/lib/nbaSlate";

/** The slate the product opens on when it has games. */
export const DEFAULT_SLATE_DATE = "2026-12-06";
export const SLATE_TIME_ZONE = "America/New_York";
/**
 * An in-window, valid, executable Kalshi ask is highlighted when the estimated net edge (consensus minus the ask and
 * its estimated fee) is at least this many points, judged on the value as displayed (one decimal).
 */
export const NET_EDGE_HIGHLIGHT_PP = 1;

const DATE_KEY = /^\d{4}-\d{2}-\d{2}$/;

export function isDateKey(value: unknown): value is string {
  return typeof value === "string" && DATE_KEY.test(value) && !Number.isNaN(Date.parse(`${value}T12:00:00Z`));
}

/** Eastern calendar date of a tip-off. Falls back to the stored league date when the instant is unreadable. */
export function slateDate(game: Pick<SlateGame, "tipoff" | "league_date">): string {
  const parsed = new Date(game.tipoff);
  if (Number.isNaN(parsed.getTime())) return game.league_date;
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: SLATE_TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(parsed);
  const pick = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return `${pick("year")}-${pick("month")}-${pick("day")}`;
}

export function groupByDate(games: SlateGame[]): Map<string, SlateGame[]> {
  const groups = new Map<string, SlateGame[]>();
  for (const game of games) {
    const key = slateDate(game);
    const bucket = groups.get(key);
    if (bucket) bucket.push(game);
    else groups.set(key, [game]);
  }
  for (const bucket of groups.values()) {
    bucket.sort((a, b) => a.tipoff.localeCompare(b.tipoff) || a.official_game_id.localeCompare(b.official_game_id));
  }
  return groups;
}

export function sortedDates(groups: Map<string, SlateGame[]>): string[] {
  return [...groups.keys()].sort();
}

function hasMarketData(game: SlateGame): boolean {
  return game.market.freshness === "in_window" || game.market.freshness === "outside_window";
}

/**
 * The slate to offer when the requested one is empty: the newest date with stored market data,
 * else the newest date on or before the default, else the first stored date.
 */
export function latestAvailableDate(groups: Map<string, SlateGame[]>): string | null {
  const dates = sortedDates(groups);
  if (dates.length === 0) return null;
  const priced = dates.filter((date) => groups.get(date)?.some(hasMarketData));
  if (priced.length > 0) return priced[priced.length - 1];
  const upToDefault = dates.filter((date) => date <= DEFAULT_SLATE_DATE);
  return upToDefault.length > 0 ? upToDefault[upToDefault.length - 1] : dates[0];
}

/** A short run of stored dates around the selected one. The selected date is always present. */
export function dateWindow(dates: string[], selected: string, size = 7): string[] {
  const all = [...new Set([...dates, selected])].sort();
  const index = all.indexOf(selected);
  const start = Math.max(0, Math.min(index - Math.floor(size / 2), all.length - size));
  return all.slice(start, start + size);
}

function utcNoon(date: string): Date {
  return new Date(`${date}T12:00:00Z`);
}

/** `Sun, Dec 6, 2026` */
export function formatSlateDate(date: string): string {
  if (!isDateKey(date)) return date;
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC",
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(utcNoon(date));
}

/** `Dec 6` */
export function formatShortDate(date: string): string {
  if (!isDateKey(date)) return date;
  return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(utcNoon(date));
}

/** `Sun` */
export function formatWeekday(date: string): string {
  if (!isDateKey(date)) return "";
  return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", weekday: "short" }).format(utcNoon(date));
}

function toNumber(value: string | null | undefined): number | null {
  if (value == null) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** `0.77617368` -> `77.6%` */
export function formatPercent(value: string | null | undefined): string {
  const parsed = toNumber(value);
  return parsed == null ? "—" : `${(parsed * 100).toFixed(1)}%`;
}

/** Fair American price equivalent of a no-vig probability: `0.77617368` -> `-347`. */
export function fairAmerican(value: string | null | undefined): string {
  const p = toNumber(value);
  if (p == null || p <= 0 || p >= 1) return "—";
  if (p > 0.5) return String(-Math.round((100 * p) / (1 - p)));
  return `+${Math.round((100 * (1 - p)) / p)}`;
}

/** Kalshi dollar price as cents: `0.7900` -> `79.0¢`. */
export function formatCents(value: string | null | undefined): string {
  const parsed = toNumber(value);
  return parsed == null ? "—" : `${(parsed * 100).toFixed(1)}¢`;
}

/** Signed point difference, `+1.4 pp`. */
export function formatDelta(points: number | null): string {
  if (points == null) return "—";
  const rounded = Math.round(points * 10) / 10;
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(1)} pp`;
}

export type KalshiState = "executable" | "partial" | "no_book" | "outside_window" | "none";

/**
 * Executable means the pregame window is open and both Kalshi asks are present, the same rule the
 * game detail API applies.
 */
export function kalshiState(game: SlateGame): KalshiState {
  const { market } = game;
  if (market.freshness === "in_window") {
    const asks = [market.kalshi_home_ask, market.kalshi_away_ask].filter((ask) => ask != null).length;
    if (asks === 2) return "executable";
    return asks === 1 ? "partial" : "no_book";
  }
  if (market.freshness === "outside_window") return "outside_window";
  return "none";
}

export function isExecutable(game: SlateGame): boolean {
  return kalshiState(game) === "executable";
}

/**
 * Kalshi and consensus observations this close together came from one refresh run, which asks the Odds API and
 * then Kalshi a few seconds apart. Farther apart, they describe different moments.
 */
export const SAME_RUN_TOLERANCE_MS = 5 * 60 * 1000;

export type PreWindowBasis =
  /** Same run: a net edge is a historical comparison of prices seen together. */
  | "comparable"
  /** Different times: both ages are shown and no net edge is computed. */
  | "mismatched"
  /** A time is missing or unreadable: the ask is historical and no net edge is computed. */
  | "time_unknown"
  /** A Kalshi ask with no consensus to compare against. */
  | "no_consensus";

/** What the stored pre-window Kalshi ask can honestly be compared with. Never describes anything as live. */
export interface PreWindowComparison {
  basis: PreWindowBasis;
  kalshiAt: string | null;
  consensusAt: string | null;
}

/** A usable price or probability is strictly between 0 and 1. */
function open01(value: string | null | undefined): number | null {
  const parsed = toNumber(value);
  return parsed != null && parsed > 0 && parsed < 1 ? parsed : null;
}

function instant(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

/**
 * Null unless the game was observed outside the window and a valid Kalshi ask is stored. Last-traded prices are
 * not part of the market block and never enter this comparison.
 */
export function preWindowComparison(market: SlateMarket): PreWindowComparison | null {
  if (market.freshness !== "outside_window") return null;
  if (open01(market.latest_kalshi_home_ask) == null && open01(market.latest_kalshi_away_ask) == null) return null;
  const kalshiAt = market.latest_kalshi_observed_at ?? null;
  const consensusAt = market.latest_observed_at ?? null;
  const hasConsensus = open01(market.latest_home) != null || open01(market.latest_away) != null;
  const kalshiTime = instant(kalshiAt);
  if (kalshiTime == null) return { basis: "time_unknown", kalshiAt, consensusAt };
  if (!hasConsensus) return { basis: "no_consensus", kalshiAt, consensusAt };
  const consensusTime = instant(consensusAt);
  if (consensusTime == null) return { basis: "time_unknown", kalshiAt, consensusAt };
  const basis = Math.abs(kalshiTime - consensusTime) <= SAME_RUN_TOLERANCE_MS ? "comparable" : "mismatched";
  return { basis, kalshiAt, consensusAt };
}

function round6(value: number): number {
  return Math.round(value * 1e6) / 1e6;
}

/** Ask minus consensus in points for one outcome, or null when either number is missing or not a probability. */
export function pairDelta(ask: string | null | undefined, consensus: string | null | undefined): number | null {
  const askValue = open01(ask);
  const fair = open01(consensus);
  return askValue != null && fair != null ? round6((askValue - fair) * 100) : null;
}

/** True when both timestamps are readable and no more than `SAME_RUN_TOLERANCE_MS` apart. */
export function sameMoment(a: string | null | undefined, b: string | null | undefined): boolean {
  const first = instant(a);
  const second = instant(b);
  return first != null && second != null && Math.abs(first - second) <= SAME_RUN_TOLERANCE_MS;
}

/**
 * Consensus minus the executable ask, then minus the estimated fee, all in percentage points.
 * `gross` is the buyer-side edge before costs. `fee` and `net` are null when the backend sent no usable fee.
 */
export interface EdgeParts {
  gross: number;
  fee: number | null;
  net: number | null;
}

/**
 * Null unless the ask and consensus are probabilities and the pair is `comparable` (same moment). A missing or
 * unusable fee keeps the gross figure and leaves `fee` and `net` null; nothing is ever defaulted to 0.
 */
export function edgeParts(
  ask: string | null | undefined,
  consensus: string | null | undefined,
  feeDollars: string | null | undefined,
  comparable: boolean,
): EdgeParts | null {
  if (!comparable) return null;
  const askValue = open01(ask);
  const fair = open01(consensus);
  if (askValue == null || fair == null) return null;
  const gross = round6((fair - askValue) * 100);
  const feeValue = toNumber(feeDollars);
  const fee = feeValue != null && feeValue > 0 && feeValue < 1 ? round6(feeValue * 100) : null;
  return { gross, fee, net: fee == null ? null : round6(gross - fee) };
}

function tenths(value: number): number {
  return Math.round(value * 10) / 10;
}

/** Positive after rounding to one decimal and at least `NET_EDGE_HIGHLIGHT_PP`. */
export function isNetHighlight(edge: EdgeParts | null): boolean {
  return edge?.net != null && tenths(edge.net) >= NET_EDGE_HIGHLIGHT_PP;
}

/** The primary figure: `+0.8 pp`, or `—` when no net edge could be computed. */
export function netText(edge: EdgeParts | null): string {
  return edge?.net == null ? "—" : formatDelta(edge.net);
}

/** `+2.4 pp gross − 1.6 pp est. fee`; gross alone when the fee is unavailable; empty when nothing was computed. */
export function breakdownText(edge: EdgeParts | null): string {
  if (edge == null) return "";
  const gross = `${formatDelta(edge.gross)} gross`;
  return edge.fee == null ? `${gross} · est. fee unavailable` : `${gross} − ${tenths(edge.fee).toFixed(1)} pp est. fee`;
}

function twoDecimals(value: number): string {
  return `${value > 0 ? "+" : ""}${value.toFixed(2)} pp`;
}

/** Tooltip with the unrounded figures and the assumption behind the fee. */
export function edgeTitle(edge: EdgeParts | null, multiplier: string | null | undefined): string | undefined {
  if (edge == null) return undefined;
  if (edge.fee == null || edge.net == null) return "Consensus minus Kalshi ask. The estimated fee is unavailable, so no net edge is shown.";
  const assumption = `1 contract, fee multiplier ${multiplier && toNumber(multiplier) != null ? multiplier : "1"}, estimated`;
  return `Gross ${twoDecimals(edge.gross)} − est. fee ${edge.fee.toFixed(2)} pp = net ${twoDecimals(edge.net)} (${assumption})`;
}

/** Elapsed time as `just now`, `14m ago`, `3h 5m ago`, `2d ago`. Null when the timestamp cannot be read. */
export function observationAge(value: string | null | undefined, now: number): string | null {
  const then = instant(value);
  if (then == null) return null;
  const minutes = Math.max(0, Math.floor((now - then) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return minutes % 60 === 0 ? `${hours}h ago` : `${hours}h ${minutes % 60}m ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

/** Chip text for a stored Kalshi ask outside the window. `Historical` when even its time is unknown. */
export function preWindowLabel(pre: PreWindowComparison): string {
  return pre.basis === "time_unknown" ? "Historical" : "Pre-window";
}

/**
 * The qualifying detail after the label: when the prices were observed and whether a net edge could be computed.
 * It never calls the prices live or executable. `preWindowStrip` joins label and note into one line.
 */
export function preWindowNote(pre: PreWindowComparison, now: number): string {
  const kalshi = observationAge(pre.kalshiAt, now);
  const consensus = observationAge(pre.consensusAt, now);
  switch (pre.basis) {
    case "comparable":
      return `observed ${kalshi}`;
    case "mismatched":
      return `Kalshi ${kalshi} · consensus ${consensus} · no net edge`;
    case "no_consensus":
      return `Kalshi ${kalshi} · no consensus to compare`;
    case "time_unknown":
      return "observation time unknown · no net edge";
  }
}

/** `Pre-window · observed 8h 53m ago`: the single status line for a stored outside-window ask. */
export function preWindowStrip(pre: PreWindowComparison, now: number): string {
  return `${preWindowLabel(pre)} · ${preWindowNote(pre, now)}`;
}

export interface SideQuote {
  side: "away" | "home";
  tricode: string;
  name: string;
  /** No-vig probability. In window it is the consensus; outside window it is the latest snapshot. */
  consensus: string | null;
  /** Kalshi YES ask for this team. */
  ask: string | null;
  /** Raw ask minus consensus in points; set only when both numbers are in window and the book is executable. */
  delta: number | null;
  /** Raw ask minus consensus for a comparable pre-window observation (see `PreWindowComparison`). */
  historicalDelta: number | null;
  /** Estimated net edge for an executable in-window pair observed within the same-run tolerance. */
  edge: EdgeParts | null;
  /** The same figures for a comparable pre-window pair. A historical comparison, never highlighted. */
  historicalEdge: EdgeParts | null;
  /** The estimated Kalshi fee multiplier the backend assumed, for the tooltip. */
  feeMultiplier: string | null;
  highlight: boolean;
  /** True when the numbers come from the latest outside-window snapshot rather than the pregame window. */
  snapshot: boolean;
}

export function sideQuotes(game: SlateGame): [SideQuote, SideQuote] {
  const { market } = game;
  const state = kalshiState(game);
  const inWindow = market.freshness === "in_window";
  const outside = market.freshness === "outside_window";
  const pre = preWindowComparison(market);

  const build = (side: "away" | "home"): SideQuote => {
    const team = game[side];
    const consensus = inWindow
      ? market[side === "home" ? "consensus_home" : "consensus_away"]
      : outside
        ? (market[side === "home" ? "latest_home" : "latest_away"] ?? null)
        : null;
    const ask = inWindow
      ? market[side === "home" ? "kalshi_home_ask" : "kalshi_away_ask"]
      : outside
        ? (market[side === "home" ? "latest_kalshi_home_ask" : "latest_kalshi_away_ask"] ?? null)
        : null;
    const fee = inWindow
      ? market[side === "home" ? "kalshi_home_fee" : "kalshi_away_fee"]
      : outside
        ? market[side === "home" ? "latest_kalshi_home_fee" : "latest_kalshi_away_fee"]
        : null;
    const askValue = toNumber(ask);
    const fair = toNumber(consensus);
    const delta = state === "executable" && askValue != null && fair != null ? round6((askValue - fair) * 100) : null;
    const edge =
      state === "executable" ? edgeParts(ask, consensus, fee, sameMoment(market.kalshi_observed_at, market.observed_at)) : null;
    return {
      side,
      tricode: team.tricode,
      name: team.name,
      consensus,
      ask,
      delta,
      historicalDelta: pre?.basis === "comparable" ? pairDelta(ask, consensus) : null,
      edge,
      historicalEdge: pre?.basis === "comparable" ? edgeParts(ask, consensus, fee, true) : null,
      feeMultiplier: market.kalshi_fee_multiplier ?? null,
      highlight: isNetHighlight(edge),
      snapshot: outside,
    };
  };
  return [build("away"), build("home")];
}

/**
 * Detail ordering: executable books first, then newest observation first, so older
 * `kalshi_unmatched` placeholders sink below the live pair. Returns a new array.
 */
export function orderKalshi(contracts: KalshiContract[]): KalshiContract[] {
  return [...contracts].sort((a, b) => {
    if (a.executable !== b.executable) return a.executable ? -1 : 1;
    const byTime = b.observed_at.localeCompare(a.observed_at);
    if (byTime !== 0) return byTime;
    return (a.ticker ?? "\uffff").localeCompare(b.ticker ?? "\uffff");
  });
}

export interface SlateSummary {
  total: number;
  executable: number;
}

export function summarize(games: SlateGame[]): SlateSummary {
  return { total: games.length, executable: games.filter(isExecutable).length };
}

export interface SummaryRow {
  side: "away" | "home";
  tricode: string;
  /** Sportsbook no-vig probability: in-window consensus, or the latest stored snapshot. */
  consensus: string | null;
  /** Kalshi YES ask for this team. */
  ask: string | null;
  /** Raw ask minus consensus in points; null whenever the two were not comparable. */
  delta: number | null;
  /** Estimated net edge; null when the pair was not comparable (a pre-window pair is historical, see `kind`). */
  edge: EdgeParts | null;
  feeMultiplier: string | null;
  highlight: boolean;
  /** The Elo model probability for this team, already formatted (`80.1%`). */
  elo: string | null;
}

/** `executable`: both asks in window. `partial`: one ask in window. `pre_window`: stored outside-window ask. `none`: no ask. */
export type SummaryKind = "executable" | "partial" | "pre_window" | "none";

export interface MarketSummary {
  kind: SummaryKind;
  rows: [SummaryRow, SummaryRow];
  pre: PreWindowComparison | null;
  /** When the Kalshi ask was observed, for the badge age. */
  kalshiAt: string | null;
}

/**
 * The hero's at-a-glance numbers for one game. In window: consensus and executable Kalshi asks with an estimated net
 * edge, only when Kalshi and consensus were observed within the same-run tolerance. Outside window: the latest stored
 * snapshot, with a historical net edge only for a comparable pre-window pair. Every value is read from the view; none
 * is created here.
 */
export function marketSummary(view: NbaGameView): MarketSummary {
  const { away, home } = view.teams;
  const consensus = view.markets.consensus;
  const market = view.market ?? null;
  const executable = (teamId: string): string | null =>
    view.kalshi.find((c) => c.executable && c.yes_team_id === teamId && open01(c.yes_ask) != null)?.yes_ask ?? null;

  const inWindow = consensus.available;
  const pre = !inWindow && market ? preWindowComparison(market) : null;
  const eloFor = (side: "away" | "home"): string | null => {
    if (!view.model.available) return null;
    const value = side === "home" ? view.model.home_probability : view.model.away_probability;
    return open01(value) == null ? null : formatPercent(value);
  };

  const same = (a: string | null | undefined, b: string | null | undefined): boolean => {
    const first = open01(a);
    return first != null && first === open01(b);
  };

  const build = (side: "away" | "home"): SummaryRow => {
    const team = side === "home" ? home : away;
    let fair: string | null = null;
    let ask: string | null = null;
    let delta: number | null = null;
    let edge: EdgeParts | null = null;
    if (inWindow) {
      fair = side === "home" ? consensus.home_probability : consensus.away_probability;
      ask = executable(team.team_id);
      delta = pairDelta(ask, fair);
      // The fee belongs to the market block's ask, so it counts only when that ask is the one shown.
      const blockAsk = market ? (side === "home" ? market.kalshi_home_ask : market.kalshi_away_ask) : null;
      const fee = market && same(blockAsk, ask) ? (side === "home" ? market.kalshi_home_fee : market.kalshi_away_fee) : null;
      edge = edgeParts(ask, fair, fee, market != null && sameMoment(market.kalshi_observed_at, market.observed_at));
    } else if (market) {
      fair = (side === "home" ? market.latest_home : market.latest_away) ?? null;
      ask = (side === "home" ? market.latest_kalshi_home_ask : market.latest_kalshi_away_ask) ?? null;
      delta = pre?.basis === "comparable" ? pairDelta(ask, fair) : null;
      const fee = side === "home" ? market.latest_kalshi_home_fee : market.latest_kalshi_away_fee;
      edge = pre?.basis === "comparable" ? edgeParts(ask, fair, fee, true) : null;
    }
    return {
      side,
      tricode: team.tricode,
      consensus: open01(fair) == null ? null : fair,
      ask: open01(ask) == null ? null : ask,
      delta,
      edge,
      feeMultiplier: market?.kalshi_fee_multiplier ?? null,
      highlight: inWindow && isNetHighlight(edge),
      elo: eloFor(side),
    };
  };

  const rows: [SummaryRow, SummaryRow] = [build("away"), build("home")];
  const asks = rows.filter((row) => row.ask != null).length;
  let kind: SummaryKind = "none";
  if (inWindow && asks === 2) kind = "executable";
  else if (inWindow && asks === 1) kind = "partial";
  else if (pre) kind = "pre_window";
  return { kind, rows, pre, kalshiAt: pre?.kalshiAt ?? null };
}
