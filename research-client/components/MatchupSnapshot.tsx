import type { ReactNode } from "react";
import {
  formatEdge,
  formatPace,
  formatPoints,
  formatProbability,
  formatRate,
  formatRating,
  restPills,
  stronger,
  type FourFactors,
  type InjuredPlayer,
  type MatchupSnapshot,
  type RestPill,
  type TeamInjuries,
  type Winner,
} from "@/lib/nbaMatchup";

interface TeamLabel {
  tricode: string;
  name: string;
}

interface Row {
  id: string;
  label: string;
  away: number | null | undefined;
  home: number | null | undefined;
  format: (value: number | null | undefined) => string;
  /** `high` or `low` marks the stronger side. `null` shows both values without a highlight. */
  better: "high" | "low" | null;
}

const signed = (value: number | null | undefined) => formatRating(value, true);

function Block({ title, testId, children }: { title: string; testId: string; children: ReactNode }) {
  return (
    <div className="rounded-xl border border-stone-200 bg-white p-4" data-testid={testId}>
      <h3 className="mb-3 text-base font-semibold">{title}</h3>
      {children}
    </div>
  );
}

function CompareTable({ rows, away, home }: { rows: Row[]; away: TeamLabel; home: TeamLabel }) {
  return (
    <div className="text-sm tabular-nums">
      <div className="grid grid-cols-[1fr_1.6fr_1fr] gap-2 border-b border-stone-100 pb-1 text-xs font-medium uppercase tracking-wide text-stone-400">
        <span className="text-right">{away.tricode}</span>
        <span className="text-center">Metric</span>
        <span>{home.tricode}</span>
      </div>
      {rows.map((row) => {
        const winner: Winner = row.better ? stronger(row.away, row.home, row.better === "high") : null;
        const cell = (side: "away" | "home") =>
          winner === side ? "rounded-md bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-800 ring-1 ring-emerald-200" : "px-2 py-0.5";
        return (
          <div
            key={row.id}
            className="grid grid-cols-[1fr_1.6fr_1fr] items-center gap-2 border-b border-stone-50 py-1.5 last:border-0"
            data-testid={`row-${row.id}`}
            data-stronger={winner ?? "none"}
          >
            <span className="text-right">
              <span className={`inline-block ${cell("away")}`} data-testid={`row-${row.id}-away`}>
                {row.format(row.away)}
              </span>
            </span>
            <span className="text-center text-stone-500">{row.label}</span>
            <span>
              <span className={`inline-block ${cell("home")}`} data-testid={`row-${row.id}-home`}>
                {row.format(row.home)}
              </span>
            </span>
          </div>
        );
      })}
    </div>
  );
}

function efficiencyRows(snapshot: MatchupSnapshot): Row[] {
  const away = snapshot.efficiency?.away;
  const home = snapshot.efficiency?.home;
  return [
    { id: "net-season", label: "Net rating · Season", away: away?.season?.net_rtg, home: home?.season?.net_rtg, format: signed, better: "high" },
    { id: "net-l10", label: "Net rating · Last 10", away: away?.last10?.net_rtg, home: home?.last10?.net_rtg, format: signed, better: "high" },
    { id: "ortg-season", label: "ORtg · Season", away: away?.season?.ortg, home: home?.season?.ortg, format: formatRating, better: "high" },
    { id: "drtg-season", label: "DRtg · Season", away: away?.season?.drtg, home: home?.season?.drtg, format: formatRating, better: "low" },
    { id: "ortg-l10", label: "ORtg · Last 10", away: away?.last10?.ortg, home: home?.last10?.ortg, format: formatRating, better: "high" },
    { id: "drtg-l10", label: "DRtg · Last 10", away: away?.last10?.drtg, home: home?.last10?.drtg, format: formatRating, better: "low" },
    { id: "net-split", label: "Net rating · Road / Home split", away: away?.split?.net_rtg, home: home?.split?.net_rtg, format: signed, better: "high" },
  ];
}

