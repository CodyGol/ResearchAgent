import Link from "next/link";
import type { ReactNode } from "react";
import { describeFailure, type ApiFailure } from "@/lib/apiFailure";

/** Page frame shared by the slate and the game detail: brand link home and the active slate date. */
export function MarketShell({ dateLabel, children }: { dateLabel?: string | null; children: ReactNode }) {
  return (
    <div className="min-h-screen text-ink">
      <header className="sticky top-0 z-20 border-b border-line/70 bg-canvas/80 backdrop-blur-md">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3.5">
          <Link href="/" className="flex items-center gap-2 text-base font-semibold tracking-tight text-ink hover:text-ink-2">
            <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-accent shadow-[0_0_12px_2px_rgb(143_160_255/0.6)]" />
            NBA Market Edge
          </Link>
          {dateLabel ? (
            <p className="rounded-full border border-line bg-surface px-3 py-1 text-xs tabular-nums text-ink-2" data-testid="header-date">
              {dateLabel}
            </p>
          ) : null}
        </div>
      </header>
      <main>{children}</main>
    </div>
  );
}

export function ApiErrorPanel({
  title,
  failure,
  testId,
  onRetry,
}: {
  title: string;
  failure: ApiFailure;
  testId: string;
  onRetry?: () => void;
}) {
  return (
    <div className="mx-auto max-w-5xl px-4 py-8">
      <div role="alert" className="rounded-xl border border-rose-400/30 bg-rose-400/10 p-4 text-sm text-rose-100" data-testid={testId}>
        <p className="font-medium">{title}</p>
        <p className="mt-1 tabular-nums">{describeFailure(failure)}</p>
        {onRetry ? (
          <button
            type="button"
            className="mt-3 rounded-full border border-rose-400/40 px-3 py-1 text-sm text-rose-100 hover:bg-rose-400/15"
            onClick={onRetry}
          >
            Retry
          </button>
        ) : null}
      </div>
    </div>
  );
}
