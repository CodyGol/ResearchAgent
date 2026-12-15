import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Screener } from "@/components/Screener";
import type { ScreenerPayload, ScreenerTeam } from "@/lib/screener";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

function team(overrides: Partial<ScreenerTeam> & Pick<ScreenerTeam, "team_abbr">): ScreenerTeam {
  return {
    team_name: overrides.team_abbr,
    series: [1, 0.5, 1.2],
    ats_wins: 14,
    ats_losses: 10,
    ats_pushes: 0,
    ats_roi_pct: 4.2,
    l10_wins: 6,
    l10_losses: 4,
    state_tag: "STEADY",
    home_series: [0.4],
    away_series: [-0.5],
    home_ats: { wins: 6, losses: 1, pushes: 0, roi_pct: 1, units: 0.1 },
    away_ats: { wins: 3, losses: 3, pushes: 0, roi_pct: -4.5, units: -0.27 },
    tonight_opponent: null,
    tonight_spread: null,
    tonight_kalshi: null,
    tonight_home: null,
    ...overrides,
  };
}

const BOARD: ScreenerPayload = {
  updated_at: "2026-12-15T10:04:00+00:00",
  teams: [
    team({ team_abbr: "MIN", team_name: "Minnesota Timberwolves", state_tag: "SURGING", ats_wins: 18, ats_losses: 8, ats_roi_pct: 22.4, l10_wins: 8, l10_losses: 2, series: [0.2, 1.1, 2.4], home_ats: { wins: 6, losses: 1, pushes: 0, roi_pct: 64.3, units: 4.45 }, home_series: [1, 4.45] }),
    team({ team_abbr: "CLE", state_tag: "PAPER_TIGER", ats_roi_pct: -19.8, tonight_opponent: "SAS", tonight_spread: 4.5, tonight_kalshi: 0.41 }),
    team({ team_abbr: "PHX", state_tag: "SLUMPING", ats_roi_pct: -12.4 }),
  ],
};

function loadBoard() {
  return Promise.resolve(BOARD);
}

describe("ATS screener", () => {
  it("filters by regime and links the ticker to the team page", async () => {
    render(<Screener load={loadBoard} />);
    expect(await screen.findByRole("link", { name: "MIN" })).toHaveAttribute("href", "/team/MIN");
    expect(screen.getByText("+22.4%")).toHaveClass("text-[#10B981]");
    expect(screen.getAllByText("COLD").length).toBeGreaterThan(1);
    expect(screen.getAllByText(/41¢/).some((node) => node.className.includes("text-[#F59E0B]"))).toBe(true);
    expect(screen.queryByText("Season Trend")).not.toBeInTheDocument();
    expect(screen.getByText("Flat -110 cumulative units")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Surging" }));
    expect(screen.getByRole("link", { name: "MIN" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "CLE" })).not.toBeInTheDocument();

    fireEvent.click(within(screen.getByRole("group", { name: "Regime" })).getByRole("button", { name: "All" }));
    fireEvent.click(within(screen.getByRole("group", { name: "Location" })).getByRole("button", { name: "Home" }));
    expect(screen.getByText("+64.3%")).toHaveClass("text-[#10B981]");
    expect(screen.queryByText("+22.4%")).not.toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("group", { name: "Location" })).getByRole("button", { name: "All" }));
    fireEvent.change(screen.getByLabelText("Team ticker"), { target: { value: "phx" } });
    expect(screen.getByRole("link", { name: "PHX" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "MIN" })).not.toBeInTheDocument();
  });
});
