"""NBA Live Radar. One tick writes today's slate; the board read never calls a provider."""

from __future__ import annotations

import hmac
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from services.nba.radar_rules import (
    ScoreSnapshot,
    buy_low_favorite,
    cooldown_blocks,
    pick_run_baseline,
    scoring_run,
)

logger = logging.getLogger("radar")

router = APIRouter(tags=["radar"])

SECRET_HEADER = "X-Radar-Secret"
SECRET_ENV = "RADAR_SECRET"
FEED_TIMEOUT_SECONDS = 8
BOX_WORKERS = 6
SNAPSHOT_LOOKBACK = 40
ALERT_TTL = timedelta(minutes=10)


class RadarFeedError(Exception):
    """The NBA live feed did not answer. The tick can be retried."""


class RadarStoreError(Exception):
    """Supabase rejected a read or write. Retrying will not fix a missing table or key."""


class TickResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    live_games: int
    alerts_created: int = 0
    tick_ms: int


class RadarAlertOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_type: str
    headline: str
    context_line: str
    created_at: str
    expires_at: str


class RadarGameOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_id: str
    away_team: str
    home_team: str
    away_score: int
    home_score: int
    period: int
    clock: str
    game_status: int
    pregame_favorite: str | None
    pregame_spread: float | None
    away_3pt: str
    home_3pt: str
    away_to: int
    home_to: int
    current_run_text: str
    updated_at: str | None
    alerts: list[RadarAlertOut]


class RadarBoard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    last_tick_at: str | None
    games: list[RadarGameOut]


def secret_matches(provided: str | None, expected: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())


