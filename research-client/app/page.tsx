import type { Metadata } from "next";
import { Screener } from "@/components/Screener";

export async function generateMetadata({ searchParams }: { searchParams: Promise<{ league?: string }> }): Promise<Metadata> {
  const { league } = await searchParams;
  if (league === "nfl") {
    return { title: "NFL ATS Screener · 2026", description: "Finviz-style ATS screener for the 2026 NFL season." };
  }
  return { title: "NBA ATS Screener · 2026–27", description: "Finviz-style ATS screener for the 2026–27 NBA season." };
}

export default async function Home({ searchParams }: { searchParams: Promise<{ league?: string }> }) {
  const { league } = await searchParams;
  return <Screener initialLeague={league === "nfl" ? "nfl" : "nba"} />;
}
