import Link from "next/link";
import type { ReactNode } from "react";
import { describeFailure, type ApiFailure } from "@/lib/apiFailure";

/** Page frame shared by the slate and the game detail: brand link home and the active slate date. */
export function MarketShell({ dateLabel, children }: { dateLabel?: string | null; children: ReactNode }) {
  return (
    <div className="min-h-screen bg-stone-50 text-stone-900 [font-family:var(--font-geist-sans),sans-serif]">
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3">
          <Link href="/" className="text-base font-semibold tracking-tight text-stone-900 hover:text-stone-600">
            NBA Market Edge
          </Link>
          {dateLabel ? (
            <p className="text-sm tabular-nums text-stone-500" data-testid="header-date">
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
      <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900" data-testid={testId}>
        <p className="font-medium">{title}</p>
        <p className="mt-1 tabular-nums">{describeFailure(failure)}</p>
        {onRetry ? (
          <button
            type="button"
            className="mt-3 rounded-full border border-red-300 bg-white px-3 py-1 text-sm text-red-900 hover:bg-red-100"
            onClick={onRetry}
          >
            Retry
          </button>
        ) : null}
      </div>
    </div>
  );
}
