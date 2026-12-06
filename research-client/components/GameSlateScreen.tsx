"use client";

import { useEffect, useState } from "react";
import { GameSlate } from "@/components/GameSlate";
import { ApiErrorPanel, MarketShell } from "@/components/MarketShell";
import type { RefreshSummary } from "@/components/RefreshPanel";
import { failureFromError, failureFromResponse, readBody, type ApiFailure } from "@/lib/apiFailure";
import { DEFAULT_SLATE_DATE, formatSlateDate, isDateKey } from "@/lib/nbaMarket";
import { isNbaSlate, type NbaSlate } from "@/lib/nbaSlate";

function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

/** Keeps `?date=` in the address bar without a navigation. */
function writeDateToUrl(date: string) {
  const url = new URL(window.location.href);
  url.searchParams.set("date", date);
  window.history.replaceState(window.history.state, "", url);
}

export function GameSlateScreen({
  timeZone,
  initialDate,
  load,
  refresh,
}: {
  /** Display zone for tip-off times. Defaults to the browser zone. */
  timeZone?: string;
  initialDate?: string | null;
  load?: () => Promise<Response>;
  refresh?: () => Promise<RefreshSummary>;
}) {
  const [slate, setSlate] = useState<NbaSlate | null>(null);
  const [failure, setFailure] = useState<ApiFailure | null>(null);
  const [attempt, setAttempt] = useState(0);
  const openDate = isDateKey(initialDate) ? initialDate : DEFAULT_SLATE_DATE;

  useEffect(() => {
    let cancelled = false;
    const request = load ?? (() => fetch("/api/nba/games"));
    request()
      .then(async (response) => {
        const body = await readBody(response);
        if (cancelled) return;
        if (!response.ok) {
          setFailure(failureFromResponse(response, body, "The schedule request failed."));
          return;
        }
        if (!isNbaSlate(body)) {
          setFailure({ status: response.status, message: "The response was not a game slate." });
          return;
        }
        setSlate(body);
      })
      .catch((error: unknown) => {
        if (!cancelled) setFailure(failureFromError(error));
      });
    return () => {
      cancelled = true;
    };
  }, [load, attempt]);

  if (failure) {
    return (
      <MarketShell dateLabel={formatSlateDate(openDate)}>
        <ApiErrorPanel
          title="The schedule could not be loaded."
          failure={failure}
          testId="slate-error"
          onRetry={() => {
            setFailure(null);
            setAttempt((count) => count + 1);
          }}
        />
      </MarketShell>
    );
  }
  if (!slate) {
    return (
      <MarketShell dateLabel={formatSlateDate(openDate)}>
        <p className="mx-auto max-w-5xl animate-pulse px-4 py-10 text-sm text-ink-3" data-testid="slate-loading">
          Loading schedule…
        </p>
      </MarketShell>
    );
  }
  return (
    <GameSlate
      slate={slate}
      timeZone={timeZone ?? browserTimeZone()}
      refresh={refresh}
      initialDate={openDate}
      onDateChange={writeDateToUrl}
    />
  );
}
