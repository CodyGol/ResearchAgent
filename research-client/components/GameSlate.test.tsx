import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GameSlate } from "@/components/GameSlate";
import { GameSlateScreen } from "@/components/GameSlateScreen";
import type { NbaSlate, SlateGame } from "@/lib/nbaSlate";

const ZONE = "America/New_York";

function game(overrides: Partial<SlateGame> = {}): SlateGame {
  return {
    official_game_id: "0022601202",
    league_date: "2026-12-04",
    tipoff: "2026-12-05T00:00:00Z",
    status: "scheduled",
    season_type: "Regular Season",
    away: team("bos", "BOS", "Boston Celtics", 12, 7),
    home: team("atl", "ATL", "Atlanta Hawks", null, null, false),
    home_score: null,
    away_score: null,
    market: {
      freshness: "unavailable",
      observed_at: null,
      consensus_home: null,
      consensus_away: null,
      book_count: 0,
      kalshi_home_ask: null,
      kalshi_away_ask: null,
      kalshi_observed_at: null,
    },
    ...overrides,
  };
}

function team(
  id: string,
  tricode: string,
  name: string,
  wins: number | null,
  losses: number | null,
  available = true,
): SlateGame["away"] {
  return {
    team_id: id,
    tricode,
    name,
    form_available: available,
    wins,
    losses,
    last_five: available && wins != null ? ["W", "L"] : [],
    rest_days: available && wins != null ? 1 : null,
    back_to_back: available && wins != null ? true : null,
    games_counted: available ? (wins == null ? 0 : 19) : null,
  };
}

function slate(games: SlateGame[], refreshEnabled = true): NbaSlate {
  return {
    refresh_enabled: refreshEnabled,
    schedule: {
      source: "https://www.nba.com/games?date={league_date}",
      retrieved_at: "2026-12-04T21:21:54Z",
      coverage_start: "2026-10-03",
      coverage_end: "2027-04-11",
      games_listed: games.length,
      games_omitted: 1,
      limitation: "This file is a snapshot, not a live feed.",
    },
    games,
  };
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("NBA games slate", () => {
  it("filters upcoming and completed games, formats local time, and links to the game", async () => {
    const body = slate([
      game(),
      game({
        official_game_id: "0022600340",
        league_date: "2026-12-03",
        tipoff: "2026-12-04T03:00:00Z",
        status: "final",
        away: team("uta", "UTA", "Utah Jazz", 5, 17),
        home: team("por", "POR", "Portland Trail Blazers", 14, 7),
        home_score: 118,
        away_score: 109,
        market: {
          freshness: "in_window",
          observed_at: "2026-12-04T02:44:50Z",
          consensus_home: "0.77617368",
          consensus_away: "0.22382632",
          book_count: 9,
          kalshi_home_ask: "0.7900",
          kalshi_away_ask: "0.2200",
          kalshi_observed_at: "2026-12-04T02:44:50Z",
        },
      }),
      game({
        official_game_id: "0022600337",
        status: "final",
        away: team("was", "WAS", "Washington Wizards", 3, 16),
        home: team("mia", "MIA", "Miami Heat", 12, 8),
        market: {
          freshness: "outside_window",
          observed_at: "2026-12-03T19:52:55Z",
          consensus_home: null,
          consensus_away: null,
          book_count: 0,
          kalshi_home_ask: null,
          kalshi_away_ask: null,
          kalshi_observed_at: null,
        },
      }),
    ]);
    render(<GameSlateScreen timeZone={ZONE} load={() => Promise.resolve(jsonResponse(body))} />);
    await waitFor(() => expect(screen.getByTestId("game-slate")).toBeInTheDocument());
    expect(screen.getByText(/Dec 4, 7:00 PM/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Boston Celtics at Atlanta Hawks/ })).toHaveAttribute("href", "/games/0022601202");
    expect(screen.getByText("No market")).toBeInTheDocument();
    expect(screen.getByText(/Record unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/B2B/)).toBeInTheDocument();
    expect(screen.queryByText("0.77617368")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Completed" }));
    expect(screen.getByRole("link", { name: /Utah Jazz at Portland Trail Blazers/ })).toHaveAttribute("href", "/games/0022600340");
    expect(screen.getByText(/Consensus 0.77617368/)).toBeInTheDocument();
    expect(screen.getByText(/Kalshi home 0.7900/)).toBeInTheDocument();
    const outside = screen.getByText("Outside window");
    expect(outside).toHaveAttribute("data-freshness", "outside_window");
    expect(screen.queryByText("0.78775940")).not.toBeInTheDocument();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search teams" }), { target: { value: "portland" } });
    expect(screen.getByRole("link", { name: /Portland Trail Blazers/ })).toBeInTheDocument();
    expect(screen.queryByText("Outside window")).not.toBeInTheDocument();
  });

  it("confirms the credit, shows a loading state, then the refresh summary", async () => {
    let release: (value: {
      ok: boolean;
      finals_added: number;
      games_priced: number;
      odds_credits_used: number;
      credits_remaining: number;
      last_refreshed_at: string;
      warnings: string[];
      errors: string[];
    }) => void = () => {};
    const pending = new Promise<Parameters<typeof release>[0]>((resolve) => {
      release = resolve;
    });
    render(<GameSlate slate={slate([game()])} timeZone={ZONE} refresh={() => pending} />);
    fireEvent.click(screen.getByRole("button", { name: "Refresh slate" }));
    expect(screen.getByText("Uses 1 Odds API credit")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use 1 credit" }));
    expect(screen.getByText("Refreshing slate…")).toBeInTheDocument();
    release({
      ok: true,
      finals_added: 1,
      games_priced: 2,
      odds_credits_used: 1,
      credits_remaining: 496,
      last_refreshed_at: "2026-12-04T21:00:00Z",
      warnings: [],
      errors: [],
    });
    await waitFor(() => expect(screen.getByTestId("refresh-summary")).toHaveTextContent("2026-12-04T21:00:00Z"));
    expect(screen.getByTestId("refresh-summary")).toHaveTextContent("Finals added 1");
    expect(screen.getByTestId("refresh-summary")).toHaveTextContent("Odds credits used 1");
  });

  it("hides the refresh button when the backend reports a read-only deployment", () => {
    const { unmount } = render(<GameSlate slate={slate([game()], false)} timeZone={ZONE} />);
    expect(screen.queryByRole("button", { name: "Refresh slate" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upcoming" })).toBeInTheDocument();
    unmount();
    const missing = slate([game()]);
    delete missing.refresh_enabled;
    render(<GameSlate slate={missing} timeZone={ZONE} />);
    expect(screen.queryByRole("button", { name: "Refresh slate" })).not.toBeInTheDocument();
  });

  it("shows an outside-window snapshot beside the badge and leaves consensus empty", () => {
    render(
      <GameSlate
        slate={slate([
          game({
            status: "final",
            market: {
              freshness: "outside_window",
              observed_at: "2026-12-03T19:52:55Z",
              consensus_home: null,
              consensus_away: null,
              book_count: 0,
              kalshi_home_ask: null,
              kalshi_away_ask: null,
              kalshi_observed_at: null,
              latest_home: "0.61000000",
              latest_away: "0.39000000",
              latest_window: "before_window",
            },
          }),
        ])}
        timeZone={ZONE}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Completed" }));
    const line = screen.getByText(/Latest observed 0.61000000/);
    expect(line).toHaveAttribute("data-freshness", "outside_window");
    expect(line).toHaveTextContent("manual snapshot");
    expect(screen.queryByText(/Consensus 0.61000000/)).not.toBeInTheDocument();
  });
});
