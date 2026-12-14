import type { Metadata } from "next";
import { RadarScreen } from "@/components/RadarScreen";

export const metadata: Metadata = {
  title: "NBA Live Radar",
  description: "Live NBA slate with first-half favorite and scoring-run alerts.",
};

export default function RadarPage() {
  return <RadarScreen />;
}
