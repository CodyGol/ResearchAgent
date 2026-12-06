import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GameCard } from "@/components/GameCard";
import type { MatchupSummary } from "@/lib/nbaMatchup";
import type { SlateGame } from "@/lib/nbaSlate";

const ZONE = "America/Los_Angeles";

function team(id: string, tricode: string, name: string): SlateGame["away"] {
  return {
    team_id: id,
    tricode,
    name,
    form_available: true,
    wins: 12,
    losses: 7,
    last_five: ["W", "L"],
    rest_days: 1,
    back_to_back: true,
    games_counted: 19,
  };
}

function game(summary?: MatchupSummary | null): SlateGame {
  return {
    official_game_id: "0022601202",
    league_date: "2026-12-06",
    tipoff: "2026-12-06T20:30:00Z",
    status: "scheduled",
    season_type: "Regular Season",
    away: team("bos", "BOS", "Boston Celtics"),
    home: team("atl", "ATL", "Atlanta Hawks"),
    home_score: null,
    away_score: null,
    market: {
      freshness: "in_window",
      observed_at: "2026-12-06T20:12:00Z",
      consensus_home: "0.65000000",
      consensus_away: "0.35000000",
      book_count: 9,
      kalshi_home_ask: "0.6600",
      kalshi_away_ask: "0.3600",
      kalshi_observed_at: "2026-12-06T20:12:20Z",
      kalshi_home_fee: "0.0158",
      kalshi_away_fee: "0.0162",
      kalshi_fee_multiplier: "1",
    },
    ...(summary === undefined ? {} : { matchup_summary: summary }),
  };
}

const QUIET = { rest_days: 1, is_b2b: false, is_3_in_4: false };

function summary(overrides: Partial<MatchupSummary> = {}): MatchupSummary {
  return {
    schedule: { away: QUIET, home: QUIET, rest_edge: 0 },
    line_movement: {
      open_home_prob: "0.61000000",
      current_home_prob: "0.65000000",
      home_prob_delta: "0.04000000",
      observation_count: 3,
      first_observed_at: "2026-12-05T15:00:00Z",
      last_observed_at: "2026-12-06T18:00:00Z",
    },
    injury_summary: {
      away: { out_count: 2, doubtful_count: 0, questionable_count: 1, notable_players: ["Jaylen Brown"] },
      home: null,
    },
    ...overrides,
  };
}

describe("GameCard matchup context", () => {
  it("keeps consensus, Kalshi ask, and net edge while adding movement under the home consensus", () => {
    render(<GameCard game={game(summary())} timeZone={ZONE} />);
    expect(screen.getByTestId("consensus-home")).toHaveTextContent("65.0%");
    expect(screen.getByTestId("ask-home")).toHaveTextContent("66.0¢");
    expect(screen.getByTestId("net-home")).toHaveTextContent("-2.6 pp");
    expect(screen.getByTestId("net-breakdown-home")).toHaveTextContent("-1.0 pp gross − 1.6 pp est. fee");
    const movement = screen.getByTestId("movement");
    expect(movement).toHaveTextContent("Open 61% → 65%");
    expect(movement).toHaveAttribute("data-direction", "up");
    expect(screen.getByTestId("consensus-home")).toContainElement(movement);
  });

  it("hides movement below the observation or size threshold", () => {
    const base = summary().line_movement!;
    const { rerender } = render(<GameCard game={game(summary({ line_movement: { ...base, observation_count: 1 } }))} timeZone={ZONE} />);
    expect(screen.queryByTestId("movement")).toBeNull();
    rerender(<GameCard game={game(summary({ line_movement: { ...base, home_prob_delta: "0.0050" } }))} timeZone={ZONE} />);
    expect(screen.queryByTestId("movement")).toBeNull();
  });

  it("shows B2B, 3-in-4, and Rest +N pills only beside the affected team", () => {
    const schedule = {
      away: { rest_days: 0, is_b2b: true, is_3_in_4: true },
      home: { rest_days: 2, is_b2b: false, is_3_in_4: false },
      rest_edge: 2,
    };
    render(<GameCard game={game(summary({ schedule }))} timeZone={ZONE} />);
    expect(screen.getByTestId("rest-away")).toHaveTextContent("B2B");
    expect(screen.getByTestId("rest-away")).toHaveTextContent("3-in-4");
    expect(screen.getByTestId("rest-away")).not.toHaveTextContent("Rest +");
    expect(screen.getByTestId("rest-home")).toHaveTextContent("Rest +2");
    expect(screen.getByTestId("rest-home")).not.toHaveTextContent("B2B");
  });

  it("shows no rest pills for an ordinary schedule and drops the inline B2B text", () => {
    render(<GameCard game={game(summary())} timeZone={ZONE} />);
    expect(screen.queryByTestId("rest-away")).toBeNull();
    expect(screen.queryByTestId("rest-home")).toBeNull();
    expect(screen.queryByText(/B2B/)).toBeNull();
  });

  it("shows a compact injury flag with counts only, never player names, and hides it when the side has no data", () => {
    render(<GameCard game={game(summary())} timeZone={ZONE} />);
    expect(screen.getByTestId("injury-away")).toHaveTextContent("2 OUT · 1 Q");
    expect(screen.getByTestId("injury-away").textContent).toBe("2 OUT · 1 Q");
    expect(screen.getByTestId("injury-away")).not.toHaveAttribute("title");
    expect(screen.getByRole("link").textContent).not.toContain("Jaylen Brown");
    expect(screen.queryByTestId("injury-home")).toBeNull();
  });

  it("leads each team row with the tricode, hides the full name on narrow screens, and puts record and form underneath", () => {
    render(<GameCard game={game(summary())} timeZone={ZONE} />);
    const name = screen.getByText("Boston Celtics", { selector: "span" });
    expect(name).toHaveClass("hidden", "sm:inline");
    expect(screen.getByText("BOS")).toBeInTheDocument();
    expect(screen.getAllByText("12-7 · WL")).toHaveLength(2); // both teams: record · last five, no spaces
    expect(screen.getByRole("link").textContent).not.toMatch(/W L/);
  });

  it("ends with exactly one single-line status strip", () => {
    render(<GameCard game={game(summary())} timeZone={ZONE} />);
    const strip = screen.getByTestId("kalshi-state");
    expect(strip.querySelectorAll("p, br")).toHaveLength(0);
    expect(strip.lastElementChild).toHaveClass("truncate");
    expect(strip.textContent).toBe("Executable Kalshi book · pregame window · 9 books");
    expect(strip).toHaveClass("text-emerald-300");
    expect(screen.queryByTestId("pre-window-note")).toBeNull();
    expect(screen.queryByText(/books in consensus/)).toBeNull();
  });

  it("renders cleanly against an older backend with no matchup_summary", () => {
    render(<GameCard game={game()} timeZone={ZONE} />);
    expect(screen.getByTestId("consensus-home")).toHaveTextContent("65.0%");
    expect(screen.queryByTestId("movement")).toBeNull();
    expect(screen.queryByTestId("injury-away")).toBeNull();
    expect(screen.getAllByText(/B2B/).length).toBeGreaterThan(0);
  });

  it("renders cleanly when every summary part is null", () => {
    render(<GameCard game={game({ schedule: null, line_movement: null, injury_summary: null })} timeZone={ZONE} />);
    expect(screen.queryByTestId("movement")).toBeNull();
    expect(screen.queryByTestId("injury-home")).toBeNull();
    expect(screen.queryByTestId("rest-home")).toBeNull();
  });
});
