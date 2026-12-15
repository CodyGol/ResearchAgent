export const dynamic = "force-dynamic";

import { NextResponse } from "next/server";
import { nbaBackendUrl } from "@/lib/nbaGameProxy";

const NO_STORE = { "Cache-Control": "no-store" };

export async function GET() {
  const backend = nbaBackendUrl();
  if (!backend) {
    console.error("radar alerts proxy: API_URL is missing");
    return NextResponse.json({ error: "Server configuration error: API_URL is missing." }, { status: 500, headers: NO_STORE });
  }
  const url = `${backend}/nba/radar/alerts`;
  try {
    const response = await fetch(url, { cache: "no-store" });
    const text = await response.text();
    if (!response.ok) {
      console.error(`radar alerts proxy: ${response.status} from ${url}: ${text.slice(0, 500)}`);
      return NextResponse.json({ error: `Radar alerts upstream failed (${response.status})` }, { status: response.status, headers: NO_STORE });
    }
    try {
      return NextResponse.json(JSON.parse(text), { headers: NO_STORE });
    } catch (error: unknown) {
      console.error("radar alerts proxy: non-JSON response", error);
      return NextResponse.json({ error: "Backend returned a non-JSON signal response." }, { status: 502, headers: NO_STORE });
    }
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Signal proxy failed";
    console.error("radar alerts proxy failed", message);
    return NextResponse.json({ error: message }, { status: 502, headers: NO_STORE });
  }
}
