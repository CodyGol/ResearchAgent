import { describe, expect, it } from "vitest";
import {
  DEFAULT_SLATE_DATE,
  dateWindow,
  fairAmerican,
  formatCents,
  formatDelta,
  formatPercent,
  formatSlateDate,
  groupByDate,
  isDateKey,
  kalshiState,
  marketSummary,
  latestAvailableDate,
  observationAge,
  pairDelta,
  preWindowComparison,
  preWindowNote,
  preWindowStrip,
  sideQuotes,
  slateDate,
} from "@/lib/nbaMarket";
import type { NbaGameView } from "@/lib/nbaGame";
import type { SlateGame } from "@/lib/nbaSlate";

function stub(tipoff: string, freshness = "unavailable", extra: Partial<SlateGame["market"]> = {}, id = tipoff): SlateGame {
  return {
    official_game_id: id,
    league_date: tipoff.slice(0, 10),
    tipoff,
    status: "scheduled",
    season_type: null,
    away: { team_id: "a", tricode: "AAA", name: "Away", form_available: false, wins: null, losses: null, last_five: [], rest_days: null, back_to_back: null, games_counted: null },
    home: { team_id: "h", tricode: "HHH", name: "Home", form_available: false, wins: null, losses: null, last_five: [], rest_days: null, back_to_back: null, games_counted: null },
    home_score: null,
    away_score: null,
    market: {
      freshness,
      observed_at: null,
      consensus_home: null,
      consensus_away: null,
      book_count: 0,
      kalshi_home_ask: null,
      kalshi_away_ask: null,
      kalshi_observed_at: null,
      ...extra,
    },
  };
}

describe("slate dates", () => {
  it("defaults to Dec 6, 2026", () => {
    expect(DEFAULT_SLATE_DATE).toBe("2026-12-06");
    expect(formatSlateDate(DEFAULT_SLATE_DATE)).toBe("Sun, Dec 6, 2026");
  });

  it("uses the Eastern calendar date of the tip-off", () => {
    expect(slateDate({ tipoff: "2026-12-06T20:30:00Z", league_date: "x" })).toBe("2026-12-06");
    // 9 PM ET on Dec 6 is already Dec 7 in UTC.
    expect(slateDate({ tipoff: "2026-12-07T02:00:00Z", league_date: "x" })).toBe("2026-12-06");
    // 7:30 PM ET on Dec 5 is Dec 6 in UTC.
    expect(slateDate({ tipoff: "2026-12-06T00:30:00Z", league_date: "x" })).toBe("2026-12-05");
    // Daylight time: 10 PM EDT on Oct 20 is Oct 21 in UTC.
    expect(slateDate({ tipoff: "2026-10-21T02:00:00Z", league_date: "x" })).toBe("2026-10-20");
  });

  it("falls back to the stored league date when the instant is unreadable", () => {
    expect(slateDate({ tipoff: "not a time", league_date: "2026-12-06" })).toBe("2026-12-06");
  });

  it("groups by slate date in tip-off order", () => {
    const groups = groupByDate([
      stub("2026-12-07T02:00:00Z", "unavailable", {}, "late"),
      stub("2026-12-06T20:30:00Z", "unavailable", {}, "early"),
      stub("2026-12-06T00:30:00Z", "unavailable", {}, "prior"),
    ]);
    expect([...groups.keys()].sort()).toEqual(["2026-12-05", "2026-12-06"]);
    expect(groups.get("2026-12-06")?.map((game) => game.official_game_id)).toEqual(["early", "late"]);
  });

  it("validates date keys", () => {
    expect(isDateKey("2026-12-06")).toBe(true);
    expect(isDateKey("2026-13-40")).toBe(false);
    expect(isDateKey("12/06/2026")).toBe(false);
    expect(isDateKey(null)).toBe(false);
  });

  it("builds a pill window that always includes the selected date", () => {
    const dates = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-07", "2026-12-08", "2026-12-09"];
    const window = dateWindow(dates, "2026-12-06", 5);
    expect(window).toHaveLength(5);
    expect(window).toContain("2026-12-06");
    expect(dateWindow(dates, "2026-12-01", 5)[0]).toBe("2026-12-01");
    expect(dateWindow([], "2026-12-06")).toEqual(["2026-12-06"]);
  });

  it("offers the newest priced slate, then the newest date up to the default, then the first date", () => {
    const priced = groupByDate([
      stub("2026-12-03T18:00:00Z", "in_window"),
      stub("2026-12-05T18:00:00Z"),
    ]);
    expect(latestAvailableDate(priced)).toBe("2026-12-03");
    const unpriced = groupByDate([stub("2026-12-03T18:00:00Z"), stub("2026-12-20T18:00:00Z")]);
    expect(latestAvailableDate(unpriced)).toBe("2026-12-03");
    expect(latestAvailableDate(groupByDate([stub("2027-01-03T18:00:00Z")]))).toBe("2027-01-03");
    expect(latestAvailableDate(new Map())).toBeNull();
  });
});

