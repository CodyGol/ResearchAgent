"use client";

import { useParams } from "next/navigation";
import { GameScreen } from "@/components/GameScreen";

export default function GamePage() {
  const params = useParams<{ id: string }>();
  const gameId = typeof params.id === "string" ? params.id : "";
  return <GameScreen gameId={gameId} />;
}
