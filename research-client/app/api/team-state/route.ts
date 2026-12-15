import { NextResponse } from "next/server";
import { nbaBackendUrl } from "@/lib/nbaGameProxy";

export async function GET() {
  const backend = nbaBackendUrl();
  if (!backend) {
    return NextResponse.json({ error: "Server configuration error: API_URL is missing." }, { status: 500 });
  }
  try {
    const response = await fetch(`${backend}/nba/team-state`, { cache: "no-store" });
    const text = await response.text();
    try {
      return NextResponse.json(JSON.parse(text), { status: response.status });
    } catch {
      return NextResponse.json({ error: "Backend returned a non-JSON team-state response." }, { status: 502 });
    }
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Team state proxy failed";
    return NextResponse.json({ error: message }, { status: 502 });
  }
}
