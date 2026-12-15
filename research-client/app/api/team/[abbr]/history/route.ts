export const dynamic = "force-dynamic";

import { NextResponse } from "next/server";
import { nbaBackendUrl } from "@/lib/nbaGameProxy";

const NO_STORE = { "Cache-Control": "no-store" };

export async function GET(request: Request, context: { params: Promise<{ abbr: string }> }) {
  const backend = nbaBackendUrl();
  const { abbr } = await context.params;
  const league = new URL(request.url).searchParams.get("league") === "nfl" ? "nfl" : "nba";
  if (!backend) {
    console.error("team history proxy: API_URL is missing");
    return NextResponse.json({ error: "Server configuration error: API_URL is missing." }, { status: 500, headers: NO_STORE });
  }
  try {
    const response = await fetch(`${backend}/${league}/team/${encodeURIComponent(abbr)}/history`, { cache: "no-store" });
    const text = await response.text();
    if (!response.ok) {
      console.error(`team history proxy: ${response.status} ${text.slice(0, 500)}`);
      return NextResponse.json({ error: `Team history upstream failed (${response.status})` }, { status: response.status, headers: NO_STORE });
    }
    return NextResponse.json(JSON.parse(text), { headers: NO_STORE });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Team history proxy failed";
    console.error("team history proxy failed", message);
    return NextResponse.json({ error: message }, { status: 502, headers: NO_STORE });
  }
}
