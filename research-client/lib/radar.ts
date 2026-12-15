/** Read model for the NBA Live Radar board. The tick owns the numbers. */

export type RadarAlert = {
  rule_type: string;
  headline: string;
  context_line: string;
  created_at: string;
  expires_at: string;
  kalshi_home_bid?: number | null;
  kalshi_home_ask?: number | null;
  kalshi_away_bid?: number | null;
  kalshi_away_ask?: number | null;
};

export type TeamState = {
  state_tag: string;
  streak: string;
  l10: string;
  ats_record: string;
  ats_roi_pct: number | null;
  point_diff: number | null;
};

export type TeamMeta = {
  tag: string | null;
  tagTone: "surging" | "paper" | "slump" | null;
  ats: string | null;
  roi: string | null;
  roiTone: "hot" | "cold" | "neutral";
};

export type RadarGame = {
  game_id: string;
  away_team: string;
  home_team: string;
  away_score: number;
  home_score: number;
  period: number;
  clock: string;
  game_status: number;
  pregame_favorite: string | null;
  pregame_spread: number | null;
  away_3pt: string;
  home_3pt: string;
  away_to: number;
  home_to: number;
  current_run_text: string;
  updated_at: string | null;
  away_state?: TeamState | null;
  home_state?: TeamState | null;
  kalshi_home_bid?: number | null;
  kalshi_home_ask?: number | null;
  kalshi_away_bid?: number | null;
  kalshi_away_ask?: number | null;
  kalshi_open_interest?: number | null;
  kalshi_open_home_ask?: number | null;
  kalshi_open_away_ask?: number | null;
  alerts: RadarAlert[];
};

export type RadarPayload = {
  last_tick_at: string | null;
  games: RadarGame[];
};

export type RadarFilter = "all" | "live" | "alerts";

const CLOCK = /^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$/i;
const DISPLAY_CLOCK = /^(\d{1,3}):(\d{2})(?:\.\d+)?$/;

export function isRadarPayload(value: unknown): value is RadarPayload {
  if (!value || typeof value !== "object") return false;
  const games = (value as { games?: unknown }).games;
  return Array.isArray(games);
}

/** `PT05M42.00S` and ESPN's `5:42` both become `5:42`. Blank or unknown clocks return null. */
export function formatGameClock(clock: string): string | null {
  const trimmed = clock.trim();
  const match = CLOCK.exec(trimmed);
  if (match) {
    const hours = Number(match[1] ?? 0);
    const minutes = Number(match[2] ?? 0) + hours * 60;
    const seconds = Math.floor(Number(match[3] ?? 0));
    if (!Number.isFinite(minutes) || !Number.isFinite(seconds)) return null;
    return `${minutes}:${String(seconds).padStart(2, "0")}`;
  }
  const display = DISPLAY_CLOCK.exec(trimmed);
  if (!display) return null;
  return `${Number(display[1])}:${display[2]}`;
}

export function formatStatus(game: Pick<RadarGame, "game_status" | "period" | "clock">): string {
  if (game.game_status === 1) return "Scheduled";
  if (game.game_status === 3) return "Final";
  const period = game.period <= 0 ? "Live" : game.period <= 4 ? `Q${game.period}` : game.period === 5 ? "OT" : `OT${game.period - 4}`;
  const clock = formatGameClock(game.clock);
  return clock ? `${period} ${clock}` : period;
}

export function formatSpread(favorite: string | null, spread: number | null): string | null {
  if (!favorite || spread === null || Number.isNaN(spread)) return null;
  const rounded = Math.round(spread * 10) / 10;
  const text = Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1);
  return `Pre: ${favorite} ${text}`;
}

/** The offer when Kalshi sent one, otherwise the bid. */
export function kalshiCents(bid: number | null | undefined, ask: number | null | undefined): number | null {
  if (typeof ask === "number" && Number.isFinite(ask)) return Math.round(ask);
  if (typeof bid === "number" && Number.isFinite(bid)) return Math.round(bid);
  return null;
}

