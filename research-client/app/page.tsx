import type { Metadata } from "next";
import { AtsBoard } from "@/components/AtsBoard";

export const metadata: Metadata = {
  title: "NBA ATS Profitability · 2026–27",
  description: "Flat -110 unit ROI for the 2026–27 NBA regular season.",
};

export default function Home() {
  return <AtsBoard />;
}
