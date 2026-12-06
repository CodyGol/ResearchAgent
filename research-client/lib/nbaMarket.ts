/**
 * Pure helpers for the NBA Market Edge slate view.
 *
 * Slate date: the Eastern calendar date of the tip-off. NBA league dates are Eastern, and the stored
 * 2026-27 schedule agrees with this rule for all 1,296 games (a Pacific rule disagrees for 2 of them).
 *
 * Prices: probabilities and Kalshi asks arrive from the backend as decimal strings in [0, 1]. Nothing
 * here creates a price. The edge column is a display difference between two stored numbers and carries
 * no recommendation.
 */

import type { KalshiContract } from "@/lib/nbaGame";
import type { SlateGame } from "@/lib/nbaSlate";

/** The slate the product opens on when it has games. */
export const DEFAULT_SLATE_DATE = "2026-12-06";
export const SLATE_TIME_ZONE = "America/New_York";
/** A Kalshi ask that differs from the sportsbook consensus by at least this many points is highlighted. */
export const EDGE_HIGHLIGHT_PP = 3;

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

export interface SideQuote {
  side: "away" | "home";
  tricode: string;
  name: string;
  /** No-vig probability. In window it is the consensus; outside window it is the latest snapshot. */
  consensus: string | null;
  /** Kalshi YES ask for this team. */
  ask: string | null;
  /** Ask minus consensus in points; set only when both numbers are in window and the book is executable. */
  delta: number | null;
  highlight: boolean;
  /** True when the values are an outside-window snapshot rather than an in-window comparison. */
  snapshot: boolean;
}

export function sideQuotes(game: SlateGame): [SideQuote, SideQuote] {
  const { market } = game;
  const state = kalshiState(game);
  const inWindow = market.freshness === "in_window";
  const outside = market.freshness === "outside_window";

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
    const askValue = toNumber(ask);
    const fair = toNumber(consensus);
    const delta = state === "executable" && askValue != null && fair != null ? (askValue - fair) * 100 : null;
    return {
      side,
      tricode: team.tricode,
      name: team.name,
      consensus,
      ask,
      delta,
      highlight: delta != null && Math.abs(delta) >= EDGE_HIGHLIGHT_PP,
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
