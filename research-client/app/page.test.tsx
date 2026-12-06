import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Home from "@/app/page";
import type { NbaSlate, SlateGame } from "@/lib/nbaSlate";

function side(id: string, tricode: string, name: string): SlateGame["away"] {
  return {
    team_id: id,
    tricode,
    name,
    form_available: false,
    wins: null,
    losses: null,
    last_five: [],
    rest_days: null,
    back_to_back: null,
    games_counted: null,
  };
}

function game(id: string, leagueDate: string, tipoff: string, executable: boolean): SlateGame {
  return {
    official_game_id: id,
    league_date: leagueDate,
    tipoff,
    status: "scheduled",
    season_type: "Regular Season",
    away: side("hou", "HOU", "Houston Rockets"),
    home: side("uta", "UTA", "Utah Jazz"),
    home_score: null,
    away_score: null,
    market: {
      freshness: executable ? "in_window" : "unavailable",
      observed_at: null,
      consensus_home: executable ? "0.55000000" : null,
      consensus_away: executable ? "0.45000000" : null,
      book_count: executable ? 8 : 0,
      kalshi_home_ask: executable ? "0.5700" : null,
      kalshi_away_ask: executable ? "0.4500" : null,
      kalshi_observed_at: null,
    },
  };
}

const SLATE: NbaSlate = {
  refresh_enabled: false,
  schedule: {
    source: "nba.com",
    retrieved_at: "2026-12-04T21:21:54Z",
    coverage_start: "2026-10-03",
    coverage_end: "2027-04-11",
    games_listed: 3,
    games_omitted: 0,
    limitation: "This file is a snapshot, not a live feed.",
  },
  games: [
    game("0022601200", "2026-12-05", "2026-12-06T00:30:00Z", false),
    game("0022601210", "2026-12-06", "2026-12-06T20:30:00Z", true),
    game("0022601211", "2026-12-06", "2026-12-06T22:00:00Z", false),
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("homepage", () => {
  it("is NBA Market Edge on the Dec 6 slate with no research console", async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(new Response(JSON.stringify(SLATE), { status: 200, headers: { "Content-Type": "application/json" } })),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(await Home({ searchParams: Promise.resolve({}) }));

    await waitFor(() => expect(screen.getByTestId("game-slate")).toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledWith("/api/nba/games");
    expect(screen.getByRole("link", { name: "NBA Market Edge" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Sun, Dec 6, 2026");
    expect(screen.getByTestId("game-count")).toHaveTextContent("2 games");
    expect(screen.getByTestId("executable-count")).toHaveTextContent("1 with executable Kalshi books");
    expect(screen.queryByRole("button", { name: "Refresh slate" })).not.toBeInTheDocument();
    expect(screen.queryByText(/research/i)).not.toBeInTheDocument();
  });

  it("honours ?date= when it is a valid slate date", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(JSON.stringify(SLATE), { status: 200 }))),
    );
    render(await Home({ searchParams: Promise.resolve({ date: "2026-12-05" }) }));
    await waitFor(() => expect(screen.getByTestId("game-slate")).toBeInTheDocument());
    expect(screen.getByTestId("header-date")).toHaveTextContent("Sat, Dec 5, 2026");
    expect(screen.getByTestId("game-count")).toHaveTextContent("1 game");
  });

  it("shows the HTTP status when the games proxy fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(new Response(JSON.stringify({ error: "Backend unavailable" }), { status: 502 }))),
    );
    render(await Home({ searchParams: Promise.resolve({}) }));
    expect(await screen.findByTestId("slate-error")).toHaveTextContent("HTTP 502: Backend unavailable");
  });
});
