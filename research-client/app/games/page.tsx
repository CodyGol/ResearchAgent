"use client";

import { GameSlateScreen } from "@/components/GameSlateScreen";

export default function GamesPage() {
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  return <GameSlateScreen timeZone={timeZone} />;
}
