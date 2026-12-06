import { render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GameDetail } from "@/components/GameDetail";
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

  it("places the Matchup Snapshot above the market tables and omits points and head-to-head noise", async () => {
    render(
      <GameScreen gameId="0022600340" timeZone={ZONE} load={() => Promise.resolve(jsonResponse(view()))} />,
    );
    await waitFor(() => expect(screen.getByTestId("game-detail")).toBeInTheDocument());
    const snapshot = screen.getByTestId("matchup-snapshot");
    expect(screen.getByTestId("matchup-missing")).toBeInTheDocument();
    expect(snapshot.compareDocumentPosition(screen.getByTestId("consensus")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const page = screen.getByTestId("game-detail").textContent ?? "";
    expect(page).not.toMatch(/Points scored|Points allowed|Head-to-head/);
  });

  it("pins the executable Kalshi pair first and sinks older unmatched placeholders", async () => {
    const base = view();
    const live = base.kalshi[0];
    base.kalshi = [
      {
        ...live,
        ticker: null,
        yes_team_id: null,
        status: "kalshi_unmatched",
        window: "before_window",
        yes_bid: null,
        yes_ask: null,
        no_bid: null,
        no_ask: null,
        yes_ask_size: null,
        no_ask_size: null,
        last_trade_yes: null,
        last_trade_at: null,
        observed_at: "2026-12-02T10:00:00Z",
        executable: false,
      },
      {
        ...live,
        ticker: "KXNBAGAME-26DEC03UTAPOR-UTA",
        yes_team_id: "uta",
        window: "before_window",
        observed_at: "2026-12-03T19:52:55Z",
        executable: false,
      },
      live,
    ];
    render(<GameScreen gameId="0022600340" timeZone={ZONE} load={() => Promise.resolve(jsonResponse(base))} />);
    await waitFor(() => expect(screen.getByTestId("kalshi")).toBeInTheDocument());
    const rows = within(screen.getByTestId("kalshi")).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(rows.map((row) => row.getAttribute("data-executable"))).toEqual(["true", "false", "false"]);
    expect(rows[0]).toHaveTextContent("KXNBAGAME-26DEC03UTAPOR-POR");
    expect(rows[0]).toHaveTextContent("Executable");
    expect(rows[0]).not.toHaveTextContent("Not executable");
    expect(rows[1]).toHaveTextContent("KXNBAGAME-26DEC03UTAPOR-UTA");
    expect(rows[1]).toHaveTextContent("Not executable");
    expect(rows[2]).toHaveTextContent("Unmatched contract");
    expect(within(screen.getByTestId("kalshi")).getAllByText("Executable")).toHaveLength(1);
  });

  it("shows the slate date in the header and links back to that slate", async () => {
    render(<GameScreen gameId="0022600340" timeZone={ZONE} load={() => Promise.resolve(jsonResponse(view()))} />);
    await waitFor(() => expect(screen.getByTestId("game-detail")).toBeInTheDocument());
    expect(screen.getByTestId("header-date")).toHaveTextContent("Thu, Dec 3, 2026");
    expect(screen.getByRole("link", { name: "NBA Market Edge" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: /Dec 3 slate/ })).toHaveAttribute("href", "/?date=2026-12-03");
  });

  it("names the HTTP status and message when the game cannot be loaded", async () => {
    const { unmount } = render(
      <GameScreen
        gameId="0022609999"
        timeZone={ZONE}
        load={() => Promise.resolve(jsonResponse({ detail: "Game 0022609999 is not stored." }, 404))}
      />,
    );
    expect(await screen.findByTestId("game-error")).toHaveTextContent("HTTP 404: Game 0022609999 is not stored.");
    unmount();
    render(<GameScreen gameId="0022609999" timeZone={ZONE} load={() => Promise.reject(new Error("fetch failed"))} />);
    expect(await screen.findByTestId("game-error")).toHaveTextContent("Network error: fetch failed");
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

  describe("pre-window comparison", () => {
    const OBSERVED = "2026-12-06T08:57:32Z";
    const NOW = Date.parse("2026-12-06T09:11:40Z");
    const market = (overrides: Partial<NonNullable<NbaGameView["market"]>> = {}): NonNullable<NbaGameView["market"]> => ({
      freshness: "outside_window",
      observed_at: OBSERVED,
      consensus_home: null,
      consensus_away: null,
      book_count: 0,
      kalshi_home_ask: null,
      kalshi_away_ask: null,
      kalshi_observed_at: null,
      latest_home: "0.61000000",
      latest_away: "0.39000000",
      latest_observed_at: OBSERVED,
      latest_window: "before_window",
      latest_book_count: 5,
      latest_kalshi_home_ask: "0.6400",
      latest_kalshi_away_ask: "0.4200",
      latest_kalshi_observed_at: "2026-12-06T08:57:40Z",
      ...overrides,
    });
    const show = (value: NbaGameView) => render(<GameDetail view={value} timeZone={ZONE} now={NOW} />);

    it("lists consensus, Kalshi ask and a muted historical Edge Δ with the observation age", () => {
      show(view({ market: market() }));
      const block = screen.getByTestId("pre-window");
      expect(block).toHaveAttribute("data-basis", "comparable");
      expect(block).toHaveTextContent("Pre-window");
      expect(block).toHaveTextContent("observed 14m ago · historical comparison");
      expect(screen.getByTestId("pre-window-consensus-home")).toHaveTextContent("61.0%");
      expect(screen.getByTestId("pre-window-ask-home")).toHaveTextContent("64.0¢");
      expect(screen.getByTestId("pre-window-delta-home")).toHaveTextContent("+3.0 pp");
      expect(screen.getByTestId("pre-window-delta-away")).toHaveTextContent("+3.0 pp");
      expect(screen.getByTestId("pre-window-delta-home")).toHaveClass("text-ink-4");
      expect(block).toHaveTextContent("Not a live or closing price, and not an executable comparison.");
    });

    it("shows no Edge Δ when the two observations are from different times", () => {
      show(view({ market: market({ latest_kalshi_observed_at: "2026-12-06T06:00:00Z" }) }));
      expect(screen.getByTestId("pre-window")).toHaveAttribute("data-basis", "mismatched");
      expect(screen.getByTestId("pre-window")).toHaveTextContent("Kalshi 3h 11m ago · consensus 14m ago");
      expect(screen.getByTestId("pre-window-delta-home")).toHaveTextContent("—");
      expect(screen.getByTestId("pre-window-delta-away")).toHaveTextContent("—");
    });

    it("qualifies a price with no usable time as historical", () => {
      show(view({ market: market({ latest_kalshi_observed_at: null }) }));
      expect(screen.getByTestId("pre-window")).toHaveTextContent("Historical");
      expect(screen.getByTestId("pre-window")).toHaveTextContent("observation time unknown · no Edge Δ");
      expect(screen.getByTestId("pre-window-delta-home")).toHaveTextContent("—");
    });

    it("is absent for an in-window game, with no Kalshi ask, and on an older backend", () => {
      show(view({ market: market({ freshness: "in_window" }) }));
      expect(screen.queryByTestId("pre-window")).toBeNull();
    });

    it("is absent when no Kalshi ask is stored", () => {
      show(view({ market: market({ latest_kalshi_home_ask: null, latest_kalshi_away_ask: null }) }));
      expect(screen.queryByTestId("pre-window")).toBeNull();
    });

    it("is absent when the backend sends no market block", () => {
      show(view());
      expect(screen.queryByTestId("pre-window")).toBeNull();
    });

    it("dates each outside-window contract and never offers its last trade as an ask", () => {
      const base = view({ market: market() });
      base.kalshi = [
        {
          ...base.kalshi[0],
          window: "before_window",
          status: "outside_window",
          yes_ask: null,
          no_ask: null,
          last_trade_yes: "0.6000",
          observed_at: OBSERVED,
          executable: false,
        },
        {
          ...base.kalshi[0],
          ticker: "KXNBAGAME-26DEC03UTAPOR-UTA",
          yes_team_id: "uta",
          window: "before_window",
          status: "outside_window",
          observed_at: OBSERVED,
          executable: false,
        },
      ];
      show(base);
      const ages = screen.getAllByTestId("contract-age");
      expect(ages).toHaveLength(1); // only the contract that carries an ask is called an observed book
      expect(ages[0]).toHaveTextContent("observed 14m ago");
      expect(screen.getByTestId("kalshi")).toHaveTextContent("Not executable");
    });
  });
});
