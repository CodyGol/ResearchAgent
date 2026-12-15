import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TeamTicker } from "@/components/TeamTicker";
import type { TeamHistory } from "@/lib/screener";

const HISTORY: TeamHistory = {
  team_abbr: "DAL",
  team_name: "Dallas Mavericks",
  ats_roi_pct: 11.4,
  cumulative_units: 2.64,
  state_tag: "SURGING",
  next_game: { opponent: "MIL", spread: -7.5, kalshi: 0.62, home: true },
  season_ats: { wins: 15, losses: 8, pushes: 0 },
  l10: { wins: 7, losses: 3, pushes: 0 },
  home_ats: { wins: 8, losses: 3, pushes: 0 },
  away_ats: { wins: 7, losses: 5, pushes: 0 },
  fav_ats: { wins: 6, losses: 5, pushes: 0 },
  dog_ats: { wins: 9, losses: 3, pushes: 0 },
  avg_margin: 1.8,
  games: [
    {
      date: "2026-10-21",
      opponent: "HOU",
      home: false,
      spread: 9.5,
      team_score: 101,
      opp_score: 119,
      result: "MISSED",
      ats_margin: -8.5,
      units: -1,
      cumulative: -1,
    },
    {
      date: "2026-12-14",
      opponent: "MIL",
      home: true,
      spread: -7.5,
      team_score: 119,
      opp_score: 104,
      result: "COVERED",
      ats_margin: 7.5,
      units: 0.9091,
      cumulative: 2.64,
    },
  ],
};

function loadDal() {
  return Promise.resolve(HISTORY);
}

describe("Team ticker", () => {
  it("shows the season header, splits, and the latest cover", async () => {
    render(<TeamTicker abbr="DAL" load={loadDal} />);
    expect(await screen.findByRole("heading", { name: "DAL" })).toBeInTheDocument();
    expect(screen.getByText("Dallas Mavericks")).toBeInTheDocument();
    expect(screen.getByText("+11.4%")).toBeInTheDocument();
    expect(screen.getAllByText("+2.64").length).toBeGreaterThan(0);
    expect(screen.getByText("SURGING")).toBeInTheDocument();
    expect(screen.getByText("vs MIL -7.5 · 62¢")).toBeInTheDocument();
    expect(screen.getByText("15-8")).toBeInTheDocument();
    expect(screen.getByText("COVERED")).toHaveClass("text-[#10B981]");
    expect(screen.getByText("119–104")).toBeInTheDocument();
  });
});
