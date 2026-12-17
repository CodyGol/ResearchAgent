import type { Metadata } from "next";
import { RadarScreen } from "@/components/RadarScreen";

export const metadata: Metadata = {
  title: "NBA Dead-Ball Ledger",
  description: "Settled NBA dead-ball receipts from an unattended pipeline.",
};

export default function Home() {
  return <RadarScreen />;
}
