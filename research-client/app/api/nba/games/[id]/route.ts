import { NextResponse } from "next/server";
import { fetchNbaGame, nbaBackendUrl } from "@/lib/nbaGameProxy";

export async function GET(_request: Request, context: { params: Promise<{ id: string }> }) {
  const backend = nbaBackendUrl();
  if (!backend) {
    return NextResponse.json(
      { error: "Server configuration error: API_URL is missing." },
      { status: 500 },
    );
  }
  const { id } = await context.params;
  try {
    const result = await fetchNbaGame(fetch, backend, id);
    return NextResponse.json(result.body, { status: result.status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Game proxy failed";
    return NextResponse.json({ error: message }, { status: 502 });
  }
}
