import { describe, expect, it } from "vitest";
import {
  bookmakerName,
  formatClockTime,
  formatForm,
  formatLeagueDay,
  formatMoment,
  formatMonthDay,
  formatSize,
  formatTipoff,
  teamCode,
} from "@/lib/nbaFormat";

const PST = "America/Los_Angeles";

describe("timestamps", () => {
  it("formats a clock time with the zone abbreviation", () => {
    expect(formatClockTime("2026-12-06T09:30:00Z", PST)).toBe("1:30 AM PST");
    expect(formatClockTime("2026-12-06T20:30:00Z", PST)).toBe("12:30 PM PST");
    expect(formatClockTime("2026-12-06T20:30:00Z", "America/New_York")).toBe("3:30 PM EST");
  });

  it("formats the tip-off and an observation moment in the zone, rolling the date with the zone", () => {
    expect(formatTipoff("2026-12-06T20:30:00Z", PST)).toBe("Dec 6 · 12:30 PM PST");
    expect(formatMoment("2026-12-06T09:30:00Z", PST)).toBe("Dec 6, 1:30 AM PST");
    expect(formatMonthDay("2026-12-04T03:00:00Z", PST)).toBe("Dec 3");
  });

  it("never prints a raw ISO string: an unreadable or missing value is a dash", () => {
    for (const value of [null, undefined, "", "not a time"]) {
      expect(formatClockTime(value, PST)).toBe("—");
      expect(formatTipoff(value, PST)).toBe("—");
      expect(formatMoment(value, PST)).toBe("—");
    }
  });

  it("formats a league date without shifting it by any zone", () => {
    expect(formatLeagueDay("2026-12-01")).toBe("Dec 1");
    expect(formatLeagueDay("2026-12-01T00:00:00Z")).toBe("Dec 1");
    expect(formatLeagueDay("soon")).toBe("—");
    expect(formatLeagueDay(null)).toBe("—");
  });
});

describe("names and sizes", () => {
  it("formats bookmaker keys, with a readable fallback for unknown books", () => {
    expect(bookmakerName("betmgm")).toBe("BetMGM");
    expect(bookmakerName("draftkings")).toBe("DraftKings");
    expect(bookmakerName("fanduel")).toBe("FanDuel");
    expect(bookmakerName("betonlineag")).toBe("BetOnline");
    expect(bookmakerName("FANDUEL")).toBe("FanDuel");
    expect(bookmakerName("some_new_book")).toBe("Some New Book");
  });

  it("formats contract sizes with thousands separators and no decimals", () => {
    expect(formatSize("211181.31")).toBe("211,181");
    expect(formatSize(79523.31)).toBe("79,523");
    expect(formatSize(null)).toBe("—");
    expect(formatSize("n/a")).toBe("—");
  });

  it("maps official team names to tricodes and leaves unknown names as written", () => {
    expect(teamCode("Sacramento Kings")).toBe("SAC");
    expect(teamCode("Los Angeles Clippers")).toBe("LAC");
    expect(teamCode("Seattle SuperSonics")).toBe("Seattle SuperSonics");
    expect(teamCode(null)).toBe("—");
  });

  it("joins the last five into one string", () => {
    expect(formatForm(["W", "L", "L", "L", "L"])).toBe("WLLLL");
    expect(formatForm([])).toBeNull();
    expect(formatForm(undefined)).toBeNull();
  });
});