@router.post("/internal/radar/tick")
def radar_tick(x_radar_secret: str | None = Header(default=None, alias=SECRET_HEADER)) -> TickResult:
    if not secret_matches(x_radar_secret, os.environ.get(SECRET_ENV, "")):
        raise HTTPException(status_code=401, detail="invalid radar secret")
    started = time.perf_counter()
    try:
        summary = run_tick()
    except RadarFeedError as exc:
        logger.warning("radar feed unavailable: %s", exc)
        raise HTTPException(status_code=502, detail="nba live feed unavailable") from exc
    except RadarStoreError as exc:
        logger.error("radar store failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc
    summary["tick_ms"] = int((time.perf_counter() - started) * 1000)
    return TickResult(**summary)


@router.get("/api/radar")
def read_radar() -> RadarBoard:
    try:
        return load_board(datetime.now(timezone.utc))
    except RadarStoreError as exc:
        logger.error("radar read failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc


def run_tick(now: datetime | None = None) -> dict[str, Any]:
    """Pull today's slate, enrich live games, and write games, snapshots, and alerts."""

    moment = now or datetime.now(timezone.utc)
    slate = _scoreboard()
    if not slate:
        # An empty document is not proof the day is empty. Leave the last good slate in place.
        return {"status": "idle", "live_games": 0, "alerts_created": 0}
    saved = _saved_lines()
    lines = _lines_for_missing(slate, saved)
    rows = [_basic_row(game, saved.get(str(game["gameId"])), lines.get(str(game["gameId"])), moment) for game in slate]
    keep_ids = [row["game_id"] for row in rows]
    _write_games(rows, keep_ids)
    live = [game for game in slate if int(game.get("gameStatus") or 0) == 2]
    if not live:
        return {"status": "idle", "live_games": 0, "alerts_created": 0}

    boxes = _box_scores([str(game["gameId"]) for game in live])
    alerts_created = 0
    enriched: list[dict[str, Any]] = []
    for game, row in zip(slate, rows, strict=True):
        if int(game.get("gameStatus") or 0) != 2:
            enriched.append(row)
            continue
        game_id = str(game["gameId"])
        box = boxes.get(game_id)
        if box is None:
            enriched.append(_keep_prior_live_stats(row, saved.get(game_id)))
            continue
        current = _apply_box(row, box)
        if int(current["game_status"]) != 2:
            current["current_run_text"] = ""
            enriched.append(current)
            continue
        _insert_snapshot(current, moment)
        baseline = pick_run_baseline(_recent_snapshots(game_id), moment)
        assessment = (
            scoring_run(
                away_team=current["away_team"],
                home_team=current["home_team"],
                away_score=current["away_score"],
                home_score=current["home_score"],
                then_away=baseline.away_score,
                then_home=baseline.home_score,
            )
            if baseline is not None
            else None
        )
        current["current_run_text"] = assessment.current_run_text if assessment is not None else ""
        pending = [
            buy_low_favorite(
                period=current["period"],
                pregame_spread=current["pregame_spread"],
                pregame_favorite=current["pregame_favorite"],
                away_team=current["away_team"],
                home_team=current["home_team"],
                away_score=current["away_score"],
                home_score=current["home_score"],
            )
        ]
        if assessment is not None and assessment.alert is not None:
            pending.append(assessment.alert)
        for alert in pending:
            if alert is None:
                continue
            if cooldown_blocks(_active_expiry(game_id, alert.rule_type, moment), moment):
                continue
            _insert_alert(game_id, alert.rule_type, alert.headline, alert.context_line, moment)
            alerts_created += 1
        enriched.append(current)

    _write_games(enriched, keep_ids)
    return {"status": "ok", "live_games": len(live), "alerts_created": alerts_created}


def load_board(now: datetime) -> RadarBoard:
    client = _client()
    games = _rows(_execute(client.table("radar_games").select("*")))
    alerts = _rows(
        _execute(
            client.table("radar_alerts")
            .select("game_id,rule_type,headline,context_line,created_at,expires_at")
            .gt("expires_at", now.isoformat())
        )
    )
    by_game: dict[str, list[dict[str, Any]]] = {}
    for alert in alerts:
        by_game.setdefault(str(alert["game_id"]), []).append(alert)
    board: list[RadarGameOut] = []
    for game in games:
        attached = sorted(by_game.get(str(game["game_id"]), []), key=lambda item: str(item.get("created_at") or ""), reverse=True)
        board.append(
            RadarGameOut(
                game_id=str(game["game_id"]),
                away_team=str(game["away_team"]),
                home_team=str(game["home_team"]),
                away_score=int(game["away_score"] or 0),
                home_score=int(game["home_score"] or 0),
                period=int(game["period"] or 0),
                clock=str(game.get("clock") or ""),
                game_status=int(game["game_status"]),
                pregame_favorite=game.get("pregame_favorite"),
                pregame_spread=None if game.get("pregame_spread") is None else float(game["pregame_spread"]),
                away_3pt=str(game.get("away_3pt") or ""),
                home_3pt=str(game.get("home_3pt") or ""),
                away_to=int(game.get("away_to") or 0),
                home_to=int(game.get("home_to") or 0),
                current_run_text=str(game.get("current_run_text") or ""),
                updated_at=None if game.get("updated_at") is None else str(game["updated_at"]),
                alerts=[
                    RadarAlertOut(
                        rule_type=str(alert["rule_type"]),
                        headline=str(alert["headline"]),
                        context_line=str(alert["context_line"]),
                        created_at=str(alert["created_at"]),
                        expires_at=str(alert["expires_at"]),
                    )
                    for alert in attached
                ],
            )
        )
    board.sort(key=_board_sort)
    stamps = [game.updated_at for game in board if game.updated_at]
    return RadarBoard(last_tick_at=max(stamps) if stamps else None, games=board)


def _board_sort(game: RadarGameOut) -> tuple[int, int, str]:
    alert_rank = 0 if game.alerts else 1
    status_rank = {2: 0, 1: 1, 3: 2}.get(game.game_status, 3)
    return (alert_rank, status_rank, game.game_id)


def _scoreboard() -> list[dict[str, Any]]:
    try:
        from nba_api.live.nba.endpoints.scoreboard import ScoreBoard

        board = ScoreBoard(timeout=FEED_TIMEOUT_SECONDS)
        games = board.games.get_dict() if board.games is not None else []
    except ImportError as exc:
        raise RadarStoreError("nba_api is not installed") from exc
    except Exception as exc:
        raise RadarFeedError("scoreboard request failed") from exc
    if not isinstance(games, list):
        raise RadarFeedError("scoreboard payload has no games list")
    slate = []
    for game in games:
        if isinstance(game, dict) and game.get("gameId") and game.get("gameStatus") in (1, 2, 3):
            slate.append(game)
    return slate


def _lines_for_missing(slate: list[dict[str, Any]], saved: dict[str, dict[str, Any]]) -> dict[str, tuple[str, float]]:
    """One odds request, only when a scheduled game has no saved pregame line."""

    needed = []
    for game in slate:
        if int(game.get("gameStatus") or 0) != 1:
            continue
        if _saved_line(saved.get(str(game["gameId"]))) is None:
            needed.append(game)
    if not needed:
        return {}
    try:
        from nba_api.live.nba.endpoints.odds import Odds

        payload = Odds(timeout=FEED_TIMEOUT_SECONDS)
        raw = payload.games.get_dict() if payload.games is not None else []
    except Exception as exc:
        logger.warning("radar odds request failed: %s", exc)
        return {}
    if not isinstance(raw, list):
        return {}
    by_id = {str(game.get("gameId")): game for game in raw if isinstance(game, dict)}
    lines: dict[str, tuple[str, float]] = {}
    for game in needed:
        game_id = str(game["gameId"])
        line = _spread_line(by_id.get(game_id), game)
        if line is not None:
            lines[game_id] = line
    return lines


def _spread_line(odds_game: dict[str, Any] | None, scoreboard_game: dict[str, Any]) -> tuple[str, float] | None:
    if not odds_game:
        return None
    home = scoreboard_game.get("homeTeam") or {}
    away = scoreboard_game.get("awayTeam") or {}
    if str(odds_game.get("homeTeamId")) != str(home.get("teamId")):
        return None
    if str(odds_game.get("awayTeamId")) != str(away.get("teamId")):
        return None
    home_code = str(home.get("teamTricode") or "").upper()
    away_code = str(away.get("teamTricode") or "").upper()
    markets = [
        market
        for market in (odds_game.get("markets") or [])
        if isinstance(market, dict) and str(market.get("name") or "").lower() == "spread"
    ]
    regular = [market for market in markets if str(market.get("group_name") or "").lower() == "regular"]
    chosen = (regular or markets)[:1]
    if not chosen:
        return None
    books = sorted((chosen[0].get("books") or []), key=lambda book: str(book.get("name") or ""))
    for book in books:
        outcomes = book.get("outcomes") or []
        spreads = {}
        for outcome in outcomes:
            if not isinstance(outcome, dict) or outcome.get("spread") in (None, ""):
                continue
            try:
                spreads[str(outcome.get("type"))] = float(outcome["spread"])
            except (TypeError, ValueError):
                continue
        home_spread = spreads.get("home")
        away_spread = spreads.get("away")
        if home_spread is not None and home_spread < 0 and home_code:
            return home_code, home_spread
        if away_spread is not None and away_spread < 0 and away_code:
            return away_code, away_spread
        if home_spread == 0 or away_spread == 0:
            return None
    return None


def _box_scores(game_ids: list[str]) -> dict[str, dict[str, Any] | None]:
    if not game_ids:
        return {}

    def load(game_id: str) -> dict[str, Any] | None:
        try:
            from nba_api.live.nba.endpoints.boxscore import BoxScore

            box = BoxScore(game_id, timeout=FEED_TIMEOUT_SECONDS)
            data = box.nba_response.get_dict()
        except Exception as exc:
            logger.warning("radar box score failed game_id=%s: %s", game_id, exc)
            return None
        game = data.get("game") if isinstance(data, dict) else None
        return game if isinstance(game, dict) else None

    found: dict[str, dict[str, Any] | None] = {}
    with ThreadPoolExecutor(max_workers=BOX_WORKERS) as pool:
        futures = {pool.submit(load, game_id): game_id for game_id in game_ids}
        for future, game_id in futures.items():
            try:
                found[game_id] = future.result()
            except Exception as exc:
                logger.warning("radar box score worker failed game_id=%s: %s", game_id, exc)
                found[game_id] = None
    return found


def _basic_row(
    game: dict[str, Any],
    previous: dict[str, Any] | None,
    fresh_line: tuple[str, float] | None,
    moment: datetime,
) -> dict[str, Any]:
    away = game.get("awayTeam") or {}
    home = game.get("homeTeam") or {}
    status = int(game.get("gameStatus") or 0)
    favorite, spread = _frozen_line(previous, fresh_line, status)
    prior_3 = previous or {}
    return {
        "game_id": str(game["gameId"]),
        "away_team": str(away.get("teamTricode") or ""),
        "home_team": str(home.get("teamTricode") or ""),
        "away_score": int(away.get("score") or 0),
        "home_score": int(home.get("score") or 0),
        "period": int(game.get("period") or 0),
        "clock": str(game.get("gameClock") or ""),
        "game_status": status,
        "pregame_favorite": favorite,
        "pregame_spread": spread,
        "away_3pt": str(prior_3.get("away_3pt") or ""),
        "home_3pt": str(prior_3.get("home_3pt") or ""),
        "away_to": int(prior_3.get("away_to") or 0),
        "home_to": int(prior_3.get("home_to") or 0),
        "current_run_text": "" if status != 2 else str(prior_3.get("current_run_text") or ""),
        "updated_at": moment.isoformat(),
    }


def _frozen_line(
    previous: dict[str, Any] | None,
    fresh_line: tuple[str, float] | None,
    status: int,
) -> tuple[str | None, float | None]:
    """A saved line is kept. A new line is written only for a scheduled game that has none."""

    saved = _saved_line(previous)
    if saved is not None:
        return saved
    if status == 1 and fresh_line is not None:
        return fresh_line
    return None, None


def _saved_line(previous: dict[str, Any] | None) -> tuple[str, float] | None:
    if not previous:
        return None
    favorite = previous.get("pregame_favorite")
    spread = previous.get("pregame_spread")
    if not favorite or spread is None:
        return None
    return str(favorite), float(spread)


def _keep_prior_live_stats(row: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    """A failed box score must not replace a good live score with the slower scoreboard."""

    if not previous or int(previous.get("game_status") or 0) != 2:
        return row
    kept = dict(row)
    for key in ("away_score", "home_score", "period", "clock", "away_3pt", "home_3pt", "away_to", "home_to", "current_run_text"):
        if previous.get(key) not in (None, ""):
            kept[key] = previous[key]
    return kept


def _apply_box(row: dict[str, Any], box: dict[str, Any]) -> dict[str, Any]:
    """Live score, clock, threes, and turnovers come from the box score.

    The scoreboard document lags the box score by enough to mis-state the quarter.
    """

    updated = dict(row)
    away = box.get("awayTeam") or {}
    home = box.get("homeTeam") or {}
    if away.get("score") is not None:
        updated["away_score"] = int(away["score"])
    if home.get("score") is not None:
        updated["home_score"] = int(home["score"])
    if box.get("period") is not None:
        updated["period"] = int(box["period"])
    if box.get("gameClock") is not None:
        updated["clock"] = str(box["gameClock"])
    if box.get("gameStatus") in (1, 2, 3):
        updated["game_status"] = int(box["gameStatus"])
    updated["away_3pt"] = _three_text(away.get("statistics") or {})
    updated["home_3pt"] = _three_text(home.get("statistics") or {})
    updated["away_to"] = _turnovers(away.get("statistics") or {})
    updated["home_to"] = _turnovers(home.get("statistics") or {})
    return updated


def _three_text(stats: dict[str, Any]) -> str:
    made = stats.get("threePointersMade")
    attempted = stats.get("threePointersAttempted")
    if made is None or attempted is None:
        return ""
    made_i = int(made)
    attempted_i = int(attempted)
    raw = stats.get("threePointersPercentage")
    if raw is None:
        ratio = (made_i / attempted_i) if attempted_i else 0.0
    else:
        ratio = float(raw)
        if ratio > 1:
            ratio = ratio / 100.0
    return f"{made_i}/{attempted_i} ({round(ratio * 100)}%)"


def _turnovers(stats: dict[str, Any]) -> int:
    total = stats.get("turnoversTotal")
    if total is None:
        total = stats.get("turnovers")
    return 0 if total is None else int(total)


def _insert_snapshot(row: dict[str, Any], moment: datetime) -> None:
    _execute(
        _client()
        .table("radar_snapshots")
        .insert(
            {
                "game_id": row["game_id"],
                "away_score": row["away_score"],
                "home_score": row["home_score"],
                "period": row["period"],
                "clock": row["clock"],
                "captured_at": moment.isoformat(),
            }
        )
    )


def _recent_snapshots(game_id: str) -> list[ScoreSnapshot]:
    rows = _rows(
        _execute(
            _client()
            .table("radar_snapshots")
            .select("away_score,home_score,captured_at")
            .eq("game_id", game_id)
            .order("captured_at", desc=True)
            .limit(SNAPSHOT_LOOKBACK)
        )
    )
    snapshots: list[ScoreSnapshot] = []
    for row in rows:
        captured = _parse_ts(row.get("captured_at"))
        if captured is None:
            continue
        snapshots.append(
            ScoreSnapshot(
                captured_at=captured,
                away_score=int(row["away_score"]),
                home_score=int(row["home_score"]),
            )
        )
    return snapshots


def _active_expiry(game_id: str, rule_type: str, now: datetime) -> datetime | None:
    rows = _rows(
        _execute(
            _client()
            .table("radar_alerts")
            .select("expires_at")
            .eq("game_id", game_id)
            .eq("rule_type", rule_type)
            .gt("expires_at", now.isoformat())
            .limit(1)
        )
    )
    if not rows:
        return None
    return _parse_ts(rows[0].get("expires_at"))


def _insert_alert(game_id: str, rule_type: str, headline: str, context_line: str, moment: datetime) -> None:
    _execute(
        _client()
        .table("radar_alerts")
        .insert(
            {
                "game_id": game_id,
                "rule_type": rule_type,
                "headline": headline,
                "context_line": context_line,
                "created_at": moment.isoformat(),
                "expires_at": (moment + ALERT_TTL).isoformat(),
            }
        )
    )


def _saved_lines() -> dict[str, dict[str, Any]]:
    rows = _rows(_execute(_client().table("radar_games").select("*")))
    return {str(row["game_id"]): row for row in rows}


def _write_games(rows: list[dict[str, Any]], keep_ids: list[str]) -> None:
    client = _client()
    if rows:
        _execute(client.table("radar_games").upsert(rows, on_conflict="game_id"))
    for game_id, row in _saved_lines().items():
        if game_id not in set(keep_ids):
            _execute(client.table("radar_games").delete().eq("game_id", row["game_id"]))


def _client() -> Any:
    try:
        from db.client import get_client

        return get_client()
    except Exception as exc:
        raise RadarStoreError("supabase client is not configured") from exc


def _execute(query: Any) -> Any:
    try:
        return query.execute()
    except RadarStoreError:
        raise
    except Exception as exc:
        raise RadarStoreError(str(exc)) from exc


def _rows(response: Any) -> list[dict[str, Any]]:
    data = getattr(response, "data", None)
    if data is None:
        return []
    if not isinstance(data, list):
        raise RadarStoreError("unexpected supabase payload")
    return [row for row in data if isinstance(row, dict)]


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed
