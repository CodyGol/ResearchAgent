"""Dead-ball windows, entry gates, and Telegram text. No I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from services.nba.kalshi_fees import FeeInputError, kalshi_fee

NEAR_TIP_SECONDS = 60 * 60
ENTRY_WINDOWS = frozenset({"TIMEOUT", "END_Q1", "HALFTIME", "END_Q3"})
TIER_1 = "TIER_1"
SUB_60 = "SUB_60"
MAKER_FEE_MULTIPLIER = Decimal("0.25")
SAVINGS_CONTRACTS = 100


@dataclass(frozen=True)
class SentMark:
    alert_key: str
    game_id: str
    team: str
    entry_ask: int | None
    window_type: str
    close_ask: int | None = None
    sent_at: datetime | None = None


@dataclass(frozen=True)
class EntrySignal:
    team: str
    close_ask: int
    entry_ask: int
    entry_bid: int
    maker_bid: int
    spread: int
    drop: int
    open_interest: int


@dataclass(frozen=True)
class SideLine:
    made_3: int | None = None
    att_3: int | None = None
    pct_3: int | None = None
    turnovers: int | None = None
    oreb: int | None = None
    fta: int | None = None
    fouls: tuple[str, ...] = ()


def clock_seconds(display: str) -> float | None:
    """Seconds remaining. A blank or unparsable clock is unknown, not zero."""

    text = (display or "").strip()
    if not text:
        return None
    if ":" in text:
        minutes, _, seconds = text.partition(":")
        try:
            return int(minutes) * 60 + float(seconds)
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def near_tip(espn_state: str, tipoff: datetime | None, now: datetime) -> bool:
    if espn_state != "pre" or tipoff is None:
        return False
    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    start = tipoff if tipoff.tzinfo is not None else tipoff.replace(tzinfo=timezone.utc)
    return abs((start - moment).total_seconds()) <= NEAR_TIP_SECONDS


def deadball_window(
    *,
    status_name: str,
    period: int,
    clock_seconds_value: float | None,
    espn_state: str,
    completed: bool,
    last_play: str,
    previous_period: int | None,
    previous_clock: str | None,
    clock_text: str,
) -> str | None:
    """The single dead-ball label for this scoreboard row, if it is one."""

    name = (status_name or "").upper()
    if name == "STATUS_FINAL" or completed:
        return "FINAL"
    if name == "STATUS_HALFTIME" or (period == 2 and name == "STATUS_END_PERIOD"):
        return "HALFTIME"
    if period == 3 and name == "STATUS_END_PERIOD":
        return "END_Q3"
    if period == 1 and name == "STATUS_END_PERIOD":
        return "END_Q1"
    frozen = previous_period is not None and previous_period == period and previous_clock == clock_text
    timed_out = "timeout" in (last_play or "").lower()
    clock_known = clock_seconds_value is not None and clock_seconds_value > 0
    if (
        espn_state == "in"
        and clock_known
        and (period < 4 or (clock_seconds_value or 0) >= 120.0)
        and (frozen or timed_out)
    ):
        return "TIMEOUT"
    return None


def qualify_side(
    *,
    close_ask: int | None,
    entry_ask: int | None,
    entry_bid: int | None,
    open_interest: int | None,
) -> tuple[int, int, int, int] | None:
    """Return maker bid, spread, and drop when the moneyline gates all pass."""

    if entry_ask is None or entry_bid is None or close_ask is None or open_interest is None:
        return None
    if not 25 <= entry_ask <= 55:
        return None
    drop = close_ask - entry_ask
    if drop < 15:
        return None
    spread = entry_ask - entry_bid
    if spread < 0 or spread > 3:
        return None
    if open_interest < 5000:
        return None
    maker = entry_bid + 1 if spread >= 2 else entry_bid
    return maker, spread, drop, open_interest


def next_entry_key(sent: list[SentMark], game_id: str, team: str, entry_ask: int) -> str | None:
    """First alert is :1. A second alert needs an 8-cent further drop. Two entries per game."""

    entries = [row for row in sent if row.game_id == game_id and row.window_type != "FINAL"]
    if len(entries) >= 2:
        return None
    mine = [row for row in entries if row.team == team]
    if not mine:
        return f"{game_id}:{team}:1"
    if any(row.alert_key.endswith(":2") for row in mine):
        return None
    previous = mine[0].entry_ask
    if previous is None or previous - entry_ask < 8:
        return None
    return f"{game_id}:{team}:2"


def needs_final_grade(sent: list[SentMark], game_id: str) -> bool:
    rows = [row for row in sent if row.game_id == game_id]
    entered = any(row.window_type != "FINAL" for row in rows)
    graded = any(row.window_type == "FINAL" for row in rows)
    return entered and not graded


def alert_tier(close_ask: int) -> str:
    """TIER_1 goes to Telegram. SUB_60 is logged and stays silent."""

    return TIER_1 if close_ask >= 60 else SUB_60


def queue_depth(levels: list[tuple[int, int]] | None, maker_bid: int) -> tuple[int, int] | None:
    """Contracts at maker_bid, or the highest bid when that price is absent."""

    if not levels:
        return None
    exact = [size for price, size in levels if price == maker_bid and size > 0]
    if exact:
        return maker_bid, sum(exact)
    positive = [(price, size) for price, size in levels if size > 0]
    if not positive:
        return None
    return max(positive)


def maker_savings(entry_ask_cents: int, maker_bid_cents: int) -> tuple[Decimal, Decimal, Decimal] | None:
    """Dollars saved per 100 contracts: spread, taker-minus-maker fee, and the sum.

    Taker fee is ``0.07 * C * P * (1-P)``. Maker fee is one quarter of that rate
    (``0.0175``), the same ceiling to $0.0001 used by ``kalshi_fee``.
    """

    if maker_bid_cents >= entry_ask_cents:
        spread = Decimal(0)
    else:
        spread = Decimal(entry_ask_cents - maker_bid_cents)
    try:
        taker = kalshi_fee(Decimal(entry_ask_cents) / Decimal(100), SAVINGS_CONTRACTS)
        maker = kalshi_fee(
            Decimal(maker_bid_cents) / Decimal(100),
            SAVINGS_CONTRACTS,
            MAKER_FEE_MULTIPLIER,
        )
    except FeeInputError:
        return None
    fee = taker - maker
    return spread, fee, spread + fee


def format_entry(
    *,
    window: str,
    away: str,
    away_score: int,
    home: str,
    home_score: int,
    team: str,
    opponent: str,
    signal: EntrySignal,
    team_line: SideLine | None,
    opp_line: SideLine | None,
    depth: tuple[int, int] | None = None,
    wave: int | None = None,
) -> str:
    diff = home_score - away_score
    signed = f"+{diff}" if diff > 0 else str(diff)
    oi = f"${signal.open_interest / 1000:.1f}k"
    lines: list[str] = []
    if wave == 2:
        lines.append("🔥 WAVE-2 PRIORITY")
    lines.append(f"{window} | {away} {away_score} @ {home} {home_score} ({signed})")
    lines.append(
        f"{team}: Close {signal.close_ask}¢ → Live {signal.entry_ask}¢ (-{signal.drop}¢) | "
        f"Ref Maker: {signal.maker_bid}¢ (Spread {signal.spread}¢ · OI {oi})"
    )
    lines.append(_book_line(signal, depth))
    if team_line is None or opp_line is None:
        return "\n".join(lines)
    lines.append(
        "3PT: "
        f"{team} {_shot(team_line)} vs {opponent} {_shot(opp_line)}"
    )
    lines.append(
        f"Poss: {team} {_num(team_line.turnovers)} TO / {_num(team_line.oreb)} OREB | "
        f"{opponent} {_num(opp_line.turnovers)} TO / {_num(opp_line.oreb)} OREB"
    )
    fouls = ", ".join(team_line.fouls + opp_line.fouls) or "None"
    lines.append(f"Fouls: {fouls}")
    return "\n".join(lines)


def format_final(
    *,
    away: str,
    away_score: int,
    home: str,
    home_score: int,
    grades: list[tuple[str, int | None, int | None, str]],
) -> str:
    diff = home_score - away_score
    signed = f"+{diff}" if diff > 0 else str(diff)
    lines = [f"FINAL GRADE | {away} {away_score} @ {home} {home_score} ({signed})"]
    for team, entry, peak, outcome in grades:
        entry_text = "—" if entry is None else f"{entry}¢"
        peak_text = "—" if peak is None else f"{peak}¢"
        lines.append(f"{team}: entry {entry_text} → max bid {peak_text} | {outcome}")
    return "\n".join(lines)


def grade_outcome(team: str, away: str, away_score: int, home: str, home_score: int) -> str:
    """Stored result. A tie is LOST because the column is only WON or LOST."""

    return "WON" if settlement(team, away, away_score, home, home_score) == "WON" else "LOST"


def settlement(team: str, away: str, away_score: int, home: str, home_score: int) -> str:
    team_score = away_score if team == away else home_score
    other = home_score if team == away else away_score
    if team_score > other:
        return "WON"
    if team_score < other:
        return "LOST"
    return "PUSH"


def parse_summary_sides(payload: dict, period: int) -> dict[str, SideLine]:
    """Team shooting and foul trouble from one ESPN summary. Missing blocks stay empty."""

    box = payload.get("boxscore") if isinstance(payload.get("boxscore"), dict) else {}
    found: dict[str, SideLine] = {}
    teams = box.get("teams") if isinstance(box.get("teams"), list) else []
    for block in teams:
        if not isinstance(block, dict):
            continue
        side = str(block.get("homeAway") or "").lower()
        abbr = _abbr(block)
        key = abbr or side
        if not key:
            continue
        stats = {
            str(item.get("name")): item
            for item in (block.get("statistics") or [])
            if isinstance(item, dict) and item.get("name")
        }
        made, attempts = _made_attempted(stats.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted"))
        found[key] = SideLine(
            made_3=made,
            att_3=attempts,
            pct_3=_pct(stats.get("threePointFieldGoalPct"), made, attempts),
            turnovers=_whole(stats.get("turnovers")),
            oreb=_whole(stats.get("offensiveRebounds")),
            fta=_whole(stats.get("freeThrowsAttempted")),
        )
    threshold = 3 if period <= 2 else 4
    players = box.get("players") if isinstance(box.get("players"), list) else []
    fouls: dict[str, list[str]] = {}
    for block in players:
        if not isinstance(block, dict):
            continue
        abbr = _abbr(block)
        if not abbr:
            continue
        fouls[abbr] = _foul_names(block, threshold)
    merged: dict[str, SideLine] = {}
    for key, line in found.items():
        merged[key] = SideLine(
            made_3=line.made_3,
            att_3=line.att_3,
            pct_3=line.pct_3,
            turnovers=line.turnovers,
            oreb=line.oreb,
            fta=line.fta,
            fouls=tuple(fouls.get(key, ())),
        )
    for abbr, names in fouls.items():
        if abbr not in merged:
            merged[abbr] = SideLine(fouls=tuple(names))
    return merged


def _book_line(signal: EntrySignal, depth: tuple[int, int] | None) -> str:
    saved = maker_savings(signal.entry_ask, signal.maker_bid)
    money = "fee N/A" if saved is None else (
        f"Save {_dollars(saved[2])}/100 (spread {_dollars(saved[0])} + fee {_dollars(saved[1])})"
    )
    if depth is None:
        return f"Book: N/A | {money}"
    price, size = depth
    label = f"{size:,} @ {price}¢" if price == signal.maker_bid else f"{size:,} @ {price}¢ top"
    return f"Book: {label} | {money}"


def _dollars(value: Decimal) -> str:
    cents = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"${cents:.2f}"


def _shot(line: SideLine) -> str:
    made = _num(line.made_3)
    attempts = _num(line.att_3)
    pct = "—" if line.pct_3 is None else str(line.pct_3)
    return f"{made}/{attempts} ({pct}%)"


def _num(value: int | None) -> str:
    return "—" if value is None else str(value)


def _abbr(block: dict) -> str:
    team = block.get("team") if isinstance(block.get("team"), dict) else {}
    return str(team.get("abbreviation") or "").upper()


def _made_attempted(stat: object) -> tuple[int | None, int | None]:
    display = str(stat.get("displayValue") or "") if isinstance(stat, dict) else ""
    made, separator, attempted = display.partition("-")
    if not separator or not made.isdigit() or not attempted.isdigit():
        return None, None
    return int(made), int(attempted)


def _whole(stat: object) -> int | None:
    display = str(stat.get("displayValue") or "") if isinstance(stat, dict) else ""
    try:
        return int(float(display))
    except ValueError:
        return None


def _pct(stat: object, made: int | None, attempts: int | None) -> int | None:
    display = str(stat.get("displayValue") or "") if isinstance(stat, dict) else ""
    try:
        return round(float(display))
    except ValueError:
        if made is None or not attempts:
            return None
        return round(100 * made / attempts)


def _foul_names(block: dict, threshold: int) -> list[str]:
    names: list[str] = []
    for section in block.get("statistics") or []:
        if not isinstance(section, dict):
            continue
        labels = [str(label) for label in (section.get("labels") or section.get("keys") or [])]
        index = _foul_index(labels)
        if index is None:
            continue
        for athlete in section.get("athletes") or []:
            if not isinstance(athlete, dict):
                continue
            stats = athlete.get("stats") or []
            if index >= len(stats):
                continue
            try:
                fouls = int(float(stats[index]))
            except (TypeError, ValueError):
                continue
            if fouls < threshold:
                continue
            person = athlete.get("athlete") if isinstance(athlete.get("athlete"), dict) else {}
            name = str(person.get("shortName") or person.get("displayName") or "player")
            names.append(f"{name} {fouls} PF")
    return names


def _foul_index(labels: list[str]) -> int | None:
    for label in ("PF", "fouls", "personalFouls"):
        if label in labels:
            return labels.index(label)
    lowered = [label.lower() for label in labels]
    if "pf" in lowered:
        return lowered.index("pf")
    return None
