/** Proxy one game-detail read to the backend. No market math. */

export function nbaBackendUrl(env: Record<string, string | undefined> = process.env): string | null {
  const raw = env.API_URL || env.NEXT_PUBLIC_API_URL || env.NEXT_PUBLIC_BACKEND_URL || "";
  const trimmed = raw.replace(/\/$/, "");
  return trimmed || null;
}

export async function fetchNbaGames(
  fetchImpl: typeof fetch,
  backendUrl: string,
  search = "",
): Promise<{ status: number; body: unknown }> {
  const suffix = search ? `?${search}` : "";
  const response = await fetchImpl(`${backendUrl}/nba/games${suffix}`);
  const text = await response.text();
  try {
    return { status: response.status, body: JSON.parse(text) };
  } catch {
    return { status: 502, body: { error: "Backend returned a non-JSON slate response." } };
  }
}

export async function fetchNbaGame(
  fetchImpl: typeof fetch,
  backendUrl: string,
  officialId: string,
): Promise<{ status: number; body: unknown }> {
  const response = await fetchImpl(`${backendUrl}/nba/games/${encodeURIComponent(officialId)}`);
  const text = await response.text();
  try {
    return { status: response.status, body: JSON.parse(text) };
  } catch {
    return { status: 502, body: { error: "Backend returned a non-JSON game response." } };
  }
}
