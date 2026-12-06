import { NextResponse } from "next/server";
import { fetchNbaGames, nbaBackendUrl } from "@/lib/nbaGameProxy";

export async function GET(request: Request) {
  const backend = nbaBackendUrl();
  if (!backend) {
    return NextResponse.json(
      { error: "Server configuration error: API_URL is missing." },
      { status: 500 },
    );
  }
  const search = new URL(request.url).searchParams.toString();
  try {
    const result = await fetchNbaGames(fetch, backend, search);
    return NextResponse.json(result.body, { status: result.status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Slate proxy failed";
    return NextResponse.json({ error: message }, { status: 502 });
  }
}
