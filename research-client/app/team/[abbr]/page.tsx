import type { Metadata } from "next";
import { TeamTicker } from "@/components/TeamTicker";

export const metadata: Metadata = {
  title: "NBA ATS Ticker",
  description: "Season ATS units, splits, and the recent game log.",
};

export default async function TeamPage({ params }: { params: Promise<{ abbr: string }> }) {
  const { abbr } = await params;
  return <TeamTicker abbr={abbr.toUpperCase()} />;
}