describe("price formatting", () => {
  it("formats probabilities, cents, fair American prices, and deltas", () => {
    expect(formatPercent("0.77617368")).toBe("77.6%");
    expect(formatPercent(null)).toBe("—");
    expect(formatCents("0.7900")).toBe("79.0¢");
    expect(fairAmerican("0.77617368")).toBe("-347");
    expect(fairAmerican("0.22382632")).toBe("+347");
    expect(fairAmerican("0.5")).toBe("+100");
    expect(fairAmerican("1")).toBe("—");
    expect(formatDelta(1.44)).toBe("+1.4 pp");
    expect(formatDelta(-2.06)).toBe("-2.1 pp");
    expect(formatDelta(null)).toBe("—");
  });
});

describe("kalshi state", () => {
  it("is executable only with an open window and both asks", () => {
    const asks = { kalshi_home_ask: "0.70", kalshi_away_ask: "0.32" };
    expect(kalshiState(stub("2026-12-06T20:30:00Z", "in_window", asks))).toBe("executable");
    expect(kalshiState(stub("2026-12-06T20:30:00Z", "in_window", { kalshi_home_ask: "0.70" }))).toBe("partial");
    expect(kalshiState(stub("2026-12-06T20:30:00Z", "in_window"))).toBe("no_book");
    expect(kalshiState(stub("2026-12-06T20:30:00Z", "outside_window", asks))).toBe("outside_window");
    expect(kalshiState(stub("2026-12-06T20:30:00Z"))).toBe("none");
  });
});

