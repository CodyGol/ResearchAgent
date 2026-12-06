/** Schedule list. Prices are copied from the backend snapshot. */

import type { MatchupSummary } from "@/lib/nbaMatchup";

export interface SlateTeam {
  team_id: string;
  tricode: string;
  name: string;
  form_available: boolean;
  wins: number | null;
  losses: number | null;
  last_five: string[];
  rest_days: number | null;
  back_to_back: boolean | null;
  games_counted: number | null;
}

/** The backend's market block. `latest_*` fields describe the newest observation outside the pregame window. */
export interface SlateMarket {
  freshness: "in_window" | "outside_window" | "unavailable" | string;
  observed_at: string | null;
  consensus_home: string | null;
  consensus_away: string | null;
  book_count: number;
  kalshi_home_ask: string | null;
  kalshi_away_ask: string | null;
  kalshi_observed_at: string | null;
  latest_home?: string | null;
  latest_away?: string | null;
  latest_observed_at?: string | null;
  latest_window?: string | null;
  latest_book_count?: number;
  latest_kalshi_home_ask?: string | null;
  latest_kalshi_away_ask?: string | null;
  /** When the Kalshi book was observed. It can differ from `latest_observed_at`, the consensus time. */
  latest_kalshi_observed_at?: string | null;
  /** Estimated Kalshi taker fee per contract, in dollars, for the ask beside it. Absent on an older backend. */
  kalshi_home_fee?: string | null;
  kalshi_away_fee?: string | null;
  latest_kalshi_home_fee?: string | null;
  latest_kalshi_away_fee?: string | null;
  /** The assumptions behind those fees: multiplier M, contracts C, and `estimated`. */
  kalshi_fee_multiplier?: string | null;
  kalshi_fee_contracts?: number | null;
  kalshi_fee_basis?: string | null;
}

export interface SlateGame {
  official_game_id: string;
  league_date: string;
  tipoff: string;
  status: string;
  season_type: string | null;
  away: SlateTeam;
  home: SlateTeam;
  home_score: number | null;
  away_score: number | null;
  market: SlateMarket;
  /** Rest, line movement, and an injury summary. Absent on an older backend; parts may be null. */
  matchup_summary?: MatchupSummary | null;
}

export interface NbaSlate {
  /** False on the read-only live URL. The refresh button renders only when this is true. */
  refresh_enabled?: boolean;
  schedule: {
    source: string;
    retrieved_at: string | null;
    coverage_start: string | null;
    coverage_end: string | null;
    games_listed: number;
    games_omitted: number;
    limitation: string;
  };
  games: SlateGame[];
}

export function isNbaSlate(value: unknown): value is NbaSlate {
  if (!value || typeof value !== "object") return false;
  const slate = value as NbaSlate;
  return Array.isArray(slate.games) && Boolean(slate.schedule?.limitation);
}
