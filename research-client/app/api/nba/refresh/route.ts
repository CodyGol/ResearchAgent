import { nbaBackendUrl } from "@/lib/nbaGameProxy";

export const dynamic = "force-dynamic";

export async function POST() {
  const backend = nbaBackendUrl();
  if (!backend) {
    return Response.json({ ok: false, errors: ["API_URL is not configured"] }, { status: 503 });
  }
  const token = process.env.NBA_REFRESH_TOKEN || process.env.SPORTS_INGEST_TOKEN || "";
  const headers: Record<string, string> = {};
  if (token) headers["x-nba-refresh-token"] = token;
  const response = await fetch(`${backend}/nba/refresh`, { method: "POST", headers, cache: "no-store" });
  const text = await response.text();
  return new Response(text, {
    status: response.status,
    headers: { "content-type": "application/json" },
  });
}
