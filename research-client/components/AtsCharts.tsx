"use client";

import { Area, AreaChart, Line, LineChart, ReferenceLine, Tooltip } from "recharts";
import { formatSigned, formatTipDate, type AtsGame } from "@/lib/screener";

const UP = "#10B981";
const DOWN = "#EF4444";
const GRID = "#1F2630";

export function Sparkline({ series }: { series: number[] }) {
  if (series.length === 0) return <span className="font-mono text-[11px] text-[#8C96A8]">—</span>;
  const last = series[series.length - 1] ?? 0;
  const color = last >= 0 ? UP : DOWN;
  const data = series.map((cumulative, index) => ({ index, cumulative }));
  return (
    <LineChart width={112} height={32} data={data} margin={{ top: 4, right: 2, bottom: 2, left: 2 }}>
      <ReferenceLine y={0} stroke={GRID} strokeDasharray="3 3" />
      <Line type="monotone" dataKey="cumulative" stroke={color} strokeWidth={1.5} dot={false} isAnimationActive={false} />
    </LineChart>
  );
}

export function SeasonChart({ games }: { games: AtsGame[] }) {
  const last = games[games.length - 1]?.cumulative ?? 0;
  const color = last >= 0 ? UP : DOWN;
  return (
    <AreaChart width={720} height={280} data={games} margin={{ top: 16, right: 12, bottom: 8, left: 8 }}>
      <ReferenceLine y={0} stroke="#8C96A8" strokeDasharray="4 4" label={{ value: "0.0u", fill: "#8C96A8", fontSize: 10, position: "insideTopLeft" }} />
      <Tooltip content={<GameTip />} cursor={{ stroke: GRID }} />
      <Area type="monotone" dataKey="cumulative" stroke={color} fill={color} fillOpacity={0.16} strokeWidth={2} dot={false} isAnimationActive={false} />
    </AreaChart>
  );
}

function GameTip({ active, payload }: { active?: boolean; payload?: Array<{ payload: AtsGame }> }) {
  const game = payload?.[0]?.payload;
  if (!active || !game) return null;
  const score = game.team_score === null || game.opp_score === null ? "—" : `${game.team_score}–${game.opp_score}`;
  return (
    <div className="rounded-md border border-[#1F2630] bg-[#12161C] px-3 py-2 font-mono text-[11px] leading-5 text-[#EEF1F6]">
      <p>{formatTipDate(game.date)}</p>
      <p>{game.location === "AWAY" ? "@" : "vs"} {game.opponent}</p>
      <p>Spread {formatSigned(game.spread, 1)}</p>
      <p>Final {score}</p>
      <p className={game.result === "COVERED" ? "text-[#10B981]" : game.result === "MISSED" ? "text-[#EF4444]" : "text-[#8C96A8]"}>{game.result}</p>
    </div>
  );
}
