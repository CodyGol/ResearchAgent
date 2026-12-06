/** Read model for one stored NBA game. The backend owns the calculations. */

import type { MatchupSnapshot } from "@/lib/nbaMatchup";
import type { SlateMarket } from "@/lib/nbaSlate";

export interface TeamSide {
  team_id: string;
  tricode: string;
  name: string;
  season_start_year: number;
  form_available?: boolean;
  record: null | {
    wins: number;
    losses: number;
    points_scored: number;
    points_allowed: number;
    home_wins: number;
    home_losses: number;
    away_wins: number;
    away_losses: number;
  };
  last_five: string[];
  last_ten: RecentGame[];
  rest_days: number | null;
  back_to_back: boolean | null;
  games_counted: number | null;
}

export interface RecentGame {
  league_date: string;
  opponent_name: string;
  location: string;
  points_scored: number;
  points_allowed: number;
  result: string;
  identity_note: string;
}

export interface Moneyline {
  bookmaker: string;
  home_american: number | null;
  away_american: number | null;
  home_no_vig: string | null;
  away_no_vig: string | null;
  status: string;
  window: string;
  included_in_consensus: boolean;
  bookmaker_updated_at: string | null;
  observed_at: string;
}

export interface KalshiContract {
  ticker: string | null;
  yes_team_id: string | null;
  status: string;
  window: string;
  yes_bid: string | null;
  yes_ask: string | null;
  no_bid: string | null;
  no_ask: string | null;
  yes_ask_size: string | null;
  no_ask_size: string | null;
  last_trade_yes: string | null;
  last_trade_at: string | null;
  observed_at: string;
  executable: boolean;
}

export interface MovementPoint {
  observed_at: string;
  source_at: string | null;
  kind: string;
  window: string;
  status: string;
  label: string;
  classification: string;
  home_american?: number | null;
  away_american?: number | null;
  home_no_vig?: string | null;
  yes_ask?: string | null;
  last_trade_yes?: string | null;
}

export interface NbaGameView {
  game: {
    official_game_id: string;
    away_name: string;
    home_name: string;
    league_date: string;
    tipoff: string;
    status: string;
    home_score: number | null;
    away_score: number | null;
  };
  teams: { away: TeamSide; home: TeamSide };
  markets: {
    moneylines: Moneyline[];
    best_home: { bookmaker: string; american: number } | null;
    best_away: { bookmaker: string; american: number } | null;
    consensus: {
      available: boolean;
      reason: string | null;
      home_probability: string | null;
      away_probability: string | null;
      book_count: number;
      bookmakers: string[];
      method: string;
      observed_at: string | null;
    };
    spreads: { available: boolean; reason: string };
  };
  kalshi: KalshiContract[];
  history: {
    away_recent: RecentGame[];
    home_recent: RecentGame[];
    head_to_head: RecentGame[];
  };
  model: {
    available: boolean;
    version: string | null;
    home_probability: string | null;
    away_probability: string | null;
    generated_at: string | null;
    window: string | null;
    status: string | null;
    label: string;
  };
  movement: MovementPoint[];
  notes: string[];
  /** Absent on an older backend; every part may be null. */
  matchup_snapshot?: MatchupSnapshot | null;
  /** The same market block the slate serves. Absent on an older backend. */
  market?: SlateMarket | null;
}

export function isNbaGameView(value: unknown): value is NbaGameView {
  if (!value || typeof value !== "object") return false;
  const view = value as NbaGameView;
  return Boolean(view.game?.official_game_id && view.teams?.home && view.teams?.away && view.markets?.spreads);
}
