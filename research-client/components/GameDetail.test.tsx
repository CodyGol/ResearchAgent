import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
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

const RAW_ISO = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
const NOW = Date.parse("2026-12-06T09:11:40Z");
const OBSERVED = "2026-12-06T08:57:32Z";

type Market = NonNullable<NbaGameView["market"]>;

function market(overrides: Partial<Market> = {}): Market {
  return {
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
    latest_kalshi_home_fee: "0.0162",
    latest_kalshi_away_fee: "0.0171",
    kalshi_fee_multiplier: "1",
    ...overrides,
  };
}

/** The market block of a game inside the window: consensus and the executable asks, with the backend's fees. */
function inWindowMarket(overrides: Partial<Market> = {}): Market {
  return {
    freshness: "in_window",
    observed_at: "2026-12-04T02:44:50Z",
    consensus_home: "0.77617368",
    consensus_away: "0.22382632",
    book_count: 1,
    kalshi_home_ask: "0.7900",
    kalshi_away_ask: null,
    kalshi_observed_at: "2026-12-04T02:44:52Z",
    kalshi_home_fee: "0.0117",
    kalshi_fee_multiplier: "1",
    kalshi_fee_contracts: 1,
    kalshi_fee_basis: "estimated",
    ...overrides,
  };
}

/** A game outside the window: no in-window consensus and no executable book, only the stored snapshot. */
function outside(overrides: Partial<Market> = {}): NbaGameView {
  const base = view({ market: market(overrides) });
  base.markets = {
    ...base.markets,
    consensus: { ...base.markets.consensus, available: false, reason: "No in-window consensus.", home_probability: null, away_probability: null, book_count: 0, bookmakers: [] },
  };
  base.kalshi = [];
  return base;
}

function openScreen(value: NbaGameView = view()) {
  render(<GameScreen gameId="0022600340" timeZone={ZONE} load={() => Promise.resolve(jsonResponse(value))} />);
  return waitFor(() => expect(screen.getByTestId("game-detail")).toBeInTheDocument());
}

const goTo = (name: "Matchup" | "Markets" | "History") => fireEvent.click(screen.getByRole("tab", { name }));

beforeEach(() => {
  window.history.replaceState(null, "", "/");
});

