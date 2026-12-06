import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MatchupSnapshotSection } from "@/components/MatchupSnapshot";
import type { EfficiencySide, FourFactors, MatchupSnapshot, RatingSet } from "@/lib/nbaMatchup";

const AWAY = { tricode: "UTA", name: "Utah Jazz" };
const HOME = { tricode: "POR", name: "Portland Trail Blazers" };

const rating = (ortg: number, drtg: number, games = 82): RatingSet => ({ games, ortg, drtg, net_rtg: ortg - drtg });

function eff(season: RatingSet, last10: RatingSet, split: RatingSet, label: "Home" | "Road"): EfficiencySide {
  return { season, last10, split, split_label: label };
}

const FACTORS_AWAY: FourFactors = { pace: 100.2, efg_pct: 0.55, tov_pct: 0.14, oreb_pct: 0.27, dreb_pct: 0.73, ftr: 0.25, three_par: 0.4 };
const FACTORS_HOME: FourFactors = { pace: 98.1, efg_pct: 0.53, tov_pct: 0.12, oreb_pct: 0.27, dreb_pct: 0.74, ftr: 0.27, three_par: 0.38 };

function snapshot(overrides: Partial<MatchupSnapshot> = {}): MatchupSnapshot {
  return {
    schedule: {
      away: { rest_days: 0, is_b2b: true, is_3_in_4: true },
      home: { rest_days: 2, is_b2b: false, is_3_in_4: false },
      rest_edge: 2,
    },
    line_movement: {
      open_home_prob: "0.61000000",
      current_home_prob: "0.65000000",
      home_prob_delta: "0.04000000",
      observation_count: 3,
      first_observed_at: "2026-12-05T15:00:00Z",
      last_observed_at: "2026-12-06T18:00:00Z",
    },
    efficiency: {
      away: eff(rating(118, 112), rating(120, 110), rating(115, 113), "Road"),
      home: eff(rating(110, 114), rating(108, 116), rating(112, 111), "Home"),
    },
    four_factors: { away: FACTORS_AWAY, home: FACTORS_HOME },
    injuries: {
      away: {
        out_count: 1,
        doubtful_count: 0,
        questionable_count: 1,
        notable_players: ["Lauri Markkanen"],
        players: [
          { player_name: "Lauri Markkanen", status: "OUT", reason: "Left ankle sprain", mpg: 33.4, usg_pct: 0.27, on_off_net_rtg: 4.2 },
          { player_name: "Keyonte George", status: "Questionable", reason: null, mpg: null, usg_pct: null, on_off_net_rtg: null },
        ],
      },
      home: { out_count: 0, doubtful_count: 0, questionable_count: 0, notable_players: [], players: [] },
      report_at: "2026-12-06T17:30:00Z",
    },
    team_stats_captured_at: "2026-12-06T12:00:00Z",
    injuries_captured_at: "2026-12-06T17:31:00Z",
    ...overrides,
  };
}

const show = (value: MatchupSnapshot | null | undefined) =>
  render(<MatchupSnapshotSection snapshot={value} away={AWAY} home={HOME} />);

