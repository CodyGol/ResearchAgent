/**
 * Matchup Snapshot contracts and display helpers. The backend owns the numbers; these helpers only
 * format them and pick which side of a comparison to highlight. Nothing here recommends a pick.
 *
 * Ratings are points per 100 possessions. Rates are fractions in [0, 1].
 */

export interface TeamRest {
  /** 0 is a back-to-back; null when the team has no earlier game. */
  rest_days: number | null;
  is_b2b: boolean;
  is_3_in_4: boolean;
}

export interface ScheduleContext {
  away: TeamRest;
  home: TeamRest;
  /** home.rest_days - away.rest_days. Positive favors home. */
  rest_edge: number | null;
}

export interface LineMovement {
  open_home_prob: string | null;
  current_home_prob: string | null;
  home_prob_delta: string | null;
  observation_count: number;
  first_observed_at: string | null;
  last_observed_at: string | null;
}

export interface InjurySummarySide {
  out_count: number;
  doubtful_count: number;
  questionable_count: number;
  notable_players: string[];
}

export interface MatchupSummary {
  schedule: ScheduleContext | null;
  line_movement: LineMovement | null;
  injury_summary: { away: InjurySummarySide | null; home: InjurySummarySide | null } | null;
}

export interface RatingSet {
  games: number | null;
  ortg: number | null;
  drtg: number | null;
  net_rtg: number | null;
}

export interface FourFactors {
  pace: number | null;
  efg_pct: number | null;
  tov_pct: number | null;
  oreb_pct: number | null;
  dreb_pct: number | null;
  ftr: number | null;
  three_par: number | null;
}

export interface EfficiencySide {
  season: RatingSet | null;
  last10: RatingSet | null;
  split: RatingSet | null;
  split_label: "Home" | "Road";
}

export interface InjuredPlayer {
  player_name: string;
  status: "OUT" | "Doubtful" | "Questionable";
  reason: string | null;
  mpg: number | null;
  usg_pct: number | null;
  on_off_net_rtg: number | null;
}

export interface TeamInjuries extends InjurySummarySide {
  players: InjuredPlayer[];
}

export interface MatchupSnapshot {
  schedule: ScheduleContext | null;
  line_movement: LineMovement | null;
  efficiency: { away: EfficiencySide | null; home: EfficiencySide | null } | null;
  four_factors: { away: FourFactors | null; home: FourFactors | null } | null;
  injuries: { away: TeamInjuries | null; home: TeamInjuries | null; report_at?: string | null } | null;
  team_stats_captured_at?: string | null;
  injuries_captured_at?: string | null;
}

// --- Tier 1 helpers --------------------------------------------------------------------------

/** A movement line is worth showing at two or more observations and a move of at least one point. */
export const MOVEMENT_MIN_OBSERVATIONS = 2;
export const MOVEMENT_MIN_DELTA = 0.01;

export interface MovementLine {
  text: string;
  direction: "up" | "down";
}

function toNumber(value: string | number | null | undefined): number | null {
  if (value == null) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** `Open 61% → 65%` for the home consensus, or null when the move is too small to matter. */
export function movementLine(movement: LineMovement | null | undefined): MovementLine | null {
  if (!movement || movement.observation_count < MOVEMENT_MIN_OBSERVATIONS) return null;
  const open = toNumber(movement.open_home_prob);
  const current = toNumber(movement.current_home_prob);
  const delta = toNumber(movement.home_prob_delta);
  if (open == null || current == null || delta == null) return null;
  // The epsilon keeps floating-point noise from dropping a move of exactly one point.
  if (Math.abs(delta) + 1e-9 < MOVEMENT_MIN_DELTA) return null;
  return {
    text: `Open ${Math.round(open * 100)}% → ${Math.round(current * 100)}%`,
    direction: delta > 0 ? "up" : "down",
  };
}

export interface RestPill {
  label: "B2B" | "3-in-4" | string;
  kind: "fatigue" | "rest";
}

/** Pills for one side. `edge` is that side's rest minus the opponent's, when both are known. */
export function restPills(team: TeamRest | undefined, edge: number | null): RestPill[] {
  if (!team) return [];
  const pills: RestPill[] = [];
  if (team.is_b2b) pills.push({ label: "B2B", kind: "fatigue" });
  if (team.is_3_in_4) pills.push({ label: "3-in-4", kind: "fatigue" });
  if (edge != null && edge >= 2) pills.push({ label: `Rest +${edge}`, kind: "rest" });
  return pills;
}

export function sideRestEdge(schedule: ScheduleContext | null | undefined, side: "away" | "home"): number | null {
  if (!schedule || schedule.rest_edge == null) return null;
  return side === "home" ? schedule.rest_edge : -schedule.rest_edge;
}

export interface InjuryFlag {
  /** `2 OUT · 1 D · 1 Q` */
  counts: string;
  names: string[];
  hasOut: boolean;
}

/** Null when no injury data is loaded for the side, or when the side lists no one. */
export function injuryFlag(side: InjurySummarySide | null | undefined): InjuryFlag | null {
  if (!side) return null;
  const parts: string[] = [];
  if (side.out_count > 0) parts.push(`${side.out_count} OUT`);
  if (side.doubtful_count > 0) parts.push(`${side.doubtful_count} D`);
  if (side.questionable_count > 0) parts.push(`${side.questionable_count} Q`);
  if (parts.length === 0) return null;
  return { counts: parts.join(" · "), names: side.notable_players, hasOut: side.out_count > 0 };
}

// --- Tier 2 helpers --------------------------------------------------------------------------

export type Winner = "away" | "home" | null;

/** Which side has the stronger value. Ties and missing values highlight no one. */
export function stronger(away: number | null | undefined, home: number | null | undefined, higherIsBetter: boolean): Winner {
  if (away == null || home == null || away === home) return null;
  const awayWins = higherIsBetter ? away > home : away < home;
  return awayWins ? "away" : "home";
}

export function formatRating(value: number | null | undefined, signed = false): string {
  if (value == null) return "—";
  const text = value.toFixed(1);
  return signed && value > 0 ? `+${text}` : text;
}

export function formatRate(value: number | null | undefined): string {
  return value == null ? "—" : `${(value * 100).toFixed(1)}%`;
}

export function formatPace(value: number | null | undefined): string {
  return value == null ? "—" : value.toFixed(1);
}

/** Probability as a one-decimal percentage, `65.0%`. */
export function formatProbability(value: string | null | undefined): string {
  const parsed = toNumber(value);
  return parsed == null ? "—" : `${(parsed * 100).toFixed(1)}%`;
}

export function formatPoints(value: string | null | undefined): string {
  const parsed = toNumber(value);
  if (parsed == null) return "—";
  const points = Math.round(parsed * 1000) / 10;
  return `${points > 0 ? "+" : ""}${points.toFixed(1)} pp`;
}

export function formatEdge(edge: number | null | undefined, awayCode: string, homeCode: string): string {
  if (edge == null) return "—";
  if (edge === 0) return "Even";
  return edge > 0 ? `${homeCode} +${edge}` : `${awayCode} +${Math.abs(edge)}`;
}
