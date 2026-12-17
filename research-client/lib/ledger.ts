/** Read model for the settled TIER_1 ledger. The tick owns the numbers. */

export type LedgerReceipt = {
  timestamp: string | null;
  game_id: string;
  team: string;
  entry_ask: number | null;
  close_ask: number | null;
  max_bid_after: number | null;
  outcome: string;
  net_pnl: number | null;
};

export type LedgerSummary = {
  settled_count: number;
  fee_adjusted_roi: number | null;
  avg_entry_vs_close: number | null;
  max_drawdown: number;
};

export type LedgerPayload = {
  summary: LedgerSummary;
  receipts: LedgerReceipt[];
};

export type HealthReport = {
  status: "ok" | "idle" | "stale";
  last_tick_at: string | null;
  age_seconds: number | null;
};

export function isLedgerPayload(value: unknown): value is LedgerPayload {
  if (!value || typeof value !== "object") return false;
  const summary = (value as { summary?: unknown }).summary;
  const receipts = (value as { receipts?: unknown }).receipts;
  if (!summary || typeof summary !== "object" || !Array.isArray(receipts)) return false;
  const count = (summary as { settled_count?: unknown }).settled_count;
  const drawdown = (summary as { max_drawdown?: unknown }).max_drawdown;
  return typeof count === "number" && Number.isFinite(count) && typeof drawdown === "number" && Number.isFinite(drawdown);
}

export function parseHealth(value: unknown): HealthReport | null {
  if (!value || typeof value !== "object") return null;
  const status = (value as { status?: unknown }).status;
  if (status !== "ok" && status !== "idle" && status !== "stale") return null;
  const tick = (value as { last_tick_at?: unknown }).last_tick_at;
  const age = (value as { age_seconds?: unknown }).age_seconds;
  return {
    status,
    last_tick_at: typeof tick === "string" ? tick : null,
    age_seconds: typeof age === "number" && Number.isFinite(age) ? age : null,
  };
}

export function formatCents(value: number | null | undefined, signed = true): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const rounded = Math.round(value * 100) / 100;
  if (rounded === 0) return "0¢";
  const body = Number.isInteger(rounded) ? String(Math.abs(rounded)) : Math.abs(rounded).toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
  if (!signed) return `${body}¢`;
  return `${rounded > 0 ? "+" : "-"}${body}¢`;
}

/** `net_pnl` is cents per contract. One hundred contracts is that same number in dollars. */
export function formatPnlDollars(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const rounded = Math.round(value * 100) / 100;
  if (rounded === 0) return "$0.00";
  return `${rounded > 0 ? "+" : "-"}$${Math.abs(rounded).toFixed(2)}`;
}

export function sumNetPnl(receipts: LedgerReceipt[]): number {
  return receipts.reduce((total, receipt) => {
    if (typeof receipt.net_pnl !== "number" || !Number.isFinite(receipt.net_pnl)) return total;
    return total + receipt.net_pnl;
  }, 0);
}

export function formatRecord(receipts: LedgerReceipt[]): string {
  if (receipts.length === 0) return "0";
  let wins = 0;
  let losses = 0;
  for (const receipt of receipts) {
    const label = outcomeLabel(receipt.outcome);
    if (label === "WIN") wins += 1;
    else if (label === "LOSS") losses += 1;
  }
  return `${wins}–${losses}`;
}

export function formatRoi(fraction: number | null | undefined): string {
  if (typeof fraction !== "number" || !Number.isFinite(fraction)) return "—";
  const percent = Math.round(fraction * 1000) / 10;
  if (percent === 0) return "0%";
  return `${percent > 0 ? "+" : ""}${percent.toFixed(1)}%`;
}

export function formatAge(ageSeconds: number | null, lastTickAt: string | null): string {
  if (typeof ageSeconds === "number" && Number.isFinite(ageSeconds) && ageSeconds >= 0) {
    const age = Math.floor(ageSeconds);
    if (age < 60) return `${age}s ago`;
    if (age < 3600) return `${Math.floor(age / 60)}m ago`;
    return `${Math.floor(age / 3600)}h ago`;
  }
  return formatLedgerDate(lastTickAt);
}

export function formatLedgerDate(iso: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/Los_Angeles",
    timeZoneName: "short",
  }).format(date);
}

export function outcomeLabel(outcome: string): "WIN" | "LOSS" | null {
  const normalized = outcome.trim().toUpperCase();
  if (normalized === "WON" || normalized === "WIN") return "WIN";
  if (normalized === "LOST" || normalized === "LOSS") return "LOSS";
  return null;
}
