import { useEffect, useState } from "react";

/**
 * The current time in epoch milliseconds, refreshed every minute so observation ages stay current on a page that
 * stays open. `override` pins the clock (tests, previews) and stops the timer.
 */
export function useNow(override?: number): number {
  const [current, setCurrent] = useState(() => Date.now());
  useEffect(() => {
    if (override !== undefined) return undefined;
    const timer = setInterval(() => setCurrent(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, [override]);
  return override ?? current;
}
