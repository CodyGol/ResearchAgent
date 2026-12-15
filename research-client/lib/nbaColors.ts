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

export function teamColor(tricode: string): string {
  return TEAM_COLORS[canonicalTeam(tricode)] ?? "#71717A";
}
