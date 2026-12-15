import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AtsBoard } from "@/components/AtsBoard";
import type { TeamRow, TeamStatePayload } from "@/lib/ats";

function team(overrides: Partial<TeamRow> & Pick<TeamRow, "team_abbr">): TeamRow {
  return {
    team_name: overrides.team_abbr,
    wins: 14,
    losses: 12,
    win_pct: 0.538,
    point_diff: 2.4,
    streak: "W2",
    l10_wins: 6,
    l10_losses: 4,
    ats_wins: 14,
    ats_losses: 10,
    ats_pushes: 0,
    ats_win_pct: 58.3,
    ats_margin: 1.4,
    ats_roi_pct: 4.2,
    back_net_units: 1.0,
    fade_net_units: -3.2,
    fade_roi_pct: -8.1,
    state_tag: "STEADY",
    updated_at: "2026-12-15T10:04:00+00:00",
    ...overrides,
  };
}

const BOARD: TeamStatePayload = {
  updated_at: "2026-12-15T10:04:00+00:00",
  teams: [
    team({ team_abbr: "MIN", state_tag: "SURGING", ats_wins: 18, ats_losses: 8, ats_pushes: 0, ats_win_pct: 69.2, ats_margin: 5.7, ats_roi_pct: 22.4, back_net_units: 5.82, fade_net_units: -10.55, fade_roi_pct: -40.6, l10_wins: 8, l10_losses: 2, streak: "W4", wins: 20, losses: 8 }),
    team({ team_abbr: "CLE", state_tag: "PAPER_TIGER", ats_wins: 8, ats_losses: 16, ats_pushes: 1, ats_win_pct: 33.3, ats_margin: -4.1, ats_roi_pct: -19.8, back_net_units: -4.75, fade_net_units: 2.55, fade_roi_pct: 10.6, l10_wins: 3, l10_losses: 7, streak: "L3", wins: 18, losses: 8 }),
    team({ team_abbr: "PHX", state_tag: "SLUMPING", ats_wins: 9, ats_losses: 15, ats_pushes: 0, ats_win_pct: 37.5, ats_margin: -2.2, ats_roi_pct: -12.4, back_net_units: -2.98, fade_net_units: 1.18, fade_roi_pct: 4.9, l10_wins: 2, l10_losses: 8, streak: "L4", wins: 10, losses: 16 }),
    team({ team_abbr: "SAC", ats_wins: 12, ats_losses: 12, ats_pushes: 0, ats_win_pct: 50, ats_margin: 0.1, ats_roi_pct: 1.2, back_net_units: 0.29, fade_net_units: -2.47, fade_roi_pct: -10.3, wins: 12, losses: 14 }),
  ],
};

describe("ATS leaderboard", () => {
  it("ranks back ROI first and fades the bottom of the board", async () => {
    render(<AtsBoard load={() => Promise.resolve(BOARD)} />);

    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("NBA ATS Profitability · 2026–27");
    expect(screen.getByText("Flat -110 unit ROI — who to back and who to fade this season")).toBeInTheDocument();
    expect(screen.getByTestId("ats-updated")).toHaveTextContent("Dec 15, 10:04 UTC");
    expect(screen.getByRole("link", { name: "ATS ROI" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: "Live Radar" })).toHaveAttribute("href", "/radar");
    expect(screen.getByTestId("outlier-count")).toHaveTextContent("2");
    expect(screen.getByText("SURGING")).toHaveClass("text-emerald-300");
    expect(screen.getByText("PAPER TIGER")).toHaveClass("text-amber-300");
    expect(screen.queryByText("STEADY")).not.toBeInTheDocument();

    const rows = screen.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("MIN");
    expect(rows[1]).toHaveTextContent("+22.4%");
    expect(rows[1]).toHaveTextContent("18-8-0");
    expect(rows[4]).toHaveTextContent("CLE");

    fireEvent.click(rows[1]);
    expect(screen.getByTestId("team-detail-MIN")).toHaveTextContent("POINT DIFF");
    expect(screen.getByTestId("team-detail-MIN")).toHaveTextContent("8-2");
    expect(screen.getByTestId("team-detail-MIN")).toHaveTextContent("W4");
    fireEvent.click(rows[1]);
    expect(screen.queryByTestId("team-detail-MIN")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Best to Fade" }));
    const faded = screen.getAllByRole("row");
    expect(faded[1]).toHaveTextContent("CLE");
    expect(faded[1]).toHaveTextContent("+10.6%");
    expect(faded[4]).toHaveTextContent("MIN");

    fireEvent.click(screen.getByRole("button", { name: /^Team/ }));
    const alpha = screen.getAllByRole("row");
    expect(alpha[1]).toHaveTextContent("CLE");
    expect(alpha[2]).toHaveTextContent("MIN");
    expect(alpha[3]).toHaveTextContent("PHX");
    expect(alpha[4]).toHaveTextContent("SAC");
  });

  it("switches to the 2026 NFL season and shows ties instead of L10", async () => {
    const nfl: TeamStatePayload = {
      updated_at: "2026-12-15T10:04:00+00:00",
      teams: [
        team({
          team_abbr: "SF",
          team_name: "San Francisco 49ers",
          wins: 10,
          losses: 3,
          ties: 1,
          streak: "W3",
          l10_wins: null,
          l10_losses: null,
          state_tag: "SURGING",
          ats_wins: 10,
          ats_losses: 3,
          ats_pushes: 0,
          ats_roi_pct: 24.5,
          fade_roi_pct: -33.6,
        }),
      ],
    };
    const load = (league: "nba" | "nfl") => Promise.resolve(league === "nfl" ? nfl : BOARD);
    render(<AtsBoard load={load} />);
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("NBA ATS Profitability · 2026–27");

    fireEvent.click(screen.getByRole("button", { name: "NFL" }));
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("NFL ATS Profitability · 2026");
    expect(screen.getByText("2026 NFL Season")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Streak/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /L10/ })).not.toBeInTheDocument();
    expect(screen.getByText("10-3-1")).toBeInTheDocument();
    expect(screen.getAllByText("SF").length).toBeGreaterThan(0);
  });
});