describe("Matchup Snapshot: efficiency & form", () => {
  it("compares net rating, ORtg/DRtg, and the road-versus-home split with the stronger side marked", () => {
    show(snapshot());
    const block = screen.getByTestId("block-efficiency");
    expect(within(screen.getByTestId("row-net-season")).getByTestId("row-net-season-away")).toHaveTextContent("+6.0");
    expect(screen.getByTestId("row-net-season-home")).toHaveTextContent("-4.0");
    expect(screen.getByTestId("row-net-season")).toHaveAttribute("data-stronger", "away");
    expect(screen.getByTestId("row-net-l10-away")).toHaveTextContent("+10.0");
    expect(screen.getByTestId("row-ortg-season-away")).toHaveTextContent("118.0");
    expect(screen.getByTestId("row-ortg-l10-home")).toHaveTextContent("108.0");
    // A lower DRtg is stronger: POR 114 vs UTA 112 means UTA is stronger.
    expect(screen.getByTestId("row-drtg-season")).toHaveAttribute("data-stronger", "away");
    expect(screen.getByTestId("row-net-split-away")).toHaveTextContent("+2.0");
    expect(screen.getByTestId("row-net-split-home")).toHaveTextContent("+1.0");
    expect(screen.getByTestId("row-net-split")).toHaveAttribute("data-stronger", "away");
    expect(block).toHaveTextContent("UTA on the road with POR at home");
  });

  it("shows dashes and a notice when ratings are null", () => {
    show(snapshot({ efficiency: null }));
    expect(screen.getByTestId("efficiency-missing")).toBeInTheDocument();
    expect(screen.getByTestId("row-net-season-away")).toHaveTextContent("—");
    expect(screen.getByTestId("row-net-season")).toHaveAttribute("data-stronger", "none");
  });

  it("shows a dash for a single missing value and highlights no one", () => {
    const partial = snapshot();
    partial.efficiency!.home!.last10 = null;
    show(partial);
    expect(screen.getByTestId("row-net-l10-home")).toHaveTextContent("—");
    expect(screen.getByTestId("row-net-l10")).toHaveAttribute("data-stronger", "none");
    expect(screen.getByTestId("row-net-season")).toHaveAttribute("data-stronger", "away");
  });
});

describe("Matchup Snapshot: four factors and pace", () => {
  it("shows each factor and treats a lower turnover rate as stronger", () => {
    show(snapshot());
    expect(screen.getByTestId("row-pace-away")).toHaveTextContent("100.2");
    expect(screen.getByTestId("row-efg-away")).toHaveTextContent("55.0%");
    expect(screen.getByTestId("row-efg")).toHaveAttribute("data-stronger", "away");
    expect(screen.getByTestId("row-tov")).toHaveAttribute("data-stronger", "home");
    expect(screen.getByTestId("row-oreb")).toHaveAttribute("data-stronger", "none");
    expect(screen.getByTestId("row-ftr")).toHaveAttribute("data-stronger", "home");
    expect(screen.getByTestId("row-three-par-home")).toHaveTextContent("38.0%");
  });

  it("does not highlight style metrics", () => {
    show(snapshot());
    expect(screen.getByTestId("row-pace")).toHaveAttribute("data-stronger", "none");
    expect(screen.getByTestId("row-three-par")).toHaveAttribute("data-stronger", "none");
  });

  it("shows dashes when the factors are null", () => {
    show(snapshot({ four_factors: null }));
    expect(screen.getByTestId("factors-missing")).toBeInTheDocument();
    expect(screen.getByTestId("row-efg-home")).toHaveTextContent("—");
    expect(screen.getByTestId("row-pace-away")).toHaveTextContent("—");
  });
});