function factorRows(snapshot: MatchupSnapshot): Row[] {
  const away: FourFactors | null | undefined = snapshot.four_factors?.away;
  const home: FourFactors | null | undefined = snapshot.four_factors?.home;
  return [
    { id: "pace", label: "Pace (per 48)", away: away?.pace, home: home?.pace, format: formatPace, better: null },
    { id: "efg", label: "eFG%", away: away?.efg_pct, home: home?.efg_pct, format: formatRate, better: "high" },
    { id: "tov", label: "TOV%", away: away?.tov_pct, home: home?.tov_pct, format: formatRate, better: "low" },
    { id: "oreb", label: "OREB%", away: away?.oreb_pct, home: home?.oreb_pct, format: formatRate, better: "high" },
    { id: "ftr", label: "FTr (FTA/FGA)", away: away?.ftr, home: home?.ftr, format: formatRate, better: "high" },
    { id: "three-par", label: "3PAr (3PA/FGA)", away: away?.three_par, home: home?.three_par, format: formatRate, better: null },
  ];
}

function Pill({ pill }: { pill: RestPill }) {
  const tone =
    pill.kind === "rest"
      ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
      : pill.label === "B2B"
        ? "bg-rose-50 text-rose-700 ring-rose-200"
        : "bg-amber-50 text-amber-700 ring-amber-200";
  return <span className={`rounded-full px-1.5 py-0.5 text-[11px] font-medium ring-1 ${tone}`}>{pill.label}</span>;
}

function restText(days: number | null | undefined): string {
  return days == null ? "—" : `${days}d rest`;
}

function HeaderStrip({ snapshot, away, home }: { snapshot: MatchupSnapshot; away: TeamLabel; home: TeamLabel }) {
  const schedule = snapshot.schedule;
  const movement = snapshot.line_movement;
  const hasMovement = movement != null && movement.observation_count >= 1;
  return (
    <div className="mb-4 grid gap-3 rounded-lg bg-stone-50 p-3 text-sm tabular-nums md:grid-cols-2" data-testid="header-strip">
      <div data-testid="strip-rest">
        <p className="text-xs font-medium uppercase tracking-wide text-stone-400">Rest / fatigue</p>
        {schedule ? (
          <div className="mt-1 space-y-1">
            {(["away", "home"] as const).map((side) => {
              const label = side === "away" ? away : home;
              return (
                <p key={side} className="flex flex-wrap items-center gap-1.5" data-testid={`strip-rest-${side}`}>
                  <span className="font-medium">{label.tricode}</span>
                  <span className="text-stone-600">{restText(schedule[side].rest_days)}</span>
                  {restPills(schedule[side], null).map((pill) => (
                    <Pill key={pill.label} pill={pill} />
                  ))}
                </p>
              );
            })}
            <p className="text-stone-600" data-testid="strip-rest-edge">
              Rest edge <span className="font-medium text-stone-900">{formatEdge(schedule.rest_edge, away.tricode, home.tricode)}</span>
            </p>
          </div>
        ) : (
          <p className="mt-1 text-stone-500">—</p>
        )}
      </div>
      <div data-testid="strip-movement">
        <p className="text-xs font-medium uppercase tracking-wide text-stone-400">Market movement · {home.tricode} consensus</p>
        {hasMovement ? (
          <p className="mt-1">
            <span className="font-medium">
              Open {formatProbability(movement.open_home_prob)} → {formatProbability(movement.current_home_prob)}
            </span>
            {movement.observation_count >= 2 ? <span className="text-stone-600"> ({formatPoints(movement.home_prob_delta)})</span> : null}
            <span className="text-stone-500">
              {" "}
              · {movement.observation_count} snapshot{movement.observation_count === 1 ? "" : "s"}
            </span>
          </p>
        ) : (
          <p className="mt-1 text-stone-500">—</p>
        )}
        <p className="mt-1 text-xs text-stone-400">Open is the first stored observation, not the market opening.</p>
      </div>
    </div>
  );
}

const STATUS_TONE: Record<InjuredPlayer["status"], string> = {
  OUT: "bg-rose-600 text-white",
  Doubtful: "bg-orange-100 text-orange-800",
  Questionable: "bg-amber-100 text-amber-800",
};

function playerMetrics(player: InjuredPlayer): string {
  const parts: string[] = [];
  if (player.mpg != null) parts.push(`${player.mpg.toFixed(1)} MPG`);
  if (player.usg_pct != null) parts.push(`${(player.usg_pct * 100).toFixed(1)}% USG`);
  if (player.on_off_net_rtg != null) parts.push(`On/Off ${formatRating(player.on_off_net_rtg, true)}`);
  return parts.join(" · ");
}

