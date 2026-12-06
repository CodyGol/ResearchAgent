import { render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GameScreen } from "@/components/GameScreen";
import type { NbaGameView } from "@/lib/nbaGame";

const ZONE = "America/Los_Angeles";

function view(overrides: Partial<NbaGameView> = {}): NbaGameView {
  const base: NbaGameView = {
    game: {
      official_game_id: "0022600340",
      away_name: "Utah Jazz",
      home_name: "Portland Trail Blazers",
      league_date: "2026-12-03",
      tipoff: "2026-12-04T03:00:00Z",
      status: "final",
      home_score: 118,
      away_score: 109,
    },
    teams: {
      away: side("uta", "UTA", "Utah Jazz", ["L", "W"], 1, true, 9, 9),
      home: side("por", "POR", "Portland Trail Blazers", ["W", "W"], 2, false),
    },
    markets: {
      moneylines: [
        {
          bookmaker: "fanduel",
          home_american: -400,
          away_american: 310,
          home_no_vig: "0.7700",
          away_no_vig: "0.2300",
          status: "valid",
          window: "inside",
          included_in_consensus: true,
          bookmaker_updated_at: "2026-12-04T02:44:00Z",
          observed_at: "2026-12-04T02:44:50Z",
        },
        {
          bookmaker: "draftkings",
          home_american: -380,
          away_american: 300,
          home_no_vig: "0.7600",
          away_no_vig: "0.2400",
          status: "valid",
          window: "before_window",
          included_in_consensus: false,
          bookmaker_updated_at: "2026-12-03T19:52:00Z",
          observed_at: "2026-12-03T19:52:55Z",
        },
      ],
      best_home: { bookmaker: "fanduel", american: -400 },
      best_away: { bookmaker: "fanduel", american: 310 },
      consensus: {
        available: true,
        reason: null,
        home_probability: "0.77617368",
        away_probability: "0.22382632",
        book_count: 1,
        bookmakers: ["fanduel"],
        method: "Unweighted mean of proportional no-vig home probabilities.",
        observed_at: "2026-12-04T02:44:50Z",
      },
      spreads: { available: false, reason: "No spread line or spread price is stored for this game." },
    },
    kalshi: [
      {
        ticker: "KXNBAGAME-26DEC03UTAPOR-POR",
        yes_team_id: "por",
        status: "valid",
        window: "inside",
        yes_bid: "0.7800",
        yes_ask: "0.7900",
        no_bid: "0.2100",
        no_ask: "0.2200",
        yes_ask_size: "211181.31",
        no_ask_size: "79523.31",
        last_trade_yes: "0.7900",
        last_trade_at: "2026-12-04T02:44:52.974532Z",
        observed_at: "2026-12-04T02:44:50Z",
        executable: true,
      },
    ],
    history: {
      away_recent: [],
      home_recent: [
        {
          league_date: "2026-12-01",
          opponent_name: "Utah Jazz",
          location: "away",
          points_scored: 110,
          points_allowed: 90,
          result: "W",
          identity_note: "Basketball Reference key, not an official NBA game id",
        },
      ],
      head_to_head: [],
    },
    model: {
      available: true,
      version: "nba-elo-v1",
      home_probability: "0.88358307",
      away_probability: "0.11641693",
      generated_at: "2026-12-04T02:44:50Z",
      window: "inside",
      status: "valid",
      label: "Model estimate from nba-elo-v1. Separate from the sportsbook consensus and from Kalshi.",
    },
    movement: [
      {
        observed_at: "2026-12-03T19:52:55Z",
        source_at: "2026-12-03T19:52:00Z",
        kind: "sportsbook",
        window: "before_window",
        status: "valid",
        label: "draftkings",
        classification: "outside_window",
      },
      {
        observed_at: "2026-12-04T02:44:50Z",
        source_at: "2026-12-04T02:44:00Z",
        kind: "sportsbook",
        window: "inside",
        status: "valid",
        label: "fanduel",
        classification: "in_window",
      },
    ],
    notes: [],
  };
  return { ...base, ...overrides };
}

