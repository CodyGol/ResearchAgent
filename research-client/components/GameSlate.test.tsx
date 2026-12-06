import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GameSlate } from "@/components/GameSlate";
import { GameSlateScreen } from "@/components/GameSlateScreen";
import type { NbaSlate, SlateGame } from "@/lib/nbaSlate";

const ZONE = "America/Los_Angeles";

type Market = SlateGame["market"];

const NO_MARKET: Market = {
  freshness: "unavailable",
  observed_at: null,
  consensus_home: null,
  consensus_away: null,
  book_count: 0,
  kalshi_home_ask: null,
  kalshi_away_ask: null,
  kalshi_observed_at: null,
};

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

function game(overrides: Partial<SlateGame> = {}): SlateGame {
  return {
    official_game_id: "0022601202",
    league_date: "2026-12-06",
    tipoff: "2026-12-06T20:30:00Z",
    status: "scheduled",
    season_type: "Regular Season",
    away: team("bos", "BOS", "Boston Celtics", 12, 7),
    home: team("atl", "ATL", "Atlanta Hawks", null, null, false),
    home_score: null,
    away_score: null,
    market: NO_MARKET,
    ...overrides,
  };
}

function inWindow(overrides: Partial<Market> = {}): Market {
  return {
    freshness: "in_window",
    observed_at: "2026-12-06T20:12:00Z",
    consensus_home: "0.60000000",
    consensus_away: "0.40000000",
    book_count: 9,
    kalshi_home_ask: "0.6600",
    kalshi_away_ask: "0.3600",
    kalshi_observed_at: "2026-12-06T20:12:20Z",
    kalshi_home_fee: "0.0158",
    kalshi_away_fee: "0.0162",
    kalshi_fee_multiplier: "1",
    kalshi_fee_contracts: 1,
    kalshi_fee_basis: "estimated",
    ...overrides,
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

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** Dec 5 (ET) game, two Dec 6 (ET) games including one that tips after midnight UTC, and a Dec 7 game. */
function week(): SlateGame[] {
  return [
    game({ official_game_id: "0022601201", league_date: "2026-12-05", tipoff: "2026-12-06T00:30:00Z" }),
    game({ official_game_id: "0022601210", tipoff: "2026-12-06T20:30:00Z", market: inWindow() }),
    game({
      official_game_id: "0022601214",
      tipoff: "2026-12-07T02:00:00Z",
      away: team("okc", "OKC", "Oklahoma City Thunder", 15, 3),
      home: team("den", "DEN", "Denver Nuggets", 11, 8),
    }),
    game({ official_game_id: "0022601220", league_date: "2026-12-07", tipoff: "2026-12-08T00:00:00Z" }),
  ];
}

describe("NBA Market Edge slate", () => {
  it("opens on the Dec 6 slate by Eastern tip-off date with a count header and tip-off times", async () => {
    render(<GameSlateScreen timeZone={ZONE} load={() => Promise.resolve(jsonResponse(slate(week())))} />);
    await waitFor(() => expect(screen.getByTestId("game-slate")).toBeInTheDocument());
    expect(screen.getByTestId("header-date")).toHaveTextContent("Sun, Dec 6, 2026");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Sun, Dec 6, 2026");
    expect(screen.getByTestId("game-count")).toHaveTextContent("2 games");
    expect(screen.getByTestId("executable-count")).toHaveTextContent("1 with executable Kalshi books");
    expect(screen.getByRole("link", { name: /Boston Celtics @ Atlanta Hawks/ })).toHaveAttribute("href", "/games/0022601210");
    expect(screen.getByRole("link", { name: /Oklahoma City Thunder @ Denver Nuggets/ })).toBeInTheDocument();
    expect(document.querySelectorAll('a[href^="/games/"]')).toHaveLength(2);
    expect(screen.getByText(/12:30 PM PST/)).toBeInTheDocument();
    expect(screen.getByText(/6:00 PM PST/)).toBeInTheDocument();
  });

  it("switches slate dates from the pill bar and from the keyboard arrows", async () => {
    render(<GameSlateScreen timeZone={ZONE} load={() => Promise.resolve(jsonResponse(slate(week())))} />);
    await waitFor(() => expect(screen.getByTestId("game-slate")).toBeInTheDocument());
    const nav = screen.getByRole("navigation", { name: "Slate dates" });
    expect(within(nav).getByRole("button", { name: "Sun, Dec 6, 2026" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(within(nav).getByRole("button", { name: "Sat, Dec 5, 2026" }));
    expect(screen.getByTestId("game-count")).toHaveTextContent("1 game");
    expect(screen.getByTestId("header-date")).toHaveTextContent("Sat, Dec 5, 2026");

    fireEvent.click(screen.getByRole("button", { name: "Next slate date" }));
    expect(screen.getByTestId("header-date")).toHaveTextContent("Sun, Dec 6, 2026");
    expect(window.location.search).toBe("?date=2026-12-06");
  });

  it("opens on a requested date", async () => {
    render(<GameSlateScreen timeZone={ZONE} initialDate="2026-12-07" load={() => Promise.resolve(jsonResponse(slate(week())))} />);
    await waitFor(() => expect(screen.getByTestId("header-date")).toHaveTextContent("Mon, Dec 7, 2026"));
  });

  it("shows consensus, executable ask, and estimated net edge with its gross and fee breakdown", () => {
    render(<GameSlate slate={slate([game({ market: inWindow() })])} timeZone={ZONE} initialDate="2026-12-06" />);
    expect(screen.getByTestId("consensus-home")).toHaveTextContent("60.0%");
    expect(screen.getByTestId("consensus-home")).toHaveTextContent("fair -150");
    expect(screen.getByTestId("ask-home")).toHaveTextContent("66.0¢");
    // Away: 40% consensus, 36¢ ask, 1.62¢ fee: +4.0 gross, +2.4 net, and highlighted.
    expect(screen.getByTestId("net-away")).toHaveTextContent("+2.4 pp");
    expect(screen.getByTestId("net-away")).toHaveAttribute("data-highlight", "true");
    expect(screen.getByTestId("net-breakdown-away")).toHaveTextContent("+4.0 pp gross − 1.6 pp est. fee");
    // Home: the ask is above consensus, so gross and net are both negative and nothing is highlighted.
    expect(screen.getByTestId("net-home")).toHaveTextContent("-7.6 pp");
    expect(screen.getByTestId("net-home")).toHaveAttribute("data-highlight", "false");
    expect(screen.getByTestId("net-breakdown-home")).toHaveTextContent("-6.0 pp gross − 1.6 pp est. fee");
    // The raw ask minus consensus stays available as data, not as the headline.
    expect(screen.getByTestId("net-home")).toHaveAttribute("data-edge-delta", "6");
    expect(screen.getByTestId("net-away")).toHaveAttribute("data-edge-delta", "-4");
    expect(screen.getByTestId("net-away")).not.toHaveTextContent("-4.0 pp");
    expect(screen.getByText("Est. net edge")).toBeInTheDocument();
    expect(screen.getByTestId("kalshi-state")).toHaveTextContent("Executable Kalshi book");
  });

  it("does not highlight +1.5 pp gross at 50 cents, which is -0.25 pp net after the estimated fee", () => {
    const market = inWindow({
      consensus_home: "0.51500000",
      consensus_away: "0.48500000",
      kalshi_home_ask: "0.5000",
      kalshi_away_ask: "0.5100",
      kalshi_home_fee: "0.0175",
      kalshi_away_fee: "0.0175",
    });
    render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" />);
    expect(screen.getByTestId("net-breakdown-home")).toHaveTextContent("+1.5 pp gross − 1.8 pp est. fee");
    expect(screen.getByTestId("net-home")).toHaveAttribute("data-highlight", "false");
    expect(screen.getByTestId("net-home")).not.toHaveTextContent("+");
    expect(screen.getByTestId("net-home")).toHaveAttribute("title", expect.stringContaining("net -0.25 pp"));
    expect(screen.getByTestId("net-home").querySelector("span")).toBeNull(); // no highlight pill
  });

  it("leaves a positive but small net unhighlighted", () => {
    const market = inWindow({
      consensus_home: "0.52000000",
      kalshi_home_ask: "0.5000",
      kalshi_home_fee: "0.0175",
    });
    render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" />);
    expect(screen.getByTestId("net-home")).toHaveTextContent("+0.3 pp");
    expect(screen.getByTestId("net-home")).toHaveAttribute("data-highlight", "false");
  });

  it("shows no net edge, and no zero, when Kalshi and sportsbook prices were observed more than five minutes apart", () => {
    const market = inWindow({ kalshi_observed_at: "2026-12-06T20:00:00Z" });
    render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" />);
    for (const side of ["home", "away"]) {
      expect(screen.getByTestId(`net-${side}`)).toHaveTextContent("—");
      expect(screen.getByTestId(`net-${side}`)).not.toHaveTextContent("0.0");
      expect(screen.getByTestId(`net-${side}`)).toHaveAttribute("data-highlight", "false");
      expect(screen.queryByTestId(`net-breakdown-${side}`)).toBeNull();
    }
  });

  it("keeps the gross figure and shows no net or zero against a backend that sends no fee", () => {
    const market = inWindow({ kalshi_home_fee: undefined, kalshi_away_fee: undefined, kalshi_fee_multiplier: undefined });
    render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" />);
    expect(screen.getByTestId("net-away")).toHaveTextContent("—");
    expect(screen.getByTestId("net-away")).toHaveAttribute("data-highlight", "false");
    expect(screen.getByTestId("net-breakdown-away")).toHaveTextContent("+4.0 pp gross · est. fee unavailable");
  });

  it("labels an in-window game without Kalshi asks and shows no edge", () => {
    const market = inWindow({ kalshi_home_ask: null, kalshi_away_ask: null });
    render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" />);
    expect(screen.getByTestId("kalshi-state")).toHaveTextContent("No executable Kalshi book");
    expect(screen.getByTestId("ask-home")).toHaveTextContent("—");
    expect(screen.getByTestId("net-home")).toHaveTextContent("—");
    expect(screen.getByTestId("executable-count")).toHaveTextContent("0 with executable Kalshi books");
  });

  it("mutes an outside-window snapshot and computes no edge from it", () => {
    const market: Market = {
      ...NO_MARKET,
      freshness: "outside_window",
      observed_at: "2026-12-06T10:00:00Z",
      latest_home: "0.61000000",
      latest_away: "0.39000000",
      latest_window: "before_window",
      latest_kalshi_home_ask: "0.7000",
      latest_kalshi_away_ask: "0.3200",
    };
    render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" />);
    const state = screen.getByTestId("kalshi-state");
    expect(state).toHaveAttribute("data-freshness", "outside_window");
    expect(state).toHaveTextContent("Historical · observation time unknown");
    expect(state).not.toHaveTextContent(/executable/i);
    expect(screen.getByTestId("net-home")).toHaveTextContent("—");
    expect(screen.getByTestId("net-home")).toHaveAttribute("data-highlight", "false");
    expect(screen.getByTestId("ask-home").firstElementChild).toHaveClass("text-ink-4");
    expect(screen.getByTestId("executable-count")).toHaveTextContent("0 with executable Kalshi books");
  });

  describe("pre-window Kalshi observations", () => {
    const OBSERVED = "2026-12-06T08:57:32Z";
    const NOW = Date.parse("2026-12-06T09:11:40Z"); // 14 minutes after the observation
    const preWindow = (overrides: Partial<Market> = {}): Market => ({
      ...NO_MARKET,
      freshness: "outside_window",
      observed_at: OBSERVED,
      latest_home: "0.61000000",
      latest_away: "0.39000000",
      latest_observed_at: OBSERVED,
      latest_window: "before_window",
      latest_book_count: 5,
      latest_kalshi_home_ask: "0.6400",
      latest_kalshi_away_ask: "0.4200",
      latest_kalshi_observed_at: "2026-12-06T08:57:40Z", // seconds after the odds call, as one refresh run writes it
      latest_kalshi_home_fee: "0.0162",
      latest_kalshi_away_fee: "0.0171",
      kalshi_fee_multiplier: "1",
      ...overrides,
    });
    const renderCard = (market: Market, now = NOW) => {
      render(<GameSlate slate={slate([game({ market })])} timeZone={ZONE} initialDate="2026-12-06" now={now} />);
      return screen.getByRole("link", { name: /Boston Celtics @ Atlanta Hawks/ });
    };

    it("shows a muted Kalshi ask and historical net edge with the observation age for a same-run pre-window book", () => {
      const card = renderCard(preWindow());
      expect(screen.getByTestId("ask-home")).toHaveTextContent("64.0¢");
      expect(screen.getByTestId("ask-home").firstElementChild).toHaveClass("text-ink-4");
      expect(screen.getByTestId("ask-home").firstElementChild).not.toHaveClass("text-emerald-300");
      expect(screen.getByTestId("net-home")).toHaveTextContent("-4.6 pp");
      expect(screen.getByTestId("net-away")).toHaveTextContent("-4.7 pp");
      expect(screen.getByTestId("net-breakdown-home")).toHaveTextContent("-3.0 pp gross − 1.6 pp est. fee");
      for (const side of ["home", "away"]) {
        expect(screen.getByTestId(`net-${side}`)).toHaveAttribute("data-historical", "true");
        expect(screen.getByTestId(`net-${side}`)).toHaveAttribute("data-highlight", "false");
        expect(screen.getByTestId(`net-${side}`)).toHaveClass("text-ink-4");
      }
      const strip = screen.getByTestId("kalshi-state");
      expect(strip).toHaveAttribute("data-basis", "comparable");
      expect(strip).toHaveAttribute("data-freshness", "outside_window");
      expect(strip.textContent).toBe("Pre-window · observed 14m ago");
      expect(screen.queryByTestId("pre-window-note")).toBeNull();
      expect(card).toHaveTextContent("Kalshi ask");
      expect(card).not.toHaveTextContent("Kalshi executable ask");
      expect(screen.getByTestId("executable-count")).toHaveTextContent("0 with executable Kalshi books");
    });

    it("never describes a stale observation as currently executable", () => {
      const card = renderCard(preWindow(), Date.parse("2026-12-06T12:02:40Z"));
      expect(screen.getByTestId("kalshi-state").textContent).toBe("Pre-window · observed 3h 5m ago");
      expect(card.textContent).not.toMatch(/executable|live|current/i);
    });

    it("shows both ages and no net edge when Kalshi and consensus were observed at different times", () => {
      renderCard(preWindow({ latest_kalshi_observed_at: "2026-12-06T07:50:00Z" }));
      expect(screen.getByTestId("kalshi-state")).toHaveAttribute("data-basis", "mismatched");
      expect(screen.getByTestId("kalshi-state").textContent).toBe("Pre-window · Kalshi 1h 21m ago · consensus 14m ago · no net edge");
      expect(screen.getByTestId("ask-home")).toHaveTextContent("64.0¢");
      for (const side of ["home", "away"]) {
        expect(screen.getByTestId(`net-${side}`)).toHaveTextContent("—");
        expect(screen.getByTestId(`net-${side}`)).toHaveAttribute("data-historical", "false");
      }
    });

    it("qualifies a price whose freshness cannot be established as historical and computes no net edge", () => {
      renderCard(preWindow({ latest_kalshi_observed_at: null }));
      const strip = screen.getByTestId("kalshi-state");
      expect(strip.textContent).toBe("Historical · observation time unknown · no net edge");
      expect(strip).not.toHaveTextContent("Pre-window");
      expect(screen.getByTestId("net-home")).toHaveTextContent("—");
    });

    it("computes no net edge when there is no consensus beside the ask", () => {
      renderCard(preWindow({ latest_home: null, latest_away: null }));
      expect(screen.getByTestId("kalshi-state")).toHaveAttribute("data-basis", "no_consensus");
      expect(screen.getByTestId("kalshi-state").textContent).toBe("Pre-window · Kalshi 14m ago · no consensus to compare");
      expect(screen.getByTestId("consensus-home")).toHaveTextContent("—");
      expect(screen.getByTestId("net-home")).toHaveTextContent("—");
    });

    it("computes a net edge only for the side that has both numbers", () => {
      renderCard(preWindow({ latest_kalshi_away_ask: null }));
      expect(screen.getByTestId("net-home")).toHaveTextContent("-4.6 pp");
      expect(screen.getByTestId("ask-away")).toHaveTextContent("—");
      expect(screen.getByTestId("net-away")).toHaveTextContent("—");
    });

    it("offers nothing for an outside-window game with no Kalshi ask", () => {
      renderCard(preWindow({ latest_kalshi_home_ask: null, latest_kalshi_away_ask: null, latest_kalshi_observed_at: null }));
      expect(screen.getByTestId("kalshi-state")).not.toHaveAttribute("data-basis");
      expect(screen.getByTestId("kalshi-state").textContent).toBe("Outside window · no Kalshi ask stored");
      expect(screen.getByTestId("ask-home")).toHaveTextContent("—");
      expect(screen.getByTestId("net-home")).toHaveTextContent("—");
    });

    it("does not treat an ask that is not a probability as a price", () => {
      renderCard(preWindow({ latest_kalshi_home_ask: "1.0000", latest_kalshi_away_ask: "0.0000" }));
      expect(screen.getByTestId("kalshi-state")).not.toHaveAttribute("data-basis");
      expect(screen.getByTestId("net-home")).toHaveTextContent("—");
      expect(screen.getByTestId("net-away")).toHaveTextContent("—");
    });

    it("keeps the bright executable styling and no pre-window label for an in-window book", () => {
      const card = renderCard(inWindow());
      expect(screen.getByTestId("ask-home").firstElementChild).toHaveClass("text-emerald-300");
      expect(screen.getByTestId("ask-home")).toHaveAttribute("data-pre-window", "false");
      expect(screen.getByTestId("net-away")).toHaveTextContent("+2.4 pp");
      expect(screen.getByTestId("net-away")).toHaveAttribute("data-highlight", "true");
      expect(screen.getByTestId("net-away")).toHaveAttribute("data-historical", "false");
      expect(screen.getByTestId("kalshi-state")).not.toHaveAttribute("data-basis");
      expect(screen.getByTestId("kalshi-state")).toHaveClass("text-emerald-300");
      expect(card).toHaveTextContent("Kalshi executable ask");
      expect(screen.getByTestId("executable-count")).toHaveTextContent("1 with executable Kalshi books");
    });
  });

  it("shows No market for a game with no stored market rows", () => {
    render(<GameSlate slate={slate([game()])} timeZone={ZONE} initialDate="2026-12-06" />);
    expect(screen.getByText("No market")).toBeInTheDocument();
    expect(screen.getByText(/Record unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/B2B/)).toBeInTheDocument();
  });

  it("shows an empty Dec 6 state with a one-click link to the latest priced slate", () => {
    const stored = [
      game({ official_game_id: "0022600340", league_date: "2026-12-03", tipoff: "2026-12-04T03:00:00Z", market: inWindow() }),
      game({ official_game_id: "0022600337", league_date: "2026-12-02", tipoff: "2026-12-03T00:00:00Z" }),
    ];
    render(<GameSlate slate={slate(stored)} timeZone={ZONE} />);
    const empty = screen.getByTestId("slate-empty");
    expect(empty).toHaveTextContent("No games loaded for Dec 6 yet — run refresh_nba_slate.py to populate");
    expect(screen.getByTestId("game-count")).toHaveTextContent("0 games");
    fireEvent.click(screen.getByTestId("latest-slate"));
    expect(screen.getByTestId("header-date")).toHaveTextContent("Thu, Dec 3, 2026");
    expect(screen.getByRole("link", { name: /Boston Celtics @ Atlanta Hawks/ })).toHaveAttribute("href", "/games/0022600340");
    expect(screen.queryByTestId("slate-empty")).not.toBeInTheDocument();
  });

  it("confirms the credit, shows a loading state, then the refresh summary", async () => {
    let release: (value: { ok: boolean; finals_added: number; games_priced: number; odds_credits_used: number; credits_remaining: number; last_refreshed_at: string; warnings: string[]; errors: string[] }) => void = () => {};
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

  it("hides the refresh button when the backend reports a read-only deployment or omits the flag", () => {
    const { unmount } = render(<GameSlate slate={slate([game()], false)} timeZone={ZONE} />);
    expect(screen.queryByRole("button", { name: "Refresh slate" })).not.toBeInTheDocument();
    unmount();
    const missing = slate([game()]);
    delete missing.refresh_enabled;
    render(<GameSlate slate={missing} timeZone={ZONE} />);
    expect(screen.queryByRole("button", { name: "Refresh slate" })).not.toBeInTheDocument();
  });
});

describe("NBA slate load errors", () => {
  it("names the HTTP status and the server message", async () => {
    render(
      <GameSlateScreen
        timeZone={ZONE}
        load={() => Promise.resolve(jsonResponse({ error: "Backend responded 500" }, 502))}
      />,
    );
    const panel = await screen.findByTestId("slate-error");
    expect(panel).toHaveTextContent("HTTP 502: Backend responded 500");
    expect(screen.getByRole("link", { name: "NBA Market Edge" })).toHaveAttribute("href", "/");
  });

  it("reads a FastAPI detail string and a plain-text body", async () => {
    const { unmount } = render(
      <GameSlateScreen timeZone={ZONE} load={() => Promise.resolve(jsonResponse({ detail: "Supabase unreachable" }, 503))} />,
    );
    expect(await screen.findByTestId("slate-error")).toHaveTextContent("HTTP 503: Supabase unreachable");
    unmount();
    render(
      <GameSlateScreen timeZone={ZONE} load={() => Promise.resolve(new Response("upstream timeout", { status: 504 }))} />,
    );
    expect(await screen.findByTestId("slate-error")).toHaveTextContent("HTTP 504: upstream timeout");
  });

  it("reports a network failure and an unexpected body", async () => {
    const { unmount } = render(
      <GameSlateScreen timeZone={ZONE} load={() => Promise.reject(new Error("fetch failed"))} />,
    );
    expect(await screen.findByTestId("slate-error")).toHaveTextContent("Network error: fetch failed");
    unmount();
    render(<GameSlateScreen timeZone={ZONE} load={() => Promise.resolve(jsonResponse({ ok: true }))} />);
    expect(await screen.findByTestId("slate-error")).toHaveTextContent("HTTP 200: The response was not a game slate.");
  });
});
