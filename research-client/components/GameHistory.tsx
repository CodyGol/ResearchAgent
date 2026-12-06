import type { MovementPoint, NbaGameView, RecentGame, TeamSide } from "@/lib/nbaGame";
import { bookmakerName, formatLeagueDay, formatMoment, teamCode } from "@/lib/nbaFormat";

const CARD = "rounded-2xl border border-line bg-surface p-4 sm:p-5";

function movementLabel(point: MovementPoint): string {
  if (point.classification === "in_window") return "In window";
  if (point.classification === "outside_window") return "Outside window";
  if (point.classification === "in_window_invalid") return "In window, invalid";
  return point.classification;
}

/** `W 116-101 vs SAC` for a home game, `@ SAC` for a road game. */
function ResultList({ team, games }: { team: TeamSide; games: RecentGame[] }) {
  return (
    <div data-testid={`results-${team.team_id}`}>
      <h3 className="text-sm font-semibold">
        {team.tricode}
        {games.length > 0 ? <span className="font-normal text-ink-3"> · last {games.length}</span> : null}
      </h3>
      <p className="text-xs text-ink-4">
        {team.games_counted == null
          ? "Season form was not calculated"
          : `Season ${team.season_start_year} · ${team.games_counted} games before tipoff`}
      </p>
      {games.length === 0 ? (
        <p className="mt-2 text-sm text-ink-3">No completed games before tipoff.</p>
      ) : (
        <ul className="mt-2 divide-y divide-line/40 text-sm tabular-nums">
          {games.map((game) => (
            <li
              key={`${game.league_date}-${game.opponent_name}-${game.location}`}
              className="flex flex-wrap items-baseline justify-between gap-x-2 py-1.5"
              data-result={game.result}
            >
              <span>
                <span className={`font-semibold ${game.result === "W" ? "text-emerald-300" : "text-rose-300"}`}>{game.result}</span>{" "}
                {game.points_scored}-{game.points_allowed} {game.location === "away" ? "@" : "vs"} {teamCode(game.opponent_name)}
              </span>
              <span className="text-xs text-ink-4">{formatLeagueDay(game.league_date)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Tab 3: recent results for both teams, and the raw observation log, collapsed. */
export function GameHistory({ view, timeZone }: { view: NbaGameView; timeZone: string }) {
  const rows = view.movement.length;
  return (
    <div className="space-y-3 sm:space-y-4">
      <section className={CARD} data-testid="recent-results">
        <h2 className="text-lg font-semibold">Recent results</h2>
        <div className="mt-3 grid grid-cols-1 gap-x-6 gap-y-5 sm:grid-cols-2">
          <ResultList team={view.teams.away} games={view.history.away_recent} />
          <ResultList team={view.teams.home} games={view.history.home_recent} />
        </div>
      </section>

      <details className={CARD} data-testid="movement">
        <summary className="cursor-pointer text-sm font-medium text-ink-2">Raw observation log ({rows} rows)</summary>
        <p className="mt-2 text-xs text-ink-4">Stored observations in collection order. Each row is marked in window or outside window.</p>
        {rows === 0 ? (
          <p className="mt-2 text-sm text-ink-3">No market observations are stored.</p>
        ) : (
          <ol className="mt-3 space-y-2 text-sm text-ink-2">
            {view.movement.map((point) => (
              <li key={`${point.kind}-${point.label}-${point.observed_at}`} data-classification={point.classification}>
                <span className="font-medium text-ink">{movementLabel(point)}</span>
                {" · "}
                {point.kind === "sportsbook" ? bookmakerName(point.label) : point.label} · {point.kind} · collected {formatMoment(point.observed_at, timeZone)}
                {point.source_at ? ` · source ${formatMoment(point.source_at, timeZone)}` : ""}
              </li>
            ))}
          </ol>
        )}
      </details>
    </div>
  );
}
