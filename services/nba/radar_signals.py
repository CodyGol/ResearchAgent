"""Receipts for radar alerts. Pure: the store lives in services.nba.radar."""

from __future__ import annotations

import re
from typing import Any

_BUY = re.compile(r"^([A-Z0-9]{2,4}) ([+-]?\d+(?:\.\d+)?) down (\d+)$")
_RUN = re.compile(r"^([A-Z0-9]{2,4}) (\d+)-(\d+) run$")
_PT = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$", re.IGNORECASE)
_DISPLAY = re.compile(r"^(\d{1,3}):(\d{2})")

COVERED = "COVERED"
WON = "WON"
LOST = "LOST"
PUSH = "PUSH"


def receipt_stamp(game: dict[str, Any], rule_type: str, headline: str) -> dict[str, Any]:
    """Identity captured at the moment the alert fires, so it survives the next slate."""

    team = signal_team(rule_type, headline, game.get("pregame_favorite"))
    away = _abbr(game.get("away_team"))
    home = _abbr(game.get("home_team"))
    opponent = other_team(team, away, home)
    return {
        "team_abbr": team or None,
        "opponent_abbr": opponent or None,
        "pregame_favorite": _abbr(game.get("pregame_favorite")) or None,
        "pregame_spread": _float(game.get("pregame_spread")),
        "away_team": away or None,
        "home_team": home or None,
        "trigger_away_score": _int(game.get("away_score")),
        "trigger_home_score": _int(game.get("home_score")),
        "trigger_period": _int(game.get("period")),
        "trigger_clock": str(game.get("clock") or ""),
    }


def signal_team(rule_type: str, headline: str, favorite: Any) -> str:
    match = _BUY.match(headline.strip()) if rule_type == "BUY_LOW_FAV" else _RUN.match(headline.strip())
    if match:
        return match.group(1)
    return _abbr(favorite) if rule_type == "BUY_LOW_FAV" else ""


def other_team(team: str, away: str, home: str) -> str:
    if team and team == away:
        return home
    if team and team == home:
        return away
    return ""


def team_line(team: str, favorite: Any, spread: Any) -> float | None:
    """The signaled club's number. Favorite stays negative. The other side flips."""

    number = _float(spread)
    if number is None or not team:
        return None
    fav = _abbr(favorite)
    if not fav:
        return number
    return number if team == fav else -number


def outcome(team_score: int | None, opp_score: int | None, team_spread: float | None, game_status: int | None) -> str | None:
    """COVERED beats a win that missed the number. A final with no line is just WON or LOST."""

    if game_status != 3 or team_score is None or opp_score is None:
        return None
    margin = team_score - opp_score
    if team_spread is None:
        if margin > 0:
            return WON
        if margin < 0:
            return LOST
        return PUSH
    cover = margin + team_spread
    if abs(cover) < 0.05:
        return PUSH
    if cover > 0:
        return COVERED
    if margin > 0:
        return WON
    return LOST


def format_trigger_clock(period: Any, clock: Any) -> str:
    label = _quarter(period)
    shown = _clock(clock)
    if label and shown:
        return f"{label} {shown}"
    return label or shown


def signal_view(
    alert: dict[str, Any],
    game: dict[str, Any] | None,
    latest: dict[str, Any] | None,
    state: dict[str, Any] | None,
) -> dict[str, Any]:
    """One 48-hour receipt. Trigger is the fire moment. Current score prefers a final on the board."""

    rule = str(alert.get("rule_type") or "")
    headline = str(alert.get("headline") or "")
    team = _abbr(alert.get("team_abbr")) or signal_team(rule, headline, alert.get("pregame_favorite"))
    away = _abbr(alert.get("away_team")) or _abbr((game or {}).get("away_team"))
    home = _abbr(alert.get("home_team")) or _abbr((game or {}).get("home_team"))
    opponent = _abbr(alert.get("opponent_abbr")) or other_team(team, away, home)
    favorite = _abbr(alert.get("pregame_favorite")) or _abbr((game or {}).get("pregame_favorite"))
    raw_spread = alert.get("pregame_spread")
    if raw_spread is None and game is not None:
        raw_spread = game.get("pregame_spread")
    spread = team_line(team, favorite, raw_spread)
    trigger_away = _int(alert.get("trigger_away_score"))
    trigger_home = _int(alert.get("trigger_home_score"))
    period = alert.get("trigger_period")
    clock = alert.get("trigger_clock")
    away_score, home_score, status = _current(game, latest)
    team_score, opp_score = _pair(team, away, home, away_score, home_score)
    return {
        "id": int(alert["id"]),
        "game_id": str(alert.get("game_id") or ""),
        "alert_type": rule,
        "team_abbr": team,
        "opponent_abbr": opponent,
        "pregame_spread": spread,
        "trigger_score": _trigger_score(rule, headline, team, away, home, trigger_away, trigger_home),
        "trigger_clock": format_trigger_clock(period, clock),
        "current_score": None if team_score is None or opp_score is None else f"{team} {team_score} – {opp_score}",
        "game_status": status,
        "state_tag": None if not state else str(state.get("state_tag") or "") or None,
        "ats_roi_pct": None if not state else _float(state.get("ats_roi_pct")),
        "outcome": outcome(team_score, opp_score, spread, status),
        "created_at": str(alert.get("created_at") or ""),
    }


def _current(game: dict[str, Any] | None, latest: dict[str, Any] | None) -> tuple[int | None, int | None, int | None]:
    if game is not None and game.get("game_status") is not None:
        status = int(game["game_status"])
        if status == 3 or latest is None:
            return _int(game.get("away_score")), _int(game.get("home_score")), status
    if latest is not None:
        status = 3 if game is None else int(game["game_status"])
        return _int(latest.get("away_score")), _int(latest.get("home_score")), status
    if game is None:
        return None, None, None
    return _int(game.get("away_score")), _int(game.get("home_score")), int(game["game_status"])


def _trigger_score(rule: str, headline: str, team: str, away: str, home: str, away_score: int | None, home_score: int | None) -> str:
    if rule == "BUY_LOW_FAV":
        match = _BUY.match(headline.strip())
        if match:
            return f"Down {match.group(3)}"
        team_score, opp_score = _pair(team, away, home, away_score, home_score)
        if team_score is None or opp_score is None or team_score >= opp_score:
            return ""
        return f"Down {opp_score - team_score}"
    match = _RUN.match(headline.strip())
    if match:
        return f"{match.group(2)}-{match.group(3)}"
    return ""


def _pair(team: str, away: str, home: str, away_score: int | None, home_score: int | None) -> tuple[int | None, int | None]:
    if away_score is None or home_score is None or not team:
        return None, None
    if team == away:
        return away_score, home_score
    if team == home:
        return home_score, away_score
    return None, None


def _quarter(period: Any) -> str:
    number = _int(period)
    if number is None or number <= 0:
        return ""
    if number <= 4:
        return f"Q{number}"
    if number == 5:
        return "OT"
    return f"OT{number - 4}"


def _clock(clock: Any) -> str:
    text = str(clock or "").strip()
    match = _PT.match(text)
    if match:
        hours = int(match.group(1) or 0)
        minutes = int(match.group(2) or 0) + hours * 60
        seconds = int(float(match.group(3) or 0))
        return f"{minutes}:{seconds:02d}"
    display = _DISPLAY.match(text)
    if not display:
        return ""
    return f"{int(display.group(1))}:{display.group(2)}"


def _abbr(value: Any) -> str:
    return str(value or "").strip().upper()


def _int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
