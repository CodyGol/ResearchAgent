/** NBA ATS screener and the team ticker. Numbers come from the history and screener reads. */

export type ScreenerTeam = {
  team_abbr: string;
  team_name: string;
  series: number[];
  ats_wins: number | null;
  ats_losses: number | null;
  ats_pushes: number | null;
  ats_roi_pct: number | null;
  l10_wins: number | null;
  l10_losses: number | null;
  l5_wins?: number | null;
  l5_losses?: number | null;
  state_tag: string;
  home_series: number[];
  away_series: number[];
  home_ats: AtsSplit;
  away_ats: AtsSplit;
  tonight_opponent: string | null;
  tonight_spread: number | null;
  tonight_kalshi: number | null;
  tonight_home: boolean | null;
};

export type ScreenerPayload = {
  updated_at: string | null;
  teams: ScreenerTeam[];
};

export type AtsGame = {
  date: string;
  opponent: string;
  location: "HOME" | "AWAY" | "NEUTRAL";
  home: boolean | null;
  spread: number | null;
  team_score: number | null;
  opp_score: number | null;
  result: string;
  ats_margin: number | null;
  units: number;
  cumulative: number;
};

export type AtsSplit = {
  wins: number;
  losses: number;
  pushes: number;
  roi_pct: number | null;
  units: number | null;
};

export type LocationFilter = "ALL" | "HOME" | "AWAY";
export type League = "nba" | "nfl";

export type TeamHistory = {
  team_abbr: string;
  team_name: string;
  ats_roi_pct: number | null;
  cumulative_units: number | null;
  state_tag: string;
  next_game: { opponent: string; spread: number | null; kalshi: number | null; home: boolean | null } | null;
  season_ats: AtsSplit;
  l10: AtsSplit;
  home_ats: AtsSplit;
  away_ats: AtsSplit;
  fav_ats: AtsSplit;
  dog_ats: AtsSplit;
  avg_margin: number | null;
  games: AtsGame[];
};

export type RegimeFilter = "ALL" | "SURGING" | "COLD" | "PAPER_TIGER" | "TONIGHT";

export function isScreenerPayload(value: unknown): value is ScreenerPayload {
  return Boolean(value && typeof value === "object" && Array.isArray((value as { teams?: unknown }).teams));
}

export function isTeamHistory(value: unknown): value is TeamHistory {
  return Boolean(value && typeof value === "object" && Array.isArray((value as { games?: unknown }).games));
}

export function matchesRegime(team: ScreenerTeam, regime: RegimeFilter): boolean {
  if (regime === "ALL") return true;
  if (regime === "TONIGHT") return Boolean(team.tonight_opponent);
  if (regime === "COLD") return team.state_tag === "SLUMPING";
  return team.state_tag === regime;
}

export function formatSigned(value: number | null, digits: number): string {
  if (value === null || Number.isNaN(value)) return "—";
  const text = value.toFixed(digits);
  return value > 0 ? `+${text}` : text;
}

export function formatRecord(wins: number | null, losses: number | null, pushes = 0): string {
  if (wins === null || losses === null) return "—";
  return pushes > 0 ? `${wins}-${losses}-${pushes}` : `${wins}-${losses}`;
}

export function formatSplit(split: AtsSplit): string {
  return split.pushes > 0 ? `${split.wins}-${split.losses}-${split.pushes}` : `${split.wins}-${split.losses}`;
}

export function formatAtsLine(split: AtsSplit): string {
  const roi = split.roi_pct === null || Number.isNaN(split.roi_pct) ? "—" : `${formatSigned(split.roi_pct, 1)}%`;
  return `${formatSplit(split)} · ${roi}`;
}

export function withCumulative(games: AtsGame[]): AtsGame[] {
  let running = 0;
  return games.map((game) => {
    running += game.units;
    return { ...game, cumulative: Math.round(running * 100) / 100 };
  });
}

export function viewedSplit(team: ScreenerTeam, split: LocationFilter): {
  series: number[];
  wins: number | null;
  losses: number | null;
  pushes: number;
  roi: number | null;
  units: number | null;
} {
  if (split === "HOME" || split === "AWAY") {
    const record = split === "HOME" ? team.home_ats : team.away_ats;
    return {
      series: split === "HOME" ? team.home_series : team.away_series,
      wins: record.wins,
      losses: record.losses,
      pushes: record.pushes,
      roi: record.roi_pct,
      units: record.units,
    };
  }
  return {
    series: team.series,
    wins: team.ats_wins,
    losses: team.ats_losses,
    pushes: team.ats_pushes ?? 0,
    roi: team.ats_roi_pct,
    units: team.series.length ? team.series[team.series.length - 1] : null,
  };
}

export function recentRecord(team: ScreenerTeam, league: League): { wins: number | null; losses: number | null } {
  if (league === "nfl") return { wins: team.l5_wins ?? null, losses: team.l5_losses ?? null };
  return { wins: team.l10_wins, losses: team.l10_losses };
}

export function formatCents(price: number | null): string | null {
  if (price === null || Number.isNaN(price)) return null;
  return `${Math.round(price * 100)}¢`;
}

export function formatTipDate(iso: string): string {
  const [year, month, day] = iso.split("-").map(Number);
  if (!year || !month || !day) return iso;
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, day)));
}

export function regimeLabel(tag: string): string {
  if (tag === "SLUMPING") return "COLD";
  if (tag === "PAPER_TIGER") return "PAPER TIGER";
  return tag;
}
