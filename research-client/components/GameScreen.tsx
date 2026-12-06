"use client";

import { useEffect, useState } from "react";
import { GameDetail } from "@/components/GameDetail";
import { isNbaGameView, type NbaGameView } from "@/lib/nbaGame";

interface GameScreenProps {
  gameId: string;
  timeZone: string;
  load?: (gameId: string) => Promise<Response>;
}

export function GameScreen({ gameId, timeZone, load }: GameScreenProps) {
  const [view, setView] = useState<NbaGameView | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const request = load ?? ((id: string) => fetch(`/api/nba/games/${encodeURIComponent(id)}`));
    request(gameId)
      .then(async (response) => {
        const body: unknown = await response.json();
        if (cancelled) return;
        if (!response.ok || !isNbaGameView(body)) {
          const message = body && typeof body === "object" && "detail" in body ? String(body.detail) : "This game is not stored.";
          setError(message);
          setView(null);
          return;
        }
        setView(body);
        setError(null);
      })
      .catch(() => {
        if (!cancelled) setError("The game detail could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [gameId, load]);

  if (error) {
    return <p className="p-8 text-sm" data-testid="game-error">{error}</p>;
  }
  if (!view) {
    return <p className="p-8 text-sm" data-testid="game-loading">Loading game…</p>;
  }
  return <GameDetail view={view} timeZone={timeZone} />;
}