describe("NBA game detail: hero", () => {
  it("shows a back link, one metadata line and a status pill, with no raw league date or UTC string", async () => {
    await openScreen();
    expect(screen.getByRole("heading", { level: 1, name: "Utah Jazz at Portland Trail Blazers" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "← Slate" })).toHaveAttribute("href", "/?date=2026-12-03");
    expect(screen.getByRole("link", { name: "NBA Market Edge" })).toHaveAttribute("href", "/");
    expect(screen.getByTestId("header-date")).toHaveTextContent("Thu, Dec 3, 2026");
    const meta = screen.getByTestId("game-meta");
    expect(meta).toHaveTextContent("Dec 3 · 7:00 PM PST");
    expect(screen.getByTestId("game-status")).toHaveTextContent("final · 109-118");
    const page = screen.getByTestId("game-detail").textContent ?? "";
    expect(page).not.toMatch(RAW_ISO);
    expect(page).not.toMatch(/League date|Local tipoff|UTC /);
    expect(screen.getByText("Official game 0022600340")).toBeInTheDocument();
  });

  it("merges record, last five and the home or away split into the hero, without a second rest line", async () => {
    await openScreen();
    expect(screen.getByTestId("form-away")).toHaveTextContent("UTA9-9 · LW");
    expect(screen.getByTestId("form-away")).toHaveTextContent("Away 4-5");
    expect(screen.getByTestId("form-home")).toHaveTextContent("POR10-8 · WW");
    expect(screen.getByTestId("form-home")).toHaveTextContent("Home 6-3");
    expect(screen.queryByText(/Basketball matchup/)).toBeNull();
    expect(screen.queryByText(/Rest:/)).toBeNull();
  });

  it("summarises consensus, Kalshi ask, estimated net edge and the Elo model with one decimal", async () => {
    await openScreen(view({ market: inWindowMarket() }));
    expect(screen.getByTestId("summary-consensus-away")).toHaveTextContent("22.4%");
    expect(screen.getByTestId("summary-consensus-home")).toHaveTextContent("77.6%");
    expect(screen.getByTestId("summary-ask-home")).toHaveTextContent("79.0¢");
    expect(screen.getByTestId("summary-ask-away")).toHaveTextContent("—");
    expect(screen.getByTestId("summary-net-home")).toHaveTextContent("-2.6 pp");
    expect(screen.getByTestId("summary-net-breakdown-home")).toHaveTextContent("-1.4 pp gross − 1.2 pp est. fee");
    expect(screen.getByTestId("summary-net-home")).toHaveAttribute("data-edge-delta", "1.382632");
    expect(screen.getByTestId("summary-net-away")).toHaveTextContent("—");
    expect(screen.queryByTestId("summary-net-breakdown-away")).toBeNull();
    expect(screen.getByTestId("summary-elo-home")).toHaveTextContent("88.4%");
    expect(screen.getByTestId("summary-elo-away")).toHaveTextContent("11.6%");
    expect(screen.getByTestId("market-summary").textContent).not.toMatch(/0\.\d{5,}/);
    expect(screen.getByTestId("market-summary")).toHaveAttribute("data-kind", "partial");
    expect(screen.getByTestId("summary-badge")).toHaveTextContent("Incomplete book · not executable");
  });

  it("shows no net edge, and no zero, when the market block is missing or the observations are not from one run", async () => {
    await openScreen();
    expect(screen.getByTestId("summary-net-home")).toHaveTextContent("—");
    expect(screen.getByTestId("summary-net-home")).toHaveAttribute("data-highlight", "false");
    cleanup();
    await openScreen(view({ market: inWindowMarket({ kalshi_observed_at: "2026-12-04T02:30:00Z" }) }));
    expect(screen.getByTestId("summary-net-home")).toHaveTextContent("—");
    expect(screen.queryByTestId("summary-net-breakdown-home")).toBeNull();
  });

  it("badges a complete in-window book Executable, keeps the emerald ask and amber-highlights a positive net edge", () => {
    const base = view({
      market: inWindowMarket({ kalshi_away_ask: "0.1800", kalshi_away_fee: "0.0104" }),
    });
    base.kalshi = [
      ...base.kalshi,
      { ...base.kalshi[0], ticker: "KXNBAGAME-26DEC03UTAPOR-UTA", yes_team_id: "uta", yes_ask: "0.1800", no_ask: "0.8300" },
    ];
    render(<GameDetail view={base} timeZone={ZONE} now={NOW} />);
    expect(screen.getByTestId("market-summary")).toHaveAttribute("data-kind", "executable");
    expect(screen.getByTestId("summary-badge")).toHaveTextContent("Executable");
    expect(screen.getByTestId("summary-ask-home").firstElementChild).toHaveClass("text-emerald-300");
    expect(screen.getByTestId("summary-net-away")).toHaveTextContent("+3.3 pp");
    expect(screen.getByTestId("summary-net-breakdown-away")).toHaveTextContent("+4.4 pp gross − 1.0 pp est. fee");
    expect(screen.getByTestId("summary-net-away")).toHaveAttribute("data-highlight", "true");
    expect(screen.getByTestId("summary-net-home")).toHaveAttribute("data-highlight", "false");
    expect(screen.getByTestId("summary-net-away")).toHaveAttribute("data-historical", "false");
  });

  it("does not highlight a positive gross edge that the estimated fee turns negative", () => {
    // 50¢ ask against a 51.5% consensus: +1.5 pp gross, -0.25 pp net.
    const base = view({
      market: inWindowMarket({ consensus_home: "0.51500000", kalshi_home_ask: "0.5000", kalshi_home_fee: "0.0175" }),
    });
    base.markets = { ...base.markets, consensus: { ...base.markets.consensus, home_probability: "0.51500000", away_probability: "0.48500000" } };
    base.kalshi = [{ ...base.kalshi[0], yes_ask: "0.5000" }];
    render(<GameDetail view={base} timeZone={ZONE} now={NOW} />);
    expect(screen.getByTestId("summary-net-breakdown-home")).toHaveTextContent("+1.5 pp gross − 1.8 pp est. fee");
    expect(screen.getByTestId("summary-net-home")).toHaveAttribute("data-highlight", "false");
    expect(screen.getByTestId("summary-net-home").querySelector("span")).toBeNull();
    expect(screen.getByTestId("summary-net-home").parentElement).toHaveAttribute("title", expect.stringContaining("net -0.25 pp"));
  });

  describe("outside the window", () => {
    const show = (value: NbaGameView) => render(<GameDetail view={value} timeZone={ZONE} now={NOW} />);

    it("shows a muted ask and a historical net edge for a same-run pair, with the observation age in the badge", () => {
      show(outside());
      const bar = screen.getByTestId("market-summary");
      expect(bar).toHaveAttribute("data-kind", "pre_window");
      expect(bar).toHaveAttribute("data-basis", "comparable");
      expect(screen.getByTestId("summary-badge").textContent).toBe("Pre-window · observed 14m ago");
      expect(screen.getByTestId("summary-consensus-home")).toHaveTextContent("61.0%");
      expect(screen.getByTestId("summary-ask-home")).toHaveTextContent("64.0¢");
      expect(screen.getByTestId("summary-ask-home").firstElementChild).toHaveClass("text-ink-4");
      expect(screen.getByTestId("summary-ask-home").firstElementChild).not.toHaveClass("text-emerald-300");
      expect(screen.getByTestId("summary-net-home")).toHaveTextContent("-4.6 pp");
      expect(screen.getByTestId("summary-net-away")).toHaveTextContent("-4.7 pp");
      expect(screen.getByTestId("summary-net-breakdown-home")).toHaveTextContent("-3.0 pp gross − 1.6 pp est. fee");
      for (const side of ["home", "away"]) {
        expect(screen.getByTestId(`summary-net-${side}`)).toHaveAttribute("data-historical", "true");
        expect(screen.getByTestId(`summary-net-${side}`)).toHaveAttribute("data-highlight", "false");
        expect(screen.getByTestId(`summary-net-${side}`).parentElement).toHaveClass("text-ink-4");
      }
      expect(screen.getByTestId("game-hero").textContent).not.toMatch(/executable/i);
    });

    it("shows both ages and no net edge when the two observations are from different times", () => {
      show(outside({ latest_kalshi_observed_at: "2026-12-06T06:00:00Z" }));
      expect(screen.getByTestId("market-summary")).toHaveAttribute("data-basis", "mismatched");
      expect(screen.getByTestId("summary-badge").textContent).toBe("Pre-window · Kalshi 3h 11m ago · consensus 14m ago · no net edge");
      expect(screen.getByTestId("summary-net-home")).toHaveTextContent("—");
      expect(screen.getByTestId("summary-net-away")).toHaveTextContent("—");
    });

    it("qualifies a price with no usable time as historical", () => {
      show(outside({ latest_kalshi_observed_at: null }));
      expect(screen.getByTestId("summary-badge").textContent).toBe("Historical · observation time unknown · no net edge");
      expect(screen.getByTestId("summary-net-home")).toHaveTextContent("—");
    });

    it("computes no net edge without a consensus beside the ask", () => {
      show(outside({ latest_home: null, latest_away: null }));
      expect(screen.getByTestId("market-summary")).toHaveAttribute("data-basis", "no_consensus");
      expect(screen.getByTestId("summary-consensus-home")).toHaveTextContent("—");
      expect(screen.getByTestId("summary-net-home")).toHaveTextContent("—");
    });

    it("offers no ask or badge age when no Kalshi ask is stored, and on an older backend", () => {
      show(outside({ latest_kalshi_home_ask: null, latest_kalshi_away_ask: null }));
      expect(screen.getByTestId("market-summary")).toHaveAttribute("data-kind", "none");
      expect(screen.getByTestId("summary-badge")).toHaveTextContent("No executable Kalshi book");
      expect(screen.getByTestId("summary-ask-home")).toHaveTextContent("—");
      expect(screen.getByTestId("summary-net-home")).toHaveTextContent("—");
    });
  });
});