function side(
  id: string,
  tricode: string,
  name: string,
  lastFive: string[],
  rest: number,
  backToBack: boolean,
  wins = 10,
  losses = 8,
) {
  return {
    team_id: id,
    tricode,
    name,
    season_start_year: 2026,
    record: {
      wins,
      losses,
      points_scored: 2000,
      points_allowed: 1980,
      home_wins: 6,
      home_losses: 3,
      away_wins: 4,
      away_losses: 5,
    },
    last_five: lastFive,
    last_ten: [],
    rest_days: rest,
    back_to_back: backToBack,
    games_counted: 18,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("NBA game detail", () => {
  it("renders stored prices, form, and the model as separate sections", async () => {
    render(
      <GameScreen
        gameId="0022600340"
        timeZone={ZONE}
        load={() => Promise.resolve(jsonResponse(view()))}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("game-detail")).toBeInTheDocument());
    expect(screen.getByRole("heading", { name: "Utah Jazz at Portland Trail Blazers" })).toBeInTheDocument();
    expect(screen.getByText("Official game 0022600340")).toBeInTheDocument();
    expect(screen.getByText("UTC 2026-12-04T03:00:00Z")).toBeInTheDocument();
    expect(screen.getByText(/Local tipoff/)).toBeInTheDocument();
    expect(screen.getByText("10-8")).toBeInTheDocument();
    expect(screen.getByText("9-9")).toBeInTheDocument();
    expect(screen.getByText("back-to-back", { exact: false })).toBeInTheDocument();
    expect(screen.getByTestId("consensus")).toHaveTextContent("0.77617368");
    const table = screen.getByRole("table");
    expect(within(table).getByText("fanduel")).toBeInTheDocument();
    expect(within(table).queryByText("draftkings")).not.toBeInTheDocument();
    expect(screen.getByTestId("spreads")).toHaveTextContent("No spread line");
    expect(screen.getByText(/YES bid 0.7800/)).toBeInTheDocument();
    expect(screen.getByText(/size 211181.31/)).toBeInTheDocument();
    expect(screen.getByText(/Last trade 0.7900/)).toBeInTheDocument();
    expect(screen.getByTestId("model-reference")).toHaveTextContent("nba-elo-v1");
    expect(screen.getByTestId("model-reference")).toHaveTextContent("Separate from the sportsbook consensus");
    expect(screen.getByText("Outside window")).toBeInTheDocument();
    expect(screen.getByText("In window")).toBeInTheDocument();
    expect(document.querySelector('[data-classification="opening"]')).toBeNull();
    expect(document.querySelector('[data-classification="closing"]')).toBeNull();
  });

  it("renders an explicit empty market state", async () => {
    const empty = view();
    empty.markets.moneylines = [];
    empty.markets.best_home = null;
    empty.markets.best_away = null;
    empty.markets.consensus = {
      available: false,
      reason: "No valid in-window moneyline consensus is stored.",
      home_probability: null,
      away_probability: null,
      book_count: 0,
      bookmakers: [],
      method: "Unweighted mean of proportional no-vig home probabilities.",
      observed_at: null,
    };
    empty.kalshi = [];
    empty.model = {
      available: false,
      version: null,
      home_probability: null,
      away_probability: null,
      generated_at: null,
      window: null,
      status: null,
      label: "No model estimate is stored. This is not a market price.",
    };
    empty.movement = [];
    empty.history.home_recent = [];
    render(
      <GameScreen
        gameId="0022600999"
        timeZone={ZONE}
        load={() => Promise.resolve(jsonResponse(empty))}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("markets-missing")).toBeInTheDocument());
    expect(screen.getByTestId("markets-missing")).toHaveTextContent("No valid in-window moneyline consensus is stored.");
    expect(screen.getByTestId("spreads")).toHaveTextContent("No spread line");
    expect(screen.getByText("No Kalshi order book is stored for this game.")).toBeInTheDocument();
    expect(screen.getByText("No model estimate is stored.")).toBeInTheDocument();
    expect(screen.getByText("No market observations are stored.")).toBeInTheDocument();
    expect(screen.queryByText("0.77617368")).not.toBeInTheDocument();
  });
});
