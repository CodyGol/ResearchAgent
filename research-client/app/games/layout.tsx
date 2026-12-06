import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Game · NBA Market Edge",
  description: "Stored moneylines, Kalshi books, pregame form, and a separate model estimate for one NBA game.",
};

export default function GamesLayout({ children }: { children: React.ReactNode }) {
  return children;
}