export function kalshiPill(tricode: string, bid: number | null | undefined, ask: number | null | undefined): string | null {
  const cents = kalshiCents(bid, ask);
  if (cents === null) return null;
  return `${tricode} ${cents}¢`;
}

export function alertBadge(ruleType: string): string {
  if (ruleType === "BUY_LOW_FAV") return "BUY-LOW FAV";
  if (ruleType === "SCORING_RUN") return "SCORING RUN";
  return ruleType;
}

export function matchesFilter(game: RadarGame, filter: RadarFilter): boolean {
  if (filter === "live") return game.game_status === 2;
  if (filter === "alerts") return game.alerts.length > 0;
  return true;
}

const THREE_LINE = /^(\d+)\/(\d+)\s+\((\d+(?:\.\d+)?)%\)$/;

/** Cold at 25% or under, hot at 45% or over, once a team has taken at least 4 threes. */
export function threePointTone(line: string): "hot" | "cold" | "neutral" {
  const match = THREE_LINE.exec(line.trim());
  if (!match) return "neutral";
  const attempts = Number(match[2]);
  const pct = Number(match[3]);
  if (attempts < 4) return "neutral";
  if (pct <= 25) return "cold";
  if (pct >= 45) return "hot";
  return "neutral";
}

const TAG_LABEL: Record<string, { label: string; tone: "surging" | "paper" | "slump" }> = {
  SURGING: { label: "SURGING", tone: "surging" },
  PAPER_TIGER: { label: "PAPER TIGER", tone: "paper" },
  SLUMPING: { label: "SLUMPING", tone: "slump" },
};

/** Compact form line under a tricode. STEADY drops the tag. Empty when there is nothing to show. */
export function teamMeta(state: TeamState | null | undefined): TeamMeta | null {
  if (!state) return null;
  const known = TAG_LABEL[state.state_tag];
  const ats = state.ats_record ? `${state.ats_record} ATS` : null;
  const roi = formatRoi(state.ats_roi_pct);
  if (!known && !ats && !roi) return null;
  return {
    tag: known?.label ?? null,
    tagTone: known?.tone ?? null,
    ats,
    roi,
    roiTone: roiTone(state.ats_roi_pct),
  };
}

function formatRoi(roi: number | null): string | null {
  if (roi === null || Number.isNaN(roi)) return null;
  const rounded = Math.round(roi * 10) / 10;
  const body = rounded.toFixed(1);
  return `(${rounded > 0 ? "+" : ""}${body}%)`;
}

function roiTone(roi: number | null): "hot" | "cold" | "neutral" {
  if (roi === null || Number.isNaN(roi)) return "neutral";
  if (roi >= 5) return "hot";
  if (roi <= -5) return "cold";
  return "neutral";
}

/** True when the saved pregame favorite is live and behind, by any margin. */
export function favoriteIsTrailing(game: Pick<RadarGame, "game_status" | "pregame_favorite" | "away_team" | "home_team" | "away_score" | "home_score">): boolean {
  if (game.game_status !== 2 || !game.pregame_favorite) return false;
  const favorite = canonicalTeam(game.pregame_favorite);
  if (favorite === canonicalTeam(game.home_team)) return game.home_score < game.away_score;
  if (favorite === canonicalTeam(game.away_team)) return game.away_score < game.home_score;
  return false;
}

const TEAM_ALIASES: Record<string, string> = {
  GS: "GSW",
  NY: "NYK",
  NO: "NOP",
  UTAH: "UTA",
  WSH: "WAS",
  SA: "SAS",
  PHO: "PHX",
  BRK: "BKN",
  CHO: "CHA",
  NOR: "NOP",
};

/** ESPN and NBA tricodes for the same club compare equal. */
export function canonicalTeam(tricode: string): string {
  const key = tricode.trim().toUpperCase();
  return TEAM_ALIASES[key] ?? key;
}
