"""Official game identity from the NBA.com games page.

The league CDN schedule returns 403 from this environment. The games page
embeds `gameId`, `teamId`, and `gameTimeUtc` for the selected league date.
Those fields are checked by the existing schedule parser. Team names are not
an identity.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

_NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    re.DOTALL,
)


def page_props(html: str) -> dict[str, object]:
    match = _NEXT_DATA.search(html)
    if match is None:
        raise ValueError("NBA games page has no schedule payload")
    document = json.loads(match.group(1))
    props = document.get("props", {}).get("pageProps") if isinstance(document, dict) else None
    if not isinstance(props, dict):
        raise ValueError("NBA games page has no pageProps")
    return props


def schedule_document(page_props: dict[str, object]) -> dict[str, object]:
    """Convert one selected-date card feed into the league schedule shape."""

    selected = page_props.get("selectedDate")
    league_date = _league_date(selected)
    feed = page_props.get("gameCardFeed")
    modules = feed.get("modules") if isinstance(feed, dict) else None
    if not isinstance(modules, list):
        raise ValueError("NBA games page has no game cards")
    games: list[dict[str, object]] = []
    for module in modules:
        cards = module.get("cards") if isinstance(module, dict) else None
        if not isinstance(cards, list):
            continue
        for card in cards:
            data = card.get("cardData") if isinstance(card, dict) else None
            if not isinstance(data, dict) or "gameId" not in data:
                continue
            games.append(_card(data, league_date))
    return {
        "leagueSchedule": {
            "seasonYear": "games-page",
            "gameDates": [{"gameDate": league_date, "games": games}],
        }
    }


def _card(data: dict[str, object], league_date: str) -> dict[str, object]:
    return {
        "gameId": data.get("gameId"),
        "gameStatus": data.get("gameStatus"),
        "gameStatusText": data.get("gameStatusText"),
        "gameDate": league_date,
        "gameDateTimeUTC": data.get("gameTimeUtc"),
        "homeTeam": _team(data.get("homeTeam")),
        "awayTeam": _team(data.get("awayTeam")),
    }


def _team(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    team = {"teamId": value.get("teamId"), "teamTricode": value.get("teamTricode")}
    score = value.get("score")
    if score not in (None, ""):
        team["score"] = score
    return team


def _league_date(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("NBA games page has no selected league date")
    parsed = datetime.strptime(value, "%Y-%m-%d")
    return parsed.strftime("%m/%d/%Y")
