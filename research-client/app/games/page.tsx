import { redirect } from "next/navigation";
import { isDateKey } from "@/lib/nbaMarket";

/** The slate lives at `/`. This route keeps old links working and preserves `?date=`. */
export default async function GamesPage({ searchParams }: { searchParams: Promise<{ date?: string | string[] }> }) {
  const { date } = await searchParams;
  const requested = Array.isArray(date) ? date[0] : date;
  redirect(isDateKey(requested) ? `/?date=${requested}` : "/");
}
