import { describe, expect, it } from "vitest";
import {
  formatEdge,
  formatPoints,
  formatProbability,
  formatRate,
  formatRating,
  injuryFlag,
  movementLine,
  restPills,
  sideRestEdge,
  stronger,
  type LineMovement,
  type ScheduleContext,
} from "@/lib/nbaMatchup";

function move(overrides: Partial<LineMovement> = {}): LineMovement {
  return {
    open_home_prob: "0.61000000",
    current_home_prob: "0.65000000",
    home_prob_delta: "0.04000000",
    observation_count: 3,
    first_observed_at: "2026-12-05T15:00:00Z",
    last_observed_at: "2026-12-06T18:00:00Z",
    ...overrides,
  };
}

describe("movementLine", () => {
  it("formats the open and current home consensus with a direction", () => {
    expect(movementLine(move())).toEqual({ text: "Open 61% → 65%", direction: "up" });
    expect(movementLine(move({ current_home_prob: "0.57", home_prob_delta: "-0.04" }))).toEqual({
      text: "Open 61% → 57%",
      direction: "down",
    });
  });

  it("requires two observations", () => {
    expect(movementLine(move({ observation_count: 1 }))).toBeNull();
    expect(movementLine(move({ observation_count: 2 }))).not.toBeNull();
  });

  it("requires a move of at least one point", () => {
    expect(movementLine(move({ home_prob_delta: "0.0099" }))).toBeNull();
    expect(movementLine(move({ home_prob_delta: "0.01" }))).not.toBeNull();
    expect(movementLine(move({ home_prob_delta: "-0.01" }))).not.toBeNull();
  });

  it("returns null for missing data", () => {
    expect(movementLine(null)).toBeNull();
    expect(movementLine(undefined)).toBeNull();
    expect(movementLine(move({ home_prob_delta: null }))).toBeNull();
    expect(movementLine(move({ open_home_prob: null }))).toBeNull();
  });
});

describe("rest pills", () => {
  const rested = { rest_days: 3, is_b2b: false, is_3_in_4: false };
  it("shows nothing for an ordinary schedule", () => {
    expect(restPills(rested, 1)).toEqual([]);
    expect(restPills(undefined, 3)).toEqual([]);
  });
  it("shows B2B and 3-in-4", () => {
    expect(restPills({ rest_days: 0, is_b2b: true, is_3_in_4: true }, null).map((p) => p.label)).toEqual(["B2B", "3-in-4"]);
  });
  it("shows a rest edge only at two or more days", () => {
    expect(restPills(rested, 1)).toEqual([]);
    expect(restPills(rested, 2)).toEqual([{ label: "Rest +2", kind: "rest" }]);
    expect(restPills(rested, null)).toEqual([]);
    expect(restPills(rested, -3)).toEqual([]);
  });
  it("signs the edge from each side's view", () => {
    const schedule: ScheduleContext = { away: rested, home: rested, rest_edge: 2 };
    expect(sideRestEdge(schedule, "home")).toBe(2);
    expect(sideRestEdge(schedule, "away")).toBe(-2);
    expect(sideRestEdge({ ...schedule, rest_edge: null }, "home")).toBeNull();
    expect(sideRestEdge(null, "home")).toBeNull();
  });
});

describe("injuryFlag", () => {
  it("summarizes counts and keeps notable names", () => {
    const flag = injuryFlag({ out_count: 2, doubtful_count: 0, questionable_count: 1, notable_players: ["A B"] });
    expect(flag).toEqual({ counts: "2 OUT · 1 Q", names: ["A B"], hasOut: true });
  });
  it("is hidden without data or without listed players", () => {
    expect(injuryFlag(null)).toBeNull();
    expect(injuryFlag(undefined)).toBeNull();
    expect(injuryFlag({ out_count: 0, doubtful_count: 0, questionable_count: 0, notable_players: [] })).toBeNull();
  });
});

describe("comparison helpers", () => {
  it("picks the stronger side and ignores ties and nulls", () => {
    expect(stronger(5, 3, true)).toBe("away");
    expect(stronger(5, 3, false)).toBe("home");
    expect(stronger(3, 3, true)).toBeNull();
    expect(stronger(null, 3, true)).toBeNull();
    expect(stronger(3, undefined, false)).toBeNull();
  });
  it("formats values and uses a dash for null", () => {
    expect(formatRating(4.25, true)).toBe("+4.3");
    expect(formatRating(-1.04, true)).toBe("-1.0");
    expect(formatRating(null)).toBe("—");
    expect(formatRate(0.5432)).toBe("54.3%");
    expect(formatRate(null)).toBe("—");
    expect(formatProbability("0.65")).toBe("65.0%");
    expect(formatProbability(null)).toBe("—");
    expect(formatPoints("0.04")).toBe("+4.0 pp");
    expect(formatPoints("-0.025")).toBe("-2.5 pp");
    expect(formatPoints(null)).toBe("—");
    expect(formatEdge(2, "UTA", "POR")).toBe("POR +2");
    expect(formatEdge(-1, "UTA", "POR")).toBe("UTA +1");
    expect(formatEdge(0, "UTA", "POR")).toBe("Even");
    expect(formatEdge(null, "UTA", "POR")).toBe("—");
  });
});
