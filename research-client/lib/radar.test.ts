import { describe, expect, it } from "vitest";
import { canonicalTeam, favoriteIsTrailing, formatGameClock, formatSpread, formatStatus, matchesFilter, threePointTone, type RadarGame } from "@/lib/radar";
import { teamColor } from "@/lib/nbaColors";

function game(overrides: Partial<RadarGame> = {}): RadarGame {
  return {
    game_id: "0022600355",
    away_team: "TOR",
    home_team: "BOS",
    away_score: 40,
    home_score: 28,
    period: 2,
    clock: "PT05M42.00S",
    game_status: 2,
    pregame_favorite: "BOS",
    pregame_spread: -7.5,
    away_3pt: "8/14 (57%)",
    home_3pt: "3/17 (18%)",
    away_to: 6,
    home_to: 4,
    current_run_text: "TOR 12-2",
    updated_at: "2026-12-14T20:00:00+00:00",
    alerts: [],
    ...overrides,
  };
}

describe("radar display", () => {
  it("formats the live clock, scheduled, and final states", () => {
    expect(formatStatus(game())).toBe("Q2 5:42");
    expect(formatStatus(game({ game_status: 1, period: 0, clock: "" }))).toBe("Scheduled");
    expect(formatStatus(game({ game_status: 3, clock: "" }))).toBe("Final");
    expect(formatGameClock("PT00M36.50S")).toBe("0:36");
    expect(formatGameClock("PT10M003.00S")).toBe("10:03");
    expect(formatStatus(game({ clock: "7:51", period: 1 }))).toBe("Q1 7:51");
  });

  it("formats the pregame spread badge", () => {
    expect(formatSpread("BOS", -7.5)).toBe("Pre: BOS -7.5");
    expect(formatSpread("BOS", -7)).toBe("Pre: BOS -7");
    expect(formatSpread(null, null)).toBeNull();
  });

  it("filters live games and games with an alert", () => {
    const live = game();
    const alerted = game({ game_status: 1, alerts: [{ rule_type: "BUY_LOW_FAV", headline: "x", context_line: "y", created_at: "", expires_at: "" }] });
    const final = game({ game_status: 3, alerts: [] });

    expect(matchesFilter(live, "live")).toBe(true);
    expect(matchesFilter(final, "live")).toBe(false);
    expect(matchesFilter(alerted, "alerts")).toBe(true);
    expect(matchesFilter(live, "alerts")).toBe(false);
    expect(matchesFilter(final, "all")).toBe(true);
  });

  it("flags cold and hot threes only after four attempts, and a trailing favorite", () => {
    expect(threePointTone("3/17 (18%)")).toBe("cold");
    expect(threePointTone("8/14 (57%)")).toBe("hot");
    expect(threePointTone("1/3 (33%)")).toBe("neutral");
    expect(threePointTone("4/10 (30%)")).toBe("neutral");
    expect(favoriteIsTrailing(game())).toBe(true);
    expect(favoriteIsTrailing(game({ home_score: 50 }))).toBe(false);
    expect(favoriteIsTrailing(game({ game_status: 1 }))).toBe(false);
    expect(canonicalTeam("GS")).toBe("GSW");
    expect(canonicalTeam("UTAH")).toBe("UTA");
    expect(teamColor("NY")).toBe(teamColor("NYK"));
    expect(teamColor("WSH")).toBe(teamColor("WAS"));
    expect(teamColor("NO")).toBe(teamColor("NOP"));
  });
});
