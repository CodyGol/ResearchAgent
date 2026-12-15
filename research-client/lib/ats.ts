/** 2026–27 ATS leaderboard. Numbers come from GET /api/team-state. */

export type TeamRow = {
  team_abbr: string;
  team_name: string;
  wins: number | null;
  losses: number | null;
  ties?: number | null;
  win_pct: number | null;
  point_diff: number | null;
  streak: string;
  l10_wins: number | null;
  l10_losses: number | null;
  ats_wins: number | null;
  ats_losses: number | null;
  ats_pushes: number | null;
  ats_win_pct: number | null;
  ats_margin: number | null;
  ats_roi_pct: number | null;
  back_net_units: number | null;
  fade_net_units: number | null;
  fade_roi_pct: number | null;
  state_tag: string;
  updated_at: string | null;
};

export type TeamStatePayload = {
  updated_at: string | null;
  teams: TeamRow[];
};

export type BoardMode = "back" | "fade";
export type SortKey = "team" | "wl" | "form" | "ats" | "cover" | "margin" | "units" | "roi";
export type SortDir = "asc" | "desc";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function isTeamStatePayload(value: unknown): value is TeamStatePayload {
  if (!value || typeof value !== "object") return false;
  return Array.isArray((value as { teams?: unknown }).teams);
}

export function formatUpdated(iso: string | null): string {
  if (!iso) return "Not synced";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Not synced";
  const minute = String(date.getUTCMinutes()).padStart(2, "0");
  return `${MONTHS[date.getUTCMonth()]} ${date.getUTCDate()}, ${date.getUTCHours()}:${minute} UTC`;
}

export function formatSigned(value: number | null, digits: number): string {
  if (value === null || Number.isNaN(value)) return "—";
  const text = value.toFixed(digits);
  return value > 0 ? `+${text}` : text;
}

export function formatRoi(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${formatSigned(value, 1)}%`;
}

export function formatCover(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${value.toFixed(1)}%`;
}

export function formatRecord(team: Pick<TeamRow, "ats_wins" | "ats_losses" | "ats_pushes">): string {
  if (team.ats_wins === null || team.ats_losses === null) return "—";
  return `${team.ats_wins}-${team.ats_losses}-${team.ats_pushes ?? 0}`;
}

export function formatWinLoss(team: Pick<TeamRow, "wins" | "losses" | "ties">): string {
  if (team.wins === null || team.losses === null) return "—";
  if ((team.ties ?? 0) > 0) return `${team.wins}-${team.losses}-${team.ties}`;
  return `${team.wins}–${team.losses}`;
}

export function formatForm(team: Pick<TeamRow, "l10_wins" | "l10_losses" | "streak">): string {
  const l10 = team.l10_wins === null || team.l10_losses === null ? "" : `${team.l10_wins}-${team.l10_losses}`;
  const streak = team.streak.trim();
  if (l10 && streak) return `${l10} · ${streak}`;
  return l10 || streak || "—";
}

export function roiOf(team: TeamRow, mode: BoardMode): number | null {
  return mode === "fade" ? team.fade_roi_pct : team.ats_roi_pct;
}

export function unitsOf(team: TeamRow, mode: BoardMode): number | null {
  return mode === "fade" ? team.fade_net_units : team.back_net_units;
}

export function roiTone(value: number | null): "hot" | "cold" | "neutral" {
  if (value === null || Number.isNaN(value)) return "neutral";
  if (value >= 5) return "hot";
  if (value <= -5) return "cold";
  return "neutral";
}

export function outlierCount(teams: TeamRow[]): number {
  return teams.filter((team) => team.state_tag === "SURGING" || team.state_tag === "PAPER_TIGER").length;
}

export function bestTeam(teams: TeamRow[], mode: BoardMode): TeamRow | null {
  let best: TeamRow | null = null;
  let bestRoi = Number.NEGATIVE_INFINITY;
  for (const team of teams) {
    const roi = roiOf(team, mode);
    if (roi === null || roi <= bestRoi) continue;
    best = team;
    bestRoi = roi;
  }
  return best;
}

export function sortTeams(teams: TeamRow[], mode: BoardMode, key: SortKey, dir: SortDir): TeamRow[] {
  const copy = [...teams];
  copy.sort((left, right) => compareTeams(left, right, mode, key, dir) || left.team_abbr.localeCompare(right.team_abbr));
  return copy;
}

function compareTeams(left: TeamRow, right: TeamRow, mode: BoardMode, key: SortKey, dir: SortDir): number {
  if (key === "team") {
    const order = left.team_abbr.localeCompare(right.team_abbr);
    return dir === "asc" ? order : -order;
  }
  return compareNum(sortValue(left, mode, key), sortValue(right, mode, key), dir);
}

function sortValue(team: TeamRow, mode: BoardMode, key: SortKey): number | null {
  if (key === "wl") return team.wins;
  if (key === "form") return team.l10_wins;
  if (key === "ats") return team.ats_wins;
  if (key === "cover") return team.ats_win_pct;
  if (key === "margin") return team.ats_margin;
  if (key === "units") return unitsOf(team, mode);
  if (key === "roi") return roiOf(team, mode);
  return null;
}

function compareNum(left: number | null, right: number | null, dir: SortDir): number {
  if (left === null && right === null) return 0;
  if (left === null) return 1;
  if (right === null) return -1;
  return dir === "asc" ? left - right : right - left;
}
