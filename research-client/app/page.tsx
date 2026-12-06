import { GameSlateScreen } from "@/components/GameSlateScreen";

/** NBA Market Edge. `?date=YYYY-MM-DD` selects a slate; the default is Dec 6, 2026. */
export default async function Home({ searchParams }: { searchParams: Promise<{ date?: string | string[] }> }) {
  const { date } = await searchParams;
  return <GameSlateScreen initialDate={Array.isArray(date) ? date[0] : date} />;
}