describe("NBA game detail: tabs", () => {
  it("opens on Matchup and mounts only the active tab", async () => {
    await openScreen();
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Matchup", "Markets", "History"]);
    expect(screen.getByRole("tab", { name: "Matchup" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "tab-matchup");
    expect(screen.getByTestId("matchup-snapshot")).toBeInTheDocument();
    expect(screen.queryByTestId("kalshi")).toBeNull();
    expect(screen.queryByTestId("recent-results")).toBeNull();
    expect(screen.getByTestId("market-summary")).toBeInTheDocument(); // the hero stays on every tab
  });

  it("switches panels on click and keeps the hero", async () => {
    await openScreen();
    goTo("Markets");
    expect(screen.getByRole("tab", { name: "Markets" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("kalshi")).toBeInTheDocument();
    expect(screen.queryByTestId("matchup-snapshot")).toBeNull();
    goTo("History");
    expect(screen.getByTestId("recent-results")).toBeInTheDocument();
    expect(screen.queryByTestId("kalshi")).toBeNull();
    expect(screen.getByTestId("game-hero")).toBeInTheDocument();
  });

  it("moves between tabs with the arrow, Home and End keys", async () => {
    await openScreen();
    const matchup = screen.getByRole("tab", { name: "Matchup" });
    fireEvent.keyDown(matchup, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Markets" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Markets" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Markets" }), { key: "End" });
    expect(screen.getByRole("tab", { name: "History" })).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(screen.getByRole("tab", { name: "History" }), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Matchup" })).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(screen.getByRole("tab", { name: "Matchup" }), { key: "ArrowLeft" });
    expect(screen.getByRole("tab", { name: "History" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Matchup" })).toHaveAttribute("tabindex", "-1");
  });

  it("keeps the selected tab in ?tab= and opens on it", async () => {
    await openScreen();
    goTo("Markets");
    expect(window.location.search).toBe("?tab=markets");
    goTo("Matchup");
    expect(window.location.search).toBe("");
  });

  it("opens on the tab named in ?tab=", () => {
    window.history.replaceState(null, "", "/?tab=history");
    render(<GameDetail view={view()} timeZone={ZONE} now={NOW} />);
    expect(screen.getByRole("tab", { name: "History" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("recent-results")).toBeInTheDocument();
  });

  it("falls back to Matchup for an unknown ?tab= value", () => {
    window.history.replaceState(null, "", "/?tab=odds");
    render(<GameDetail view={view()} timeZone={ZONE} now={NOW} />);
    expect(screen.getByRole("tab", { name: "Matchup" })).toHaveAttribute("aria-selected", "true");
  });
});

describe("NBA game detail: Matchup tab", () => {
  it("places the matchup snapshot first and omits points and head-to-head noise", async () => {
    await openScreen();
    expect(screen.getByTestId("matchup-missing")).toBeInTheDocument();
    const page = screen.getByTestId("game-detail").textContent ?? "";
    expect(page).not.toMatch(/Points scored|Points allowed|Head-to-head/);
  });
});

describe("NBA game detail: Markets tab", () => {
  it("shows each team's Kalshi book side by side, with the ticker as quiet metadata and no snapshot boilerplate", async () => {
    await openScreen();
    goTo("Markets");
    const home = screen.getByTestId("kalshi-card-home");
    expect(home).toHaveAttribute("data-executable", "true");
    expect(home).toHaveTextContent("POR YES");
    expect(home).toHaveTextContent("Executable");
    expect(home).not.toHaveTextContent("Not executable");
    const rows = within(home).getAllByRole("row");
    expect(rows.map((row) => row.textContent)).toEqual(["SideBidAskSize", "YES78.0¢79.0¢211,181", "NO21.0¢22.0¢79,523"]);
    expect(home).toHaveTextContent("Last trade 79.0¢");
    expect(home).toHaveTextContent("KXNBAGAME-26DEC03UTAPOR-POR");
    expect(home.textContent).not.toMatch(/outside window|manual snapshot|0\.7800|211181/);
    expect(screen.getByTestId("kalshi-card-away")).toHaveTextContent("No order book is stored for this side.");
  });

  it("formats bookmaker names in a Book / Away / Home table and lists only books in the consensus", async () => {
    await openScreen();
    goTo("Markets");
    const table = screen.getByTestId("sportsbook-quotes");
    expect(within(table).getByText("FanDuel")).toBeInTheDocument();
    expect(within(table).queryByText(/draftkings/i)).not.toBeInTheDocument();
    const [head, row] = within(table).getAllByRole("row").map((r) => r.textContent);
    expect(head).toBe("BookUTAPOR");
    expect(row).toBe("FanDuel+310-400");
    expect(screen.getByTestId("best-prices")).toHaveTextContent("Best POR-400 · FanDuel");
    expect(screen.getByTestId("best-prices")).toHaveTextContent("Best UTA+310 · FanDuel");
    expect(screen.getByTestId("spreads")).toHaveTextContent("No spread line");
  });

  it("collapses the consensus explanation into a details element", async () => {
    await openScreen();
    goTo("Markets");
    const details = screen.getByTestId("consensus-method") as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    expect(within(details).getByText("How consensus is calculated")).toBeInTheDocument();
    expect(screen.getByTestId("consensus")).toHaveTextContent("UTA 22.4% · POR 77.6%");
    expect(details).toHaveTextContent("Unweighted mean of proportional no-vig home probabilities.");
    expect(details).toHaveTextContent("1 books: FanDuel");
    expect(details).toHaveTextContent("Collected Dec 3, 6:44 PM PST");
  });

  it("keeps the model reference separate, with one-decimal percentages", async () => {
    await openScreen();
    goTo("Markets");
    const model = screen.getByTestId("model-reference");
    expect(model).toHaveTextContent("nba-elo-v1");
    expect(model).toHaveTextContent("Separate from the sportsbook consensus");
    expect(model).toHaveTextContent("UTA 11.6% · POR 88.4%");
    expect(model).toHaveTextContent("Generated Dec 3, 6:44 PM PST");
    expect(screen.getByTestId("game-detail").textContent).not.toMatch(RAW_ISO);
  });

  it("pins the executable book per team and tucks older and unmatched rows into a collapsed details", async () => {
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
      { ...live, ticker: "KXNBAGAME-26DEC03UTAPOR-POR-OLD", window: "before_window", observed_at: "2026-12-03T10:00:00Z", executable: false },
      live,
    ];
    await openScreen(base);
    goTo("Markets");
    const home = screen.getByTestId("kalshi-card-home");
    expect(home).toHaveAttribute("data-executable", "true");
    expect(home).toHaveTextContent("KXNBAGAME-26DEC03UTAPOR-POR");
    expect(home).not.toHaveTextContent("-OLD");
    const away = screen.getByTestId("kalshi-card-away");
    expect(away).toHaveAttribute("data-executable", "false");
    expect(away).toHaveTextContent("Not executable");
    expect(away).toHaveTextContent("KXNBAGAME-26DEC03UTAPOR-UTA");
    const other = screen.getByTestId("kalshi-other") as HTMLDetailsElement;
    expect(other.open).toBe(false);
    expect(within(other).getByText("Other Kalshi rows (2)")).toBeInTheDocument();
    expect(within(other).getAllByRole("listitem")).toHaveLength(2);
    expect(other).toHaveTextContent("Unmatched contract");
    expect(other).toHaveTextContent("KXNBAGAME-26DEC03UTAPOR-POR-OLD");
    expect(within(screen.getByTestId("kalshi")).getAllByText("Executable")).toHaveLength(1);
  });

  it("shows the latest pre-window sportsbook snapshot with its age when no in-window book exists", () => {
    const base = outside();
    base.markets.moneylines = base.markets.moneylines.map((book) => ({ ...book, window: "before_window", included_in_consensus: false }));
    render(<GameDetail view={{ ...base }} timeZone={ZONE} now={NOW} />);
    goTo("Markets");
    expect(screen.queryByTestId("markets-missing")).toBeNull();
    expect(screen.getByTestId("latest-market")).toHaveTextContent("Pre-window snapshot · observed");
    expect(within(screen.getByTestId("sportsbook-quotes")).getByText("FanDuel")).toBeInTheDocument();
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
    await openScreen(empty);
    expect(screen.getByTestId("summary-consensus-home")).toHaveTextContent("—");
    expect(screen.getByTestId("summary-elo-home")).toHaveTextContent("—");
    goTo("Markets");
    expect(screen.getByTestId("markets-missing")).toHaveTextContent("No valid in-window moneyline consensus is stored.");
    expect(screen.getByTestId("spreads")).toHaveTextContent("No spread line");
    expect(screen.getByText("No Kalshi order book is stored for this game.")).toBeInTheDocument();
    expect(screen.getByText("No model estimate is stored.")).toBeInTheDocument();
    goTo("History");
    expect(screen.getByText("No market observations are stored.")).toBeInTheDocument();
    expect(screen.getAllByText("No completed games before tipoff.")).toHaveLength(2);
    expect(screen.queryByText("0.77617368")).not.toBeInTheDocument();
  });

  it("dates each outside-window contract and never offers its last trade as an ask", () => {
    const base = outside();
    base.kalshi = [
      {
        ...view().kalshi[0],
        window: "before_window",
        status: "outside_window",
        yes_ask: null,
        no_ask: null,
        last_trade_yes: "0.6000",
        observed_at: OBSERVED,
        executable: false,
      },
      {
        ...view().kalshi[0],
        ticker: "KXNBAGAME-26DEC03UTAPOR-UTA",
        yes_team_id: "uta",
        window: "before_window",
        status: "outside_window",
        observed_at: OBSERVED,
        executable: false,
      },
    ];
    render(<GameDetail view={base} timeZone={ZONE} now={NOW} />);
    goTo("Markets");
    const ages = screen.getAllByTestId("contract-age");
    expect(ages).toHaveLength(1); // only the contract that carries an ask is called a pre-window book
    expect(ages[0]).toHaveTextContent("Pre-window · observed 14m ago");
    expect(screen.getByTestId("contract-observed")).toHaveTextContent("Observed 14m ago");
    const home = screen.getByTestId("kalshi-card-home");
    expect(within(home).getAllByRole("row")[1]).toHaveTextContent("YES78.0¢—");
    expect(home).toHaveTextContent("Last trade 60.0¢");
    expect(screen.getByTestId("kalshi")).toHaveTextContent("Not executable");
  });
});

describe("NBA game detail: History tab", () => {
  it("lists results as `W 110-90 @ UTA` with a short date, side by side for both teams", async () => {
    await openScreen();
    goTo("History");
    const home = screen.getByTestId("results-por");
    expect(home).toHaveTextContent("W 110-90 @ UTA");
    expect(home).toHaveTextContent("Dec 1");
    expect(home).toHaveTextContent("last 1");
    expect(home).toHaveTextContent("Season 2026 · 18 games before tipoff");
    expect(within(home).getByText("W")).toHaveClass("text-emerald-300");
    expect(screen.getByTestId("results-uta")).toHaveTextContent("No completed games before tipoff.");
    expect(screen.getByTestId("recent-results").textContent).not.toMatch(/Basketball Reference|2026-12-01/);
  });

  it("writes `vs` for a home game and a loss in rose", async () => {
    const base = view();
    base.history.away_recent = [
      { league_date: "2026-11-28", opponent_name: "Sacramento Kings", location: "home", points_scored: 101, points_allowed: 116, result: "L", identity_note: "" },
    ];
    await openScreen(base);
    goTo("History");
    expect(screen.getByTestId("results-uta")).toHaveTextContent("L 101-116 vs SAC");
    expect(within(screen.getByTestId("results-uta")).getByText("L")).toHaveClass("text-rose-300");
  });

  it("keeps the raw observation log collapsed with a row count and readable times", async () => {
    await openScreen();
    goTo("History");
    const log = screen.getByTestId("movement") as HTMLDetailsElement;
    expect(log.tagName).toBe("DETAILS");
    expect(log.open).toBe(false);
    expect(within(log).getByText("Raw observation log (2 rows)")).toBeInTheDocument();
    expect(within(log).getByText("Outside window")).toBeInTheDocument();
    expect(within(log).getByText("In window")).toBeInTheDocument();
    expect(log).toHaveTextContent("DraftKings · sportsbook · collected Dec 3, 11:52 AM PST · source Dec 3, 11:52 AM PST");
    expect(log.textContent).not.toMatch(RAW_ISO);
    expect(document.querySelector('[data-classification="opening"]')).toBeNull();
    expect(document.querySelector('[data-classification="closing"]')).toBeNull();
  });
});

describe("NBA game detail: loading", () => {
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
});
