import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RadarScreen } from "@/components/RadarScreen";
import type { HealthReport, LedgerPayload } from "@/lib/ledger";

const health: HealthReport = {
  status: "ok",
  last_tick_at: "2026-12-17T02:00:00+00:00",
  age_seconds: 12,
};

const ledger: LedgerPayload = {
  summary: {
    settled_count: 2,
    fee_adjusted_roi: 0.429,
    avg_entry_vs_close: 30,
    max_drawdown: 42,
  },
  receipts: [
    {
      timestamp: "2026-12-17T03:07:00+00:00",
      game_id: "g1",
      team: "BOS",
      entry_ask: 40,
      close_ask: 70,
      max_bid_after: 61,
      outcome: "WON",
      net_pnl: 64.6,
    },
    {
      timestamp: "2026-12-17T01:00:00+00:00",
      game_id: "g2",
      team: "NYK",
      entry_ask: 45,
      close_ask: 62,
      max_bid_after: null,
      outcome: "LOSS",
      net_pnl: -33.39,
    },
  ],
};

const emptyLedger: LedgerPayload = {
  summary: {
    settled_count: 0,
    fee_adjusted_roi: null,
    avg_entry_vs_close: null,
    max_drawdown: 0,
  },
  receipts: [],
};

describe("RadarScreen", () => {
  it("shows the live heartbeat, settled metrics, and one receipt", async () => {
    render(
      <RadarScreen
        loadHealthReport={() => Promise.resolve(health)}
        loadSettled={() => Promise.resolve(ledger)}
        intervalMs={60_000}
      />,
    );

    expect(await screen.findByText("LIVE")).toBeInTheDocument();
    expect(screen.getByText("12s ago")).toBeInTheDocument();
    expect(screen.getByText("NBA Dead-Ball TIER_1")).toBeInTheDocument();
    expect(screen.getByText("1–1")).toBeInTheDocument();
    expect(screen.getByText("2 settled")).toBeInTheDocument();
    expect(screen.getByText("+42.9%")).toBeInTheDocument();
    expect(screen.getByText("+30¢")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Unit Net P&L" })).toBeInTheDocument();
    expect(screen.getByText("1 maker contract at maker bid")).toBeInTheDocument();
    expect(screen.getByText("+31.21¢")).toBeInTheDocument();
    expect(screen.queryByText("100 contracts / signal")).not.toBeInTheDocument();
    expect(screen.getByText("Dec 16, 7:07 PM PST")).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "WIN" })).toHaveClass("text-emerald-400/80");
    expect(screen.getByRole("cell", { name: "LOSS" })).toHaveClass("text-rose-400/80");
    expect(screen.getByRole("cell", { name: "+64.60¢" })).toHaveClass("text-emerald-400/80");
    expect(screen.getByRole("cell", { name: "-33.39¢" })).toHaveClass("text-rose-400/80");
    expect(screen.getByText("40¢")).toBeInTheDocument();
    expect(screen.getByText("70¢")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Max Bid After" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Historical Backtest" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "ATS ROI" })).not.toBeInTheDocument();
  });

  it("renders an em dash for null live metrics and an empty tape", async () => {
    render(
      <RadarScreen
        loadHealthReport={() => Promise.resolve({ ...health, status: "idle", age_seconds: 4000 })}
        loadSettled={() => Promise.resolve(emptyLedger)}
        intervalMs={60_000}
      />,
    );

    expect(await screen.findByText("IDLE")).toBeInTheDocument();
    expect(screen.getByText("1h ago")).toBeInTheDocument();
    expect(screen.getByText("0")).toBeInTheDocument();
    expect(screen.getByText("0 settled")).toBeInTheDocument();
    expect(screen.getByText("0.00¢")).toBeInTheDocument();
    expect(screen.getByText("Awaiting first settled TIER_1 receipt")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
    expect(screen.queryByText("NaN")).not.toBeInTheDocument();
  });

  it("marks the heartbeat ERROR when health cannot be read", async () => {
    render(
      <RadarScreen
        loadHealthReport={() => Promise.reject(new Error("down"))}
        loadSettled={() => Promise.resolve(emptyLedger)}
        intervalMs={60_000}
      />,
    );

    expect(await screen.findByText("ERROR")).toBeInTheDocument();
  });
});
