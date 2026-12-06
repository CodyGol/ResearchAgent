"""Read the NBA schedule and one game. POST /nba/refresh is the only provider call."""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from services.nba.game_view import GameNotFound, load_game_view, movement_points
from services.nba.observation_source import ObservationSourceError, refresh_enabled
from services.nba.refresh import refresh_authorized, refresh_slate
from services.nba.slate import load_slate

router = APIRouter(prefix="/nba", tags=["nba"])
_OFFICIAL_ID = re.compile(r"^\d{10}$")
_LEAGUE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@router.get("/games")
def read_games(
    date: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> JSONResponse:
    if date is not None and _LEAGUE_DATE.fullmatch(date) is None:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    if status not in {None, "upcoming", "completed"}:
        raise HTTPException(status_code=400, detail="status must be upcoming or completed")
    try:
        slate = load_slate(league_date=date, status=status)
    except ObservationSourceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    body = slate.model_dump(mode="json")
    body["refresh_enabled"] = refresh_enabled()
    return JSONResponse(body)


@router.get("/games/{official_id}")
def read_game(official_id: str) -> JSONResponse:
    if _OFFICIAL_ID.fullmatch(official_id) is None:
        raise HTTPException(status_code=400, detail="official game id must be 10 digits")
    try:
        view = load_game_view(official_id)
    except GameNotFound:
        raise HTTPException(status_code=404, detail="no scheduled game for this official game id") from None
    except ObservationSourceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    body = view.model_dump(mode="json")
    body["movement"] = [point.model_dump(mode="json") for point in movement_points(view)]
    return JSONResponse(body)


@router.post("/refresh")
def refresh_games(request: Request) -> JSONResponse:
    host = request.client.host if request.client is not None else None
    allowed, status = refresh_authorized(host, request.headers.get("x-nba-refresh-token"))
    if not allowed:
        raise HTTPException(status_code=status, detail="refresh is not authorized")
    summary = refresh_slate()
    code = 409 if summary.blocked else 200 if summary.ok else 502
    return JSONResponse(summary.model_dump(mode="json"), status_code=code)