describe("Matchup Snapshot: availability & lineup context", () => {
  it("shows the rest strip, the rest edge, and market movement", () => {
    show(snapshot());
    expect(screen.getByTestId("strip-rest-away")).toHaveTextContent("UTA");
    expect(screen.getByTestId("strip-rest-away")).toHaveTextContent("B2B");
    expect(screen.getByTestId("strip-rest-away")).toHaveTextContent("3-in-4");
    expect(screen.getByTestId("strip-rest-home")).toHaveTextContent("2d rest");
    expect(screen.getByTestId("strip-rest-edge")).toHaveTextContent("POR +2");
    const movement = screen.getByTestId("strip-movement");
    expect(movement).toHaveTextContent("Open 61.0% → 65.0%");
    expect(movement).toHaveTextContent("+4.0 pp");
    expect(movement).toHaveTextContent("3 snapshots");
  });

  it("lists injured players with status badges and the metrics that are present", () => {
    show(snapshot());
    const away = screen.getByTestId("injuries-away");
    const players = within(away).getAllByTestId("injury-player");
    expect(players).toHaveLength(2);
    expect(players[0]).toHaveAttribute("data-status", "OUT");
    expect(players[0]).toHaveTextContent("Lauri Markkanen");
    expect(players[0]).toHaveTextContent("33.4 MPG");
    expect(players[0]).toHaveTextContent("27.0% USG");
    expect(players[0]).toHaveTextContent("On/Off +4.2");
    expect(players[0]).toHaveTextContent("Left ankle sprain");
    expect(players[1]).toHaveAttribute("data-status", "Questionable");
    expect(players[1]).not.toHaveTextContent("MPG");
    expect(away).toHaveTextContent("1 OUT · 1 Q");
    expect(within(screen.getByTestId("injuries-home")).getByText("No players listed on the report.")).toBeInTheDocument();
  });

  it("marks a team without a report as unavailable rather than healthy", () => {
    const value = snapshot();
    value.injuries!.home = null;
    show(value);
    expect(screen.getByTestId("injuries-home-missing")).toHaveTextContent("not available");
    expect(screen.getByTestId("injuries-away")).toBeInTheDocument();
  });

  it("shows dashes for every null part of the strip and injuries", () => {
    show(snapshot({ schedule: null, line_movement: null, injuries: null }));
    expect(screen.getByTestId("strip-rest")).toHaveTextContent("—");
    expect(screen.getByTestId("strip-movement")).toHaveTextContent("—");
    expect(screen.getByTestId("injuries-away-missing")).toBeInTheDocument();
    expect(screen.getByTestId("injuries-home-missing")).toBeInTheDocument();
  });

  it("shows a dash for an unknown rest edge", () => {
    const value = snapshot();
    value.schedule = { away: { rest_days: null, is_b2b: false, is_3_in_4: false }, home: { rest_days: 1, is_b2b: false, is_3_in_4: false }, rest_edge: null };
    show(value);
    expect(screen.getByTestId("strip-rest-away")).toHaveTextContent("—");
    expect(screen.getByTestId("strip-rest-edge")).toHaveTextContent("—");
  });

  it("shows a single observation without a delta", () => {
    const value = snapshot();
    value.line_movement = { ...value.line_movement!, observation_count: 1, home_prob_delta: "0" };
    show(value);
    expect(screen.getByTestId("strip-movement")).toHaveTextContent("1 snapshot");
    expect(screen.getByTestId("strip-movement")).not.toHaveTextContent("pp");
  });
});

describe("Matchup Snapshot: whole section", () => {
  it("writes capture times as readable local times and never as raw ISO strings", () => {
    render(
      <MatchupSnapshotSection
        snapshot={snapshot()}
        away={{ tricode: "UTA", name: "Utah Jazz" }}
        home={{ tricode: "POR", name: "Portland Trail Blazers" }}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(screen.getByTestId("stats-captured")).toHaveTextContent("Team stats captured Dec 6, 4:00 AM PST.");
    expect(screen.getByTestId("block-availability")).toHaveTextContent("Official NBA injury report as of");
    expect(screen.getByTestId("matchup-snapshot").textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T/);
    expect(screen.getByTestId("block-availability")).toHaveTextContent("Availability & Rest");
  });

  it("says so when the backend sends no snapshot", () => {
    show(null);
    expect(screen.getByTestId("matchup-missing")).toBeInTheDocument();
    show(undefined);
    expect(screen.getAllByTestId("matchup-missing")).toHaveLength(2);
  });

  it("frames the section as a comparison, not a recommendation, and omits noise stats", () => {
    show(snapshot());
    const section = screen.getByTestId("matchup-snapshot");
    expect(section).toHaveTextContent("not a recommendation");
    for (const noise of [/\bPPG\b/, /\bRPG\b/, /\bAPG\b/, /\bATS\b/, /over\/under/i, /head-to-head/i, /Points scored/, /Points allowed/]) {
      expect(section.textContent).not.toMatch(noise);
    }
  });
});
