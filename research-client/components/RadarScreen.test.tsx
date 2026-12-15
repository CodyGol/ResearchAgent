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
      kalshi_away_bid: 39,
      kalshi_away_ask: 41,
      kalshi_home_bid: 60,
      kalshi_home_ask: 62,
      away_state: {
        state_tag: "SURGING",
        streak: "W4",
        l10: "7-3",
        ats_record: "14-10",
        ats_roi_pct: 11.2,
        point_diff: 4.5,
      },
      home_state: {
        state_tag: "PAPER_TIGER",
        streak: "L1",
        l10: "5-5",
        ats_record: "11-15",
        ats_roi_pct: -19.8,
        point_diff: 0.4,
      },
      alerts: [
        {
          rule_type: "BUY_LOW_FAV",
          headline: "BOS -7.5 down 12",
          context_line: "Pregame favorite BOS -7.5 is trailing by 12 in Q2.",
          created_at: "2026-12-14T20:00:00+00:00",
          expires_at: "2026-12-14T20:10:00+00:00",
          kalshi_away_ask: 33,
          kalshi_home_ask: 70,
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
      away_state: {
        state_tag: "STEADY",
        streak: "W1",
        l10: "5-5",
        ats_record: "8-7",
        ats_roi_pct: 1.2,
        point_diff: 1.4,
      },
      home_state: {
        state_tag: "SLUMPING",
        streak: "L3",
        l10: "3-7",
        ats_record: "4-11",
        ats_roi_pct: -6.4,
        point_diff: -3.1,
      },
      alerts: [],
    },
  ],
};

describe("RadarScreen", () => {
  it("shows the live card, the alert, and filters the slate", async () => {
    render(<RadarScreen load={() => Promise.resolve(board)} loadSignals={() => Promise.resolve([])} intervalMs={60_000} />);

    expect(await screen.findByText("Q2 5:42")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "All (2)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Live (1)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Alerts (1)" })).toBeInTheDocument();
    expect(screen.getByText("LIVE")).toBeInTheDocument();
    expect(screen.getByText("SCHEDULED")).toBeInTheDocument();
    expect(screen.getByText("BUY-LOW FAV")).toBeInTheDocument();
    expect(screen.getByText("TOR 41¢")).toHaveClass("text-amber-300");
    expect(screen.getByText("BOS 62¢")).toBeInTheDocument();
    expect(screen.getByText("TOR 33¢ · BOS 70¢")).toBeInTheDocument();
    expect(screen.getByText("BOS -7.5 down 12")).toBeInTheDocument();
    expect(screen.getByText("TOR 12-2 run")).toBeInTheDocument();
    expect(screen.getByText(/8\/14 \(57%\)/)).toHaveClass("text-emerald-400");
    expect(screen.getByText(/3\/17 \(18%\)/)).toHaveClass("text-sky-300");
    expect(screen.getByText("6 - 4")).toBeInTheDocument();
    expect(screen.getByText("Pre: BOS -7.5")).toHaveClass("text-amber-300");
    expect(screen.getByText("SURGING")).toHaveClass("text-emerald-400");
    expect(screen.getByText("(+11.2%)")).toHaveClass("text-emerald-400");
    expect(screen.getByText("PAPER TIGER")).toHaveClass("text-amber-300");
    expect(screen.getByText("(-19.8%)")).toHaveClass("text-rose-400");

    const scheduled = screen.getByTestId("radar-card-0022600356");
    expect(scheduled).toHaveTextContent("BKN");
    expect(scheduled).toHaveTextContent("DET");
    expect(scheduled).toHaveTextContent("8-7 ATS");
    expect(scheduled).toHaveTextContent("SLUMPING");
    expect(scheduled).not.toHaveTextContent("STEADY");
    expect(scheduled).not.toHaveTextContent("3PT");
    expect(scheduled).not.toHaveTextContent("0");

    fireEvent.click(screen.getByRole("button", { name: "Alerts (1)" }));
    expect(screen.getByText("Q2 5:42")).toBeInTheDocument();
    expect(screen.queryByText("Scheduled")).not.toBeInTheDocument();
    expect(screen.queryByText("LIVE")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Live (1)" }));
    expect(screen.queryByText("Scheduled")).not.toBeInTheDocument();
    expect(screen.getByText("TOR 12-2 run")).toBeInTheDocument();
  });

  it("keeps a finished signal as a receipt above the live grid", async () => {
    render(
      <RadarScreen
        load={() => Promise.resolve(board)}
        loadSignals={() =>
          Promise.resolve([
            {
              id: 7,
              game_id: "401",
              alert_type: "BUY_LOW_FAV",
              team_abbr: "DAL",
              opponent_abbr: "BOS",
              pregame_spread: -7.5,
              trigger_score: "Down 10",
              trigger_clock: "Q1 4:12",
              current_score: "DAL 118 – 109",
              game_status: 3,
              state_tag: "SURGING",
              ats_roi_pct: 11.4,
              outcome: "COVERED",
              created_at: "2026-12-15T02:18:00+00:00",
            },
          ])
        }
        intervalMs={60_000}
      />,
    );

    const card = await screen.findByTestId("signal-7");
    expect(screen.getByRole("region", { name: "Recent signals" })).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();
    expect(card).toHaveTextContent("BUY-LOW FAV");
    expect(card).toHaveTextContent("DAL -7.5");
    expect(card).toHaveTextContent("SURGING");
    expect(card).toHaveTextContent("+11.4% ROI");
    expect(card).toHaveTextContent("Triggered:");
    expect(card).toHaveTextContent("Down 10 · Q1 4:12");
    expect(card).toHaveTextContent("Now / Final:");
    expect(card).toHaveTextContent("Final: DAL 118 – 109");
    expect(card).toHaveTextContent("COVERED");
    expect(card).toHaveClass("min-w-0");
  });
});
