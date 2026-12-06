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
  latestAvailableDate,
  slateDate,
} from "@/lib/nbaMarket";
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
