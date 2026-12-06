import {
  breakdownText,
  edgeTitle,
  formatCents,
  formatPercent,
  netText,
  preWindowStrip,
  type MarketSummary,
  type SummaryRow,
} from "@/lib/nbaMarket";

const HEAD = "py-1.5 text-left text-[11px] font-medium uppercase tracking-wider text-ink-4";

function badge(summary: MarketSummary, now: number): { text: string; tone: string } {
  switch (summary.kind) {
    case "executable":
      return { text: "Executable", tone: "bg-emerald-400/10 text-emerald-300 ring-emerald-400/30" };
    case "partial":
      return { text: "Incomplete book · not executable", tone: "bg-amber-400/10 text-amber-300 ring-amber-400/30" };
    case "pre_window":
      return { text: preWindowStrip(summary.pre!, now), tone: "bg-surface-2 text-ink-3 ring-line" };
    case "none":
      return { text: "No executable Kalshi book", tone: "bg-surface-2 text-ink-3 ring-line" };
  }
}

function NetCell({ row, summary }: { row: SummaryRow; summary: MarketSummary }) {
  const historical = summary.kind === "pre_window" && row.edge != null;
  const tone = row.highlight ? "font-semibold text-amber-300" : historical ? "text-ink-4" : "text-ink-3";
  const breakdown = breakdownText(row.edge);
  const detail = edgeTitle(row.edge, row.feeMultiplier);
  const title = historical ? `Historical comparison of a pre-window observation. ${detail ?? ""}`.trim() : detail;
  return (
    <td className={`py-2 pr-2 align-top text-sm ${tone}`} title={title}>
      <span
        className="block"
        data-edge-delta={row.delta ?? undefined}
        data-highlight={row.highlight}
        data-historical={historical}
        data-testid={`summary-net-${row.side}`}
      >
        {row.highlight ? (
          <span className="rounded-md bg-amber-400/10 px-2 py-0.5 ring-1 ring-amber-400/30">{netText(row.edge)}</span>
        ) : (
          netText(row.edge)
        )}
      </span>
      {breakdown ? (
        <span className={`mt-0.5 block text-[11px] ${historical ? "text-ink-4" : "text-ink-3"}`} data-testid={`summary-net-breakdown-${row.side}`}>
          {breakdown}
        </span>
      ) : null}
    </td>
  );
}

/**
 * The hero's at-a-glance comparison: sportsbook consensus, Kalshi ask, estimated net edge and the Elo model for each team.
 * Outside the window the ask is muted and labelled with its age; a historical net edge appears only for a comparable pair.
 */
export function MarketSummaryBar({ summary, now }: { summary: MarketSummary; now: number }) {
  const status = badge(summary, now);
  const executable = summary.kind === "executable" || summary.kind === "partial";
  return (
    <div data-basis={summary.pre?.basis} data-kind={summary.kind} data-testid="market-summary">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-ink-3">Market summary</h2>
        <span
          className={`rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ring-1 ${status.tone}`}
          data-testid="summary-badge"
          title={summary.kind === "pre_window" ? "Stored before the window opened. Not a live or closing price." : undefined}
        >
          {status.text}
        </span>
      </div>
      <table className="w-full table-fixed border-collapse tabular-nums">
        <thead>
          <tr className="border-b border-line/60">
            <th className={`${HEAD} w-[20%]`} scope="col">
              Team
            </th>
            <th className={HEAD} scope="col">
              Consensus
            </th>
            <th className={HEAD} scope="col">
              Kalshi ask
            </th>
            <th className={HEAD} scope="col">
              <span title="Consensus minus (Kalshi ask + estimated fee), in percentage points">Est. net edge</span>
            </th>
            <th className={HEAD} scope="col" title="nba-elo-v1 model estimate, separate from the sportsbook consensus">
              Elo model
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line/40">
          {summary.rows.map((row) => (
            <tr key={row.side}>
              <th className="py-2 pr-2 text-left text-base font-semibold" scope="row">
                {row.tricode}
              </th>
              <td className="py-2 pr-2 text-base font-semibold" data-testid={`summary-consensus-${row.side}`}>
                {formatPercent(row.consensus)}
              </td>
              <td className="py-2 pr-2" data-testid={`summary-ask-${row.side}`}>
                <span
                  className={`inline-block rounded-md px-1.5 py-0.5 text-base ${
                    executable && row.ask
                      ? "bg-emerald-400/10 font-medium text-emerald-300 ring-1 ring-emerald-400/30"
                      : "text-ink-4"
                  }`}
                >
                  {formatCents(row.ask)}
                </span>
              </td>
              <NetCell row={row} summary={summary} />
              <td className="py-2 text-base text-ink-2" data-testid={`summary-elo-${row.side}`}>
                {row.elo ?? "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
