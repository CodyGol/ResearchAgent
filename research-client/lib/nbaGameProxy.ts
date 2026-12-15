/** Backend origin for the screener, team page, and radar proxies. */

export function nbaBackendUrl(env: Record<string, string | undefined> = process.env): string | null {
  const raw = env.API_URL || env.NEXT_PUBLIC_API_URL || env.NEXT_PUBLIC_BACKEND_URL || "";
  const trimmed = raw.replace(/\/$/, "");
  return trimmed || null;
}
