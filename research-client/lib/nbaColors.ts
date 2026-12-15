import { canonicalTeam } from "@/lib/radar";

/** Visible primary (or secondary, when the primary disappears on a dark card) for all 30 clubs. */
const TEAM_COLORS: Record<string, string> = {
  ATL: "#E03A3E",
  BOS: "#007A33",
  BKN: "#FFFFFF",
  CHA: "#00788C",
  CHI: "#CE1141",
  CLE: "#860038",
  DAL: "#00538C",
  DEN: "#FEC524",
  DET: "#C8102E",
  GSW: "#1D428A",
  HOU: "#CE1141",
  IND: "#FDBB30",
  LAC: "#C8102E",
  LAL: "#552583",
  MEM: "#5D76A9",
  MIA: "#98002E",
  MIL: "#00471B",
  MIN: "#236192",
  NOP: "#C8102E",
  NYK: "#006BB6",
  OKC: "#007AC1",
  ORL: "#0077C0",
  PHI: "#006BB6",
  PHX: "#E56020",
  POR: "#E03A3E",
  SAC: "#5A2D81",
  SAS: "#C4CED4",
  TOR: "#CE1141",
  UTA: "#F9A01B",
  WAS: "#E31837",
};

/** Colors that stay visible on a dark card. NFL abbreviations are not run through NBA aliases. */
const NFL_COLORS: Record<string, string> = {
  ARI: "#97233F",
  ATL: "#A71930",
  BAL: "#9E7C0C",
  BUF: "#C60C30",
  CAR: "#0085CA",
  CHI: "#C83803",
  CIN: "#FB4F14",
  CLE: "#FF3C00",
  DAL: "#869397",
  DEN: "#FB4F14",
  DET: "#0076B6",
  GB: "#FFB612",
  HOU: "#A71930",
  IND: "#7BA1D0",
  JAX: "#D7A22A",
  KC: "#E31837",
  LAC: "#0080C6",
  LAR: "#FFA300",
  LV: "#A5ACAF",
  MIA: "#008E97",
  MIN: "#4F2683",
  NE: "#C60C30",
  NO: "#D3BC8D",
  NYG: "#A71930",
  NYJ: "#3D9970",
  PHI: "#5C8A7A",
  PIT: "#FFB612",
  SEA: "#69BE28",
  SF: "#AA0000",
  TB: "#D50A0A",
  TEN: "#4B92DB",
  WSH: "#FFB612",
};

export function teamColor(tricode: string, league: "nba" | "nfl" = "nba"): string {
  const key = tricode.trim().toUpperCase();
  if (league === "nfl") return NFL_COLORS[key] ?? "#71717A";
  return TEAM_COLORS[canonicalTeam(key)] ?? "#71717A";
}