describe("pre-window comparison", () => {
  const CONSENSUS_AT = "2026-12-06T08:57:32Z";
  const NOW = Date.parse("2026-12-06T09:11:40Z");
  const market = (extra: Partial<SlateGame["market"]> = {}): SlateGame["market"] =>
    stub("2026-12-06T20:30:00Z", "outside_window", {
      latest_home: "0.61000000",
      latest_away: "0.39000000",
      latest_observed_at: CONSENSUS_AT,
      latest_kalshi_home_ask: "0.6400",
      latest_kalshi_away_ask: "0.4200",
      latest_kalshi_observed_at: "2026-12-06T08:57:40Z",
      ...extra,
    }).market;

  it("is absent in window and when no valid Kalshi ask is stored", () => {
    expect(preWindowComparison(stub("2026-12-06T20:30:00Z", "in_window").market)).toBeNull();
    expect(preWindowComparison(stub("2026-12-06T20:30:00Z", "unavailable").market)).toBeNull();
    expect(preWindowComparison(market({ latest_kalshi_home_ask: null, latest_kalshi_away_ask: null }))).toBeNull();
    expect(preWindowComparison(market({ latest_kalshi_home_ask: "0.0000", latest_kalshi_away_ask: "1.0000" }))).toBeNull();
    expect(preWindowComparison(market({ latest_kalshi_home_ask: "", latest_kalshi_away_ask: "n/a" }))).toBeNull();
  });

  it("treats observations from one refresh run as comparable, within a small tolerance rather than to the second", () => {
    expect(preWindowComparison(market())?.basis).toBe("comparable");
    expect(preWindowComparison(market({ latest_kalshi_observed_at: CONSENSUS_AT }))?.basis).toBe("comparable");
    expect(preWindowComparison(market({ latest_kalshi_observed_at: "2026-12-06T09:02:32Z" }))?.basis).toBe("comparable"); // +5:00
    expect(preWindowComparison(market({ latest_kalshi_observed_at: "2026-12-06T08:52:32Z" }))?.basis).toBe("comparable"); // -5:00
  });

  it("marks observations more than five minutes apart as mismatched", () => {
    expect(preWindowComparison(market({ latest_kalshi_observed_at: "2026-12-06T09:02:33Z" }))?.basis).toBe("mismatched");
    expect(preWindowComparison(market({ latest_kalshi_observed_at: "2026-12-06T08:00:00Z" }))?.basis).toBe("mismatched");
  });

  it("is historical with an unknown time when a timestamp is missing or unreadable", () => {
    expect(preWindowComparison(market({ latest_kalshi_observed_at: null }))?.basis).toBe("time_unknown");
    expect(preWindowComparison(market({ latest_kalshi_observed_at: undefined }))?.basis).toBe("time_unknown");
    expect(preWindowComparison(market({ latest_kalshi_observed_at: "yesterday" }))?.basis).toBe("time_unknown");
    expect(preWindowComparison(market({ latest_observed_at: null }))?.basis).toBe("time_unknown");
  });

  it("reports an ask with no consensus beside it", () => {
    expect(preWindowComparison(market({ latest_home: null, latest_away: null }))?.basis).toBe("no_consensus");
  });

  it("computes a difference only between two real probabilities", () => {
    expect(pairDelta("0.6400", "0.6100")).toBeCloseTo(3, 10);
    expect(pairDelta("0.4200", "0.3900")).toBeCloseTo(3, 10);
    expect(pairDelta(null, "0.61")).toBeNull();
    expect(pairDelta("0.64", undefined)).toBeNull();
    expect(pairDelta("", "0.61")).toBeNull();
    expect(pairDelta("0", "0.61")).toBeNull();
    expect(pairDelta("1", "0.61")).toBeNull();
    expect(pairDelta("abc", "0.61")).toBeNull();
  });

  it("gives a historical difference only for comparable observations and never an executable one", () => {
    const game = (extra: Partial<SlateGame["market"]>): SlateGame => ({ ...stub("2026-12-06T20:30:00Z"), market: market(extra) });
    const [away, home] = sideQuotes(game({}));
    expect(home.historicalDelta).toBeCloseTo(3, 10);
    expect(away.historicalDelta).toBeCloseTo(3, 10);
    expect(home.delta).toBeNull();
    expect(home.highlight).toBe(false);
    const [mismatchedAway, mismatchedHome] = sideQuotes(game({ latest_kalshi_observed_at: "2026-12-06T07:00:00Z" }));
    expect([mismatchedAway.historicalDelta, mismatchedHome.historicalDelta]).toEqual([null, null]);
    const [oneAway, oneHome] = sideQuotes(game({ latest_kalshi_away_ask: null }));
    expect(oneAway.historicalDelta).toBeNull();
    expect(oneHome.historicalDelta).toBeCloseTo(3, 10);
  });

  it("keeps the executable edge for in-window games and gives them no historical one", () => {
    const inWindow: SlateGame = {
      ...stub("2026-12-06T20:30:00Z", "in_window", {
        consensus_home: "0.60000000",
        consensus_away: "0.40000000",
        kalshi_home_ask: "0.6600",
        kalshi_away_ask: "0.3600",
      }),
    };
    const [away, home] = sideQuotes(inWindow);
    expect(home.delta).toBeCloseTo(6, 10);
    expect(home.highlight).toBe(true);
    expect([away.historicalDelta, home.historicalDelta]).toEqual([null, null]);
  });

  it("formats an age without ever reading a future time as negative", () => {
    const at = (offsetSeconds: number) => new Date(NOW - offsetSeconds * 1000).toISOString();
    expect(observationAge(at(20), NOW)).toBe("just now");
    expect(observationAge(at(14 * 60 + 8), NOW)).toBe("14m ago");
    expect(observationAge(at(3 * 3600), NOW)).toBe("3h ago");
    expect(observationAge(at(3 * 3600 + 5 * 60), NOW)).toBe("3h 5m ago");
    expect(observationAge(at(2 * 86400 + 3600), NOW)).toBe("2d ago");
    expect(observationAge(at(-600), NOW)).toBe("just now");
    expect(observationAge("not a time", NOW)).toBeNull();
    expect(observationAge(null, NOW)).toBeNull();
  });

  it("describes the observation and never calls it live or executable", () => {
    const notes = [
      market(),
      market({ latest_kalshi_observed_at: "2026-12-06T07:00:00Z" }),
      market({ latest_kalshi_observed_at: null }),
      market({ latest_home: null, latest_away: null }),
    ].map((value) => preWindowNote(preWindowComparison(value)!, NOW));
    expect(notes[0]).toBe("observed 14m ago");
    expect(notes[1]).toBe("Kalshi 2h 11m ago · consensus 14m ago · no Edge Δ");
    expect(notes[2]).toBe("observation time unknown · no Edge Δ");
    expect(notes[3]).toBe("Kalshi 14m ago · no consensus to compare");
    expect(notes.join(" ")).not.toMatch(/executable|live|current/i);
  });
});

