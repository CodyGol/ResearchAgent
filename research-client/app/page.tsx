import type { Metadata } from "next";
import { Screener } from "@/components/Screener";

export const metadata: Metadata = {
  title: "NBA ATS Screener · 2026–27",
  description: "Finviz-style ATS screener for the 2026–27 NBA season.",
};

export default function Home() {
  return <Screener />;
}
