import type { Metadata } from "next";
import { TeamTicker } from "@/components/TeamTicker";

export async function generateMetadata({ searchParams }: { searchParams: Promise<{ league?: string }> }): Promise<Metadata> {
  const { league } = await searchParams;
  const name = league === "nfl" ? "NFL" : "NBA";
  return { title: `${name} ATS Ticker`, description: "Season ATS units, home and away splits, and the full game log." };
}

export default async function TeamPage({
  params,
  searchParams,
}: {
  params: Promise<{ abbr: string }>;
  searchParams: Promise<{ league?: string }>;
}) {
  const { abbr } = await params;
  const { league } = await searchParams;
  return <TeamTicker abbr={abbr.toUpperCase()} league={league === "nfl" ? "nfl" : "nba"} />;
}
