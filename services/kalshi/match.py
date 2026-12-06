"""Map a Kalshi NBA game contract onto one canonical game.

A match requires the configured series, both official team names in the
settlement rules, a YES side that is exactly one of those teams, and one
schedule event for that league date. Ticker order is checked against the
schedule. It is not used by itself.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from domain.nba_teams import NbaTeam, team_by_official_name, team_by_tricode
from domain.sports import Sport, SportsEvent

_TICKER = re.compile(
    r"^(?P<series>[A-Z0-9]+)-(?P<yy>\d{2})(?P<mon>[A-Z]{3})(?P<dd>\d{2})(?P<left>[A-Z]{3})(?P<right>[A-Z]{3})-(?P<yes>[A-Z]{3})$"
)
_MONTHS = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}
_NOT_MONEYLINE = ("spread", "total points", "over/under", "points scored")


class ContractMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    event_ticker: str
    series_ticker: str
    sports_event_id: str
    yes_team_id: str
    no_team_id: str
    game_date: date
    status: str
    rules_primary: str
    rules_secondary: str
    close_time: datetime | None


class MatchRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    ticker: str
    event_ticker: str | None = None
    detail: str = ""


def match_contract(
    market: object,
    events: list[SportsEvent],
    *,
    expected_series: str,
) -> ContractMatch | MatchRejection:
    if not isinstance(market, dict):
        return MatchRejection(reason="malformed_contract", ticker="", detail="market is not an object")
    ticker = market.get("ticker") if isinstance(market.get("ticker"), str) else ""
    event_ticker = market.get("event_ticker") if isinstance(market.get("event_ticker"), str) else None
    if not ticker:
        return MatchRejection(reason="malformed_contract", ticker="", event_ticker=event_ticker, detail="ticker is missing")
    series = expected_series.strip().upper()
    parsed = _TICKER.fullmatch(ticker)
    if parsed is None or parsed.group("series") != series:
        return MatchRejection(reason="wrong_series", ticker=ticker, event_ticker=event_ticker, detail=series)
    if market.get("market_type") not in (None, "binary"):
        return MatchRejection(reason="not_binary", ticker=ticker, event_ticker=event_ticker)
    if market.get("mve_collection_ticker"):
        return MatchRejection(reason="combo_market", ticker=ticker, event_ticker=event_ticker)
    rules = market.get("rules_primary") if isinstance(market.get("rules_primary"), str) else ""
    secondary = market.get("rules_secondary") if isinstance(market.get("rules_secondary"), str) else ""
    folded_rules = " ".join(rules.casefold().split())
    if not folded_rules:
        return MatchRejection(reason="unclear_settlement", ticker=ticker, event_ticker=event_ticker, detail="rules_primary is empty")
    if not any(token in folded_rules for token in ("win", "winner")):
        return MatchRejection(reason="unclear_settlement", ticker=ticker, event_ticker=event_ticker, detail="rules do not say who wins")
    if any(token in folded_rules for token in _NOT_MONEYLINE):
        return MatchRejection(reason="not_moneyline", ticker=ticker, event_ticker=event_ticker)
    left = team_by_tricode(parsed.group("left"))
    right = team_by_tricode(parsed.group("right"))
    yes = team_by_tricode(parsed.group("yes"))
    if left is None or right is None or yes is None or left.team_id == right.team_id or yes.team_id not in {left.team_id, right.team_id}:
        return MatchRejection(reason="yes_side_unresolved", ticker=ticker, event_ticker=event_ticker, detail="ticker teams are not an NBA pair")
    title = market.get("yes_sub_title") if isinstance(market.get("yes_sub_title"), str) else ""
    titled = team_by_official_name(title)
    if titled is None or titled.team_id != yes.team_id:
        return MatchRejection(reason="yes_side_unresolved", ticker=ticker, event_ticker=event_ticker, detail="yes_sub_title does not match the ticker")
    if not _rules_name(folded_rules, left) or not _rules_name(folded_rules, right):
        return MatchRejection(reason="unclear_settlement", ticker=ticker, event_ticker=event_ticker, detail="rules do not name both teams")
    if _extra_team(folded_rules, {left.team_id, right.team_id}):
        return MatchRejection(reason="ticker_rules_conflict", ticker=ticker, event_ticker=event_ticker, detail="rules name another team")
    game_date = _ticker_date(parsed.group("yy"), parsed.group("mon"), parsed.group("dd"))
    if game_date is None:
        return MatchRejection(reason="missing_game_date", ticker=ticker, event_ticker=event_ticker)
    candidates = [
        event
        for event in events
        if event.sport is Sport.NBA
        and event.game_date == game_date
        and {event.home.id, event.away.id} == {left.team_id, right.team_id}
    ]
    if len(candidates) != 1:
        reason = "ambiguous_contract" if len(candidates) > 1 else "teams_not_on_schedule"
        return MatchRejection(reason=reason, ticker=ticker, event_ticker=event_ticker, detail=game_date.isoformat())
    event = candidates[0]
    if {event.home.id, event.away.id} != {left.team_id, right.team_id}:
        return MatchRejection(reason="teams_not_on_schedule", ticker=ticker, event_ticker=event_ticker)
    no_team = right if yes.team_id == left.team_id else left
    status = market.get("status") if isinstance(market.get("status"), str) else ""
    if not status:
        return MatchRejection(reason="malformed_contract", ticker=ticker, event_ticker=event_ticker, detail="status is missing")
    return ContractMatch(
        ticker=ticker,
        event_ticker=event_ticker or "",
        series_ticker=series,
        sports_event_id=event.id,
        yes_team_id=yes.team_id,
        no_team_id=no_team.team_id,
        game_date=game_date,
        status=status,
        rules_primary=rules.strip(),
        rules_secondary=secondary.strip(),
        close_time=_optional_time(market.get("close_time")),
    )


def _rules_name(folded_rules: str, team: NbaTeam) -> bool:
    return " ".join(team.official_name.casefold().split()) in folded_rules


def _extra_team(folded_rules: str, allowed: set[str]) -> bool:
    from domain.nba_teams import NBA_TEAMS

    for team in NBA_TEAMS:
        if team.team_id in allowed:
            continue
        if _rules_name(folded_rules, team):
            return True
    return False


def _ticker_date(year: str, month: str, day: str) -> date | None:
    month_number = _MONTHS.get(month)
    if month_number is None:
        return None
    try:
        return date(2000 + int(year), month_number, int(day))
    except ValueError:
        return None


def _optional_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
