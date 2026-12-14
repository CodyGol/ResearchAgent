import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RadarScreen } from "@/components/RadarScreen";
import type { RadarPayload } from "@/lib/radar";

const board: RadarPayload = {
  last_tick_at: "2026-12-14T20:00:00+00:00",
  games: [
    {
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
      alerts: [
        {
          rule_type: "BUY_LOW_FAV",
          headline: "BOS -7.5 down 12",
          context_line: "Pregame favorite BOS -7.5 is trailing by 12 in Q2.",
          created_at: "2026-12-14T20:00:00+00:00",
          expires_at: "2026-12-14T20:10:00+00:00",
        },
      ],
    },
    {
      game_id: "0022600356",
      away_team: "BKN",
      home_team: "DET",
      away_score: 0,
      home_score: 0,
      period: 0,
      clock: "",
      game_status: 1,
      pregame_favorite: null,
      pregame_spread: null,
      away_3pt: "",
      home_3pt: "",
      away_to: 0,
      home_to: 0,
      current_run_text: "",
      updated_at: "2026-12-14T20:00:00+00:00",
      alerts: [],
    },
  ],
};

describe("RadarScreen", () => {
  it("shows the live card, the alert, and filters the slate", async () => {
    render(<RadarScreen load={() => Promise.resolve(board)} intervalMs={60_000} />);

    expect(await screen.findByText("Q2 5:42")).toBeInTheDocument();
    expect(screen.getByText("BUY-LOW FAV")).toBeInTheDocument();
    expect(screen.getByText("BOS -7.5 down 12")).toBeInTheDocument();
    expect(screen.getByText("TOR 12-2 run")).toBeInTheDocument();
    expect(screen.getByText(/3PT: TOR 8\/14 \(57%\) \| BOS 3\/17 \(18%\)/)).toBeInTheDocument();
    expect(screen.getByText(/TO: 6 - 4/)).toBeInTheDocument();
    expect(screen.getByText("Pre: BOS -7.5")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Alerts" }));
    expect(screen.getByText("Q2 5:42")).toBeInTheDocument();
    expect(screen.queryByText("Scheduled")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Live" }));
    expect(screen.queryByText("Scheduled")).not.toBeInTheDocument();
    expect(screen.getByText("TOR 12-2 run")).toBeInTheDocument();
  });
});
