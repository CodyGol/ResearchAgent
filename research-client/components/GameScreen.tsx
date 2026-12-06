"use client";

import { useEffect, useState } from "react";
import { GameDetail } from "@/components/GameDetail";
import { ApiErrorPanel, MarketShell } from "@/components/MarketShell";
import { failureFromError, failureFromResponse, readBody, type ApiFailure } from "@/lib/apiFailure";
import { isNbaGameView, type NbaGameView } from "@/lib/nbaGame";
import { formatSlateDate, slateDate } from "@/lib/nbaMarket";

interface GameScreenProps {
  gameId: string;
  /** Display zone for tip-off times. Defaults to the browser zone. */
  timeZone?: string;
  load?: (gameId: string) => Promise<Response>;
}

function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

export function GameScreen({ gameId, timeZone, load }: GameScreenProps) {
  const [view, setView] = useState<NbaGameView | null>(null);
  const [failure, setFailure] = useState<ApiFailure | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    const request = load ?? ((id: string) => fetch(`/api/nba/games/${encodeURIComponent(id)}`));
    request(gameId)
      .then(async (response) => {
        const body = await readBody(response);
        if (cancelled) return;
        if (!response.ok) {
          setFailure(failureFromResponse(response, body, "This game is not stored."));
          setView(null);
          return;
        }
        if (!isNbaGameView(body)) {
          setFailure({ status: response.status, message: "The response was not a game view." });
          setView(null);
          return;
        }
        setView(body);
        setFailure(null);
      })
      .catch((error: unknown) => {
        if (!cancelled) setFailure(failureFromError(error));
      });
    return () => {
      cancelled = true;
    };
  }, [gameId, load, attempt]);

  if (failure) {
    return (
      <MarketShell>
        <ApiErrorPanel
          title={`Game ${gameId} could not be loaded.`}
          failure={failure}
          testId="game-error"
          onRetry={() => {
            setFailure(null);
            setAttempt((count) => count + 1);
          }}
        />
      </MarketShell>
    );
  }
  if (!view) {
    return (
      <MarketShell>
        <p className="mx-auto max-w-5xl animate-pulse px-4 py-10 text-sm text-ink-3" data-testid="game-loading">
          Loading game…
        </p>
      </MarketShell>
    );
  }
  return (
    <MarketShell dateLabel={formatSlateDate(slateDate(view.game))}>
      <GameDetail view={view} timeZone={timeZone ?? browserTimeZone()} />
    </MarketShell>
  );
}
