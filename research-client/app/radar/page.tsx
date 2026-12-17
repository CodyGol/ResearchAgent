import type { Metadata } from "next";
import { RadarScreen } from "@/components/RadarScreen";

export const metadata: Metadata = {
  title: "Settled Ledger",
  description: "Settled NBA dead-ball receipts from an unattended pipeline.",
};

export default function RadarPage() {
  return <RadarScreen />;
}
