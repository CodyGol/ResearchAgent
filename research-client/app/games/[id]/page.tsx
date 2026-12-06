"use client";

import { useParams } from "next/navigation";
import { GameScreen } from "@/components/GameScreen";

export default function GamePage() {
  const params = useParams<{ id: string }>();
  const gameId = typeof params.id === "string" ? params.id : "";
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  return <GameScreen gameId={gameId} timeZone={timeZone} />;
}