describe("market summary", () => {
  const inWindowView = (overrides: Partial<NbaGameView["kalshi"][number]>[] = []): NbaGameView =>
    ({
      teams: { away: { team_id: "a", tricode: "AAA" }, home: { team_id: "h", tricode: "HHH" } },
      markets: { consensus: { available: true, home_probability: "0.60000000", away_probability: "0.40000000" } },
      kalshi: overrides.map((o) => ({ executable: true, yes_ask: "0.6500", ...o })),
      model: { available: true, home_probability: "0.80076514", away_probability: "0.19923486" },
      market: null,
    }) as unknown as NbaGameView;

  it("takes asks only from executable contracts, matched to the team by yes_team_id", () => {
    const both = marketSummary(inWindowView([{ yes_team_id: "h" }, { yes_team_id: "a", yes_ask: "0.3500" }]));
    expect(both.kind).toBe("executable");
    expect(both.rows.map((row) => row.ask)).toEqual(["0.3500", "0.6500"]);
    expect(both.rows[1].delta).toBeCloseTo(5, 6);
    expect(both.rows[1].highlight).toBe(true);
    expect(both.rows[0].delta).toBeCloseTo(-5, 6);
    const one = marketSummary(inWindowView([{ yes_team_id: "h" }]));
    expect(one.kind).toBe("partial");
    expect(one.rows[0].ask).toBeNull();
    const stale = marketSummary(inWindowView([{ yes_team_id: "h", executable: false }]));
    expect(stale.kind).toBe("none");
    expect(stale.rows[1].ask).toBeNull();
  });

  it("formats the Elo probabilities to one decimal", () => {
    const summary = marketSummary(inWindowView([]));
    expect(summary.rows.map((row) => row.elo)).toEqual(["19.9%", "80.1%"]);
  });

  it("builds the single status line from the label and the note", () => {
    const pre = preWindowComparison(stub("2026-12-06T20:30:00Z", "outside_window", {
      latest_home: "0.61", latest_away: "0.39", latest_observed_at: "2026-12-06T08:57:32Z",
      latest_kalshi_home_ask: "0.64", latest_kalshi_away_ask: "0.42", latest_kalshi_observed_at: "2026-12-06T08:57:40Z",
    }).market)!;
    expect(preWindowStrip(pre, Date.parse("2026-12-06T17:50:40Z"))).toBe("Pre-window · observed 8h 53m ago");
  });
});