function InjuryColumn({ side, label, report }: { side: "away" | "home"; label: TeamLabel; report: TeamInjuries | null | undefined }) {
  const counts = report
    ? [
        report.out_count > 0 ? `${report.out_count} OUT` : null,
        report.doubtful_count > 0 ? `${report.doubtful_count} D` : null,
        report.questionable_count > 0 ? `${report.questionable_count} Q` : null,
      ].filter(Boolean)
    : [];
  return (
    <div data-testid={`injuries-${side}`}>
      <p className="mb-2 flex flex-wrap items-baseline gap-2 text-sm font-semibold">
        {label.name}
        {counts.length ? <span className="text-xs font-medium tabular-nums text-stone-500">{counts.join(" · ")}</span> : null}
      </p>
      {!report ? (
        <p className="text-sm text-stone-500" data-testid={`injuries-${side}-missing`}>
          — Injury report not available for this game.
        </p>
      ) : report.players.length === 0 ? (
        <p className="text-sm text-stone-500">No players listed on the report.</p>
      ) : (
        <ul className="space-y-2">
          {report.players.map((player) => (
            <li key={player.player_name} className="text-sm" data-testid="injury-player" data-status={player.status}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{player.player_name}</span>
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_TONE[player.status]}`}>{player.status}</span>
                {playerMetrics(player) ? <span className="text-xs tabular-nums text-stone-500">{playerMetrics(player)}</span> : null}
              </div>
              {player.reason ? <p className="text-xs text-stone-400">{player.reason}</p> : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Tier 2 on the game detail. Every metric falls back to a dash when the backend sends null. */
export function MatchupSnapshotSection({
  snapshot,
  away,
  home,
}: {
  snapshot: MatchupSnapshot | null | undefined;
  away: TeamLabel;
  home: TeamLabel;
}) {
  if (!snapshot) {
    return (
      <section data-testid="matchup-snapshot">
        <h2 className="text-xl font-semibold">Matchup Snapshot</h2>
        <p className="mt-2 text-sm text-stone-500" data-testid="matchup-missing">
          — The matchup snapshot is not available for this game.
        </p>
      </section>
    );
  }
  return (
    <section data-testid="matchup-snapshot">
      <h2 className="text-xl font-semibold">Matchup Snapshot</h2>
      <p className="mt-1 text-sm text-stone-600">
        {away.name} at {home.name}. A side-by-side comparison, not a recommendation. The stronger value in each row is highlighted.
      </p>
      <div className="mt-4 space-y-4">
        <Block title="Efficiency & Form" testId="block-efficiency">
          {snapshot.efficiency ? null : (
            <p className="mb-2 text-sm text-stone-500" data-testid="efficiency-missing">
              Team ratings are not stored yet.
            </p>
          )}
          <CompareTable rows={efficiencyRows(snapshot)} away={away} home={home} />
          <p className="mt-2 text-xs text-stone-400">
            Points per 100 possessions. The split compares {away.tricode} on the road with {home.tricode} at home.
          </p>
        </Block>
        <Block title="The Four Factors + Pace" testId="block-factors">
          {snapshot.four_factors ? null : (
            <p className="mb-2 text-sm text-stone-500" data-testid="factors-missing">
              Four Factors are not stored yet.
            </p>
          )}
          <CompareTable rows={factorRows(snapshot)} away={away} home={home} />
          <p className="mt-2 text-xs text-stone-400">Lower turnover rate is stronger. Pace and 3PAr describe style and are not highlighted.</p>
        </Block>
        <Block title="Availability & Lineup Context" testId="block-availability">
          <HeaderStrip snapshot={snapshot} away={away} home={home} />
          <div className="grid gap-4 md:grid-cols-2">
            <InjuryColumn side="away" label={away} report={snapshot.injuries?.away} />
            <InjuryColumn side="home" label={home} report={snapshot.injuries?.home} />
          </div>
          <p className="mt-3 text-xs text-stone-400">
            Official NBA injury report{snapshot.injuries?.report_at ? ` as of ${snapshot.injuries.report_at}` : ""}. A team that has not
            submitted is unknown, not healthy.
          </p>
        </Block>
      </div>
      {snapshot.team_stats_captured_at ? (
        <p className="mt-3 text-xs text-stone-400" data-testid="stats-captured">
          Team stats captured {snapshot.team_stats_captured_at}.
        </p>
      ) : null}
    </section>
  );
}
