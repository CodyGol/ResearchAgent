/** A radar alert kept for 48 hours, including after the game is final. */

export type RadarSignal = {
  id: number;
  game_id: string;
  alert_type: string;
  team_abbr: string;
  opponent_abbr: string;
  pregame_spread: number | null;
  trigger_score: string;
  trigger_clock: string;
  current_score: string | null;
  game_status: number | null;
  state_tag: string | null;
  ats_roi_pct: number | null;
  outcome: "COVERED" | "WON" | "LOST" | "PUSH" | null;
  created_at: string;
};

const TAGS: Record<string, string> = {
  SURGING: "SURGING",
  PAPER_TIGER: "PAPER TIGER",
  SLUMPING: "SLUMPING",
  STEADY: "STEADY",
};

export function isRadarSignalList(value: unknown): value is RadarSignal[] {
  return Array.isArray(value);
}

export function formatSignalTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" }).format(date);
  const time = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" }).format(date);
  return `${day} · ${time}`;
}

export function formatTeamSpread(abbr: string, spread: number | null): string {
  if (spread === null || Number.isNaN(spread)) return abbr;
  const rounded = Math.round(spread * 10) / 10;
  const body = Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1);
  const signed = rounded > 0 ? `+${body}` : body;
  return `${abbr} ${signed}`;
}

export function formatSignalRoi(roi: number | null): string | null {
  if (roi === null || Number.isNaN(roi)) return null;
  const rounded = Math.round(roi * 10) / 10;
  const body = rounded.toFixed(1);
  return `${rounded > 0 ? "+" : ""}${body}% ROI`;
}

export function signalTag(tag: string | null): string | null {
  if (!tag) return null;
  return TAGS[tag] ?? tag;
}

export function triggerLine(signal: Pick<RadarSignal, "trigger_score" | "trigger_clock">): string {
  return [signal.trigger_score, signal.trigger_clock].filter(Boolean).join(" · ");
}

export function resultLine(signal: Pick<RadarSignal, "current_score" | "game_status">): string {
  if (!signal.current_score) return "—";
  if (signal.game_status === 3) return `Final: ${signal.current_score}`;
  return signal.current_score;
}
