/**
 * Display formatting for the NBA views: human-readable timestamps, bookmaker names, sizes, and team codes.
 * Pure functions; nothing here changes a stored value or a calculation.
 */

const UNKNOWN = "—";

function parse(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function parts(date: Date, timeZone: string, options: Intl.DateTimeFormatOptions): Record<string, string> {
  const out: Record<string, string> = {};
  for (const part of new Intl.DateTimeFormat("en-US", { timeZone, ...options }).formatToParts(date)) {
    out[part.type] = part.value;
  }
  return out;
}

/** "1:30 AM PST" in the given zone. */
export function formatClockTime(value: string | null | undefined, timeZone: string): string {
  const date = parse(value);
  if (!date) return UNKNOWN;
  const p = parts(date, timeZone, { hour: "numeric", minute: "2-digit", hour12: true, timeZoneName: "short" });
  return `${p.hour}:${p.minute} ${p.dayPeriod} ${p.timeZoneName}`;
}

/** "Dec 6" in the given zone. */
export function formatMonthDay(value: string | null | undefined, timeZone: string): string {
  const date = parse(value);
  if (!date) return UNKNOWN;
  const p = parts(date, timeZone, { month: "short", day: "numeric" });
  return `${p.month} ${p.day}`;
}

/** "Dec 6 · 12:30 PM PST": the tip-off line in the hero. */
export function formatTipoff(value: string | null | undefined, timeZone: string): string {
  const date = parse(value);
  if (!date) return UNKNOWN;
  return `${formatMonthDay(value, timeZone)} · ${formatClockTime(value, timeZone)}`;
}

/** "Dec 6, 1:30 AM PST": an observation moment. */
export function formatMoment(value: string | null | undefined, timeZone: string): string {
  const date = parse(value);
  if (!date) return UNKNOWN;
  return `${formatMonthDay(value, timeZone)}, ${formatClockTime(value, timeZone)}`;
}

/** "Dec 1" from a league date ("2026-12-01"); the calendar date is not shifted by any zone. */
export function formatLeagueDay(leagueDate: string | null | undefined): string {
  if (!leagueDate || !/^\d{4}-\d{2}-\d{2}/.test(leagueDate)) return UNKNOWN;
  return formatMonthDay(`${leagueDate.slice(0, 10)}T12:00:00Z`, "UTC");
}

const BOOKMAKERS: Record<string, string> = {
  betmgm: "BetMGM",
  draftkings: "DraftKings",
  fanduel: "FanDuel",
  betonlineag: "BetOnline",
  betonline: "BetOnline",
  betrivers: "BetRivers",
  betus: "BetUS",
  bovada: "Bovada",
  lowvig: "LowVig",
  mybookieag: "MyBookie",
  mybookie: "MyBookie",
  williamhill_us: "Caesars",
  caesars: "Caesars",
  espnbet: "ESPN BET",
  fanatics: "Fanatics",
  hardrockbet: "Hard Rock Bet",
  pinnacle: "Pinnacle",
  bet365: "bet365",
  unibet_us: "Unibet",
  ballybet: "Bally Bet",
  superbook: "SuperBook",
};

/** "fanduel" -> "FanDuel". Unknown keys are title-cased from their snake_case form. */
export function bookmakerName(key: string): string {
  const known = BOOKMAKERS[key.toLowerCase()];
  if (known) return known;
  return key
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

/** "211,181": contract size without decimals. */
export function formatSize(value: string | number | null | undefined): string {
  if (value == null || value === "") return UNKNOWN;
  const n = Number(value);
  if (!Number.isFinite(n)) return UNKNOWN;
  return n.toLocaleString("en-US", { maximumFractionDigits: 0 });
}

const TRICODES: Record<string, string> = {
  "Atlanta Hawks": "ATL",
  "Boston Celtics": "BOS",
  "Brooklyn Nets": "BKN",
  "Charlotte Hornets": "CHA",
  "Chicago Bulls": "CHI",
  "Cleveland Cavaliers": "CLE",
  "Dallas Mavericks": "DAL",
  "Denver Nuggets": "DEN",
  "Detroit Pistons": "DET",
  "Golden State Warriors": "GSW",
  "Houston Rockets": "HOU",
  "Indiana Pacers": "IND",
  "Los Angeles Clippers": "LAC",
  "Los Angeles Lakers": "LAL",
  "Memphis Grizzlies": "MEM",
  "Miami Heat": "MIA",
  "Milwaukee Bucks": "MIL",
  "Minnesota Timberwolves": "MIN",
  "New Orleans Pelicans": "NOP",
  "New York Knicks": "NYK",
  "Oklahoma City Thunder": "OKC",
  "Orlando Magic": "ORL",
  "Philadelphia 76ers": "PHI",
  "Phoenix Suns": "PHX",
  "Portland Trail Blazers": "POR",
  "Sacramento Kings": "SAC",
  "San Antonio Spurs": "SAS",
  "Toronto Raptors": "TOR",
  "Utah Jazz": "UTA",
  "Washington Wizards": "WAS",
};

/** "Sacramento Kings" -> "SAC"; an unrecognised name is returned as written. */
export function teamCode(name: string | null | undefined): string {
  if (!name) return UNKNOWN;
  return TRICODES[name] ?? name;
}

/** ["W","L","L"] -> "WLL". */
export function formatForm(lastFive: readonly string[] | null | undefined): string | null {
  return lastFive && lastFive.length > 0 ? lastFive.join("") : null;
}
