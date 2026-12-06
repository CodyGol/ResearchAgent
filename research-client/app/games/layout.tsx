import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "NBA games",
  description: "NBA schedule with stored moneylines, pregame form, and a separate model estimate.",
};

export default function GamesLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-stone-100 text-stone-900 [font-family:var(--font-geist-sans),sans-serif]">
      {children}
    </div>
  );
}
