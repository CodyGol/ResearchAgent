"use client";

import { useEffect, useState } from "react";
import { GameSlate, type RefreshSummary } from "@/components/GameSlate";
import { isNbaSlate, type NbaSlate } from "@/lib/nbaSlate";

export function GameSlateScreen({
  timeZone,
  load,
  refresh,
}: {
  timeZone: string;
  load?: () => Promise<Response>;
  refresh?: () => Promise<RefreshSummary>;
}) {
  const [slate, setSlate] = useState<NbaSlate | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const request = load ?? (() => fetch("/api/nba/games"));
    request()
      .then(async (response) => {
        const body: unknown = await response.json();
        if (cancelled) return;
        if (!response.ok || !isNbaSlate(body)) {
          setError("The schedule could not be loaded.");
          return;
        }
        setSlate(body);
      })
      .catch(() => {
        if (!cancelled) setError("The schedule could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [load]);

  if (error) return <p className="p-8 text-sm">{error}</p>;
  if (!slate) return <p className="p-8 text-sm">Loading schedule…</p>;
  return <GameSlate slate={slate} timeZone={timeZone} refresh={refresh} />;
}
