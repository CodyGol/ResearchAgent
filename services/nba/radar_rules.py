"""Deterministic NBA Live Radar rules. No I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Sequence

BUY_LOW_FAV = "BUY_LOW_FAV"
SCORING_RUN = "SCORING_RUN"

# A run is measured against the snapshot nearest the middle of this window.
WINDOW_START_SECONDS = 180.0
WINDOW_END_SECONDS = 240.0
WINDOW_TARGET_SECONDS = 210.0
RUN_TEXT_NET = 8
RUN_ALERT_NET = 10
RUN_ALERT_OPPONENT_MAX = 2
BUY_LOW_MIN_SPREAD = -5.5
BUY_LOW_MIN_DEFICIT = 10
BUY_LOW_PERIODS = frozenset({1, 2})
# A good record that is not winning the scoreboard, or a team in a slump, is not a blind buy.
BUY_LOW_CAUTION_TAGS = frozenset({"PAPER_TIGER", "SLUMPING"})


@dataclass(frozen=True)
class RuleAlert:
    rule_type: str
    headline: str
    context_line: str


@dataclass(frozen=True)
class ScoreSnapshot:
    captured_at: datetime
    away_score: int
    home_score: int


@dataclass(frozen=True)
class RunAssessment:
    current_run_text: str
    alert: RuleAlert | None


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def cooldown_blocks(expires_at: datetime | None, now: datetime) -> bool:
    """True when an alert for the same game and rule is still inside its 10-minute window."""

    if expires_at is None:
        return False
    return _aware(expires_at) > _aware(now)


def pick_run_baseline(snapshots: Sequence[ScoreSnapshot], now: datetime) -> ScoreSnapshot | None:
    """The snapshot closest to 3.5 minutes ago, limited to those 3–4 minutes old.

    A tie prefers the more recent snapshot. Anything outside the window is ignored,
    including the opening tip and the snapshot just written by this tick.
    """

    moment = _aware(now)
    best: ScoreSnapshot | None = None
    best_key: tuple[float, float] | None = None
    for snap in snapshots:
        age = (moment - _aware(snap.captured_at)).total_seconds()
        if age < WINDOW_START_SECONDS or age > WINDOW_END_SECONDS:
            continue
        key = (abs(age - WINDOW_TARGET_SECONDS), age)
        if best_key is None or key < best_key:
            best = snap
            best_key = key
    return best


def buy_low_favorite(
    *,
    period: int,
    pregame_spread: float | None,
    pregame_favorite: str | None,
    away_team: str,
    home_team: str,
    away_score: int,
    home_score: int,
    favorite_state: str | None = None,
) -> RuleAlert | None:
    """Favorite of 5.5 or more, trailing by 10 or more, in the first half only.

    A paper tiger or a slumping favorite is not a blind buy-low. An unknown
    state still fires: a missing row must not hide a real deficit.
    """

    if period not in BUY_LOW_PERIODS:
        return None
    if pregame_spread is None or pregame_spread > BUY_LOW_MIN_SPREAD:
        return None
    favorite = (pregame_favorite or "").strip().upper()
    if favorite == home_team.upper():
        margin = home_score - away_score
    elif favorite == away_team.upper():
        margin = away_score - home_score
    else:
        return None
    deficit = -margin
    if deficit < BUY_LOW_MIN_DEFICIT:
        return None
    if (favorite_state or "").strip().upper() in BUY_LOW_CAUTION_TAGS:
        return None
    spread_text = _spread_text(pregame_spread)
    return RuleAlert(
        rule_type=BUY_LOW_FAV,
        headline=f"{favorite} {spread_text} down {deficit}",
        context_line=(
            f"Pregame favorite {favorite} {spread_text} is trailing by {deficit} in Q{period}."
        ),
    )


def scoring_run(
    *,
    away_team: str,
    home_team: str,
    away_score: int,
    home_score: int,
    then_away: int,
    then_home: int,
) -> RunAssessment:
    """Compare the current score with a baseline a few minutes earlier.

    `current_run_text` is set for an 8-point net swing. An alert fires for a 10-0
    (or a louder unanswered run) and for a 12-2 (net of at least 10, opponent 2 or fewer).
    """

    away_delta = away_score - then_away
    home_delta = home_score - then_home
    if away_delta < 0 or home_delta < 0:
        return RunAssessment(current_run_text="", alert=None)

    swings = (
        (away_delta - home_delta, away_team, away_delta, home_delta),
        (home_delta - away_delta, home_team, home_delta, away_delta),
    )
    net, team, scored, allowed = max(swings, key=lambda item: item[0])
    if net < RUN_TEXT_NET:
        return RunAssessment(current_run_text="", alert=None)

    text = f"{team} {scored}-{allowed}"
    alert = None
    if net >= RUN_ALERT_NET and allowed <= RUN_ALERT_OPPONENT_MAX:
        alert = RuleAlert(
            rule_type=SCORING_RUN,
            headline=f"{team} {scored}-{allowed} run",
            context_line=f"{team} outscored the opponent {scored}-{allowed} over the last 3–4 minutes.",
        )
    return RunAssessment(current_run_text=text, alert=alert)


def _spread_text(spread: float) -> str:
    if float(spread).is_integer():
        return f"{spread:.0f}"
    return f"{spread:.1f}"
