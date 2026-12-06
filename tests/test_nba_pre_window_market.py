"""The market block for games observed outside the collection window: which Kalshi and consensus numbers are
offered, and the timestamps that let a reader judge them. Stored rows only, no live calls."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from services.nba.game_view import ScheduleGame, build_game_view, market_snapshot
from services.nba.prospective import ProspectiveObservation

TIP = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
EARLY = TIP - timedelta(hours=9)
LATER = EARLY + timedelta(minutes=30)
GAME = "0022601300"


def _row(kind: str, observed_at: datetime, **fields: object) -> ProspectiveObservation:
    payload: dict[str, object] = {
        "observation_id": f"{kind}-{observed_at.isoformat()}-{fields.get('yes_team_id', '')}-{fields.get('window', '')}",
        "official_game_id": GAME,
        "league_date": "2026-12-06",
        "home_id": "atl",
        "away_id": "bos",
        "tipoff": TIP,
        "kind": kind,
        "market_type": "h2h" if kind != "kalshi" else "kalshi",
        "status": "outside_window",
        "window": "before_window",
        "comparable": False,
        "observed_at": observed_at,
    }
    payload.update(fields)
    return ProspectiveObservation.model_validate(payload)


def consensus(at: datetime = EARLY) -> ProspectiveObservation:
    return _row("consensus", at, bookmaker="consensus", home_no_vig="0.61000000", away_no_vig="0.39000000")


def kalshi(team: str, yes_ask: str | None, at: datetime = EARLY, no_ask: str | None = "0.4000", **fields: object):
    return _row(
        "kalshi", at, ticker=f"KX-{team.upper()}", yes_team_id=team, yes_bid="0.5900", yes_ask=yes_ask,
        no_bid="0.3800", no_ask=no_ask, last_trade_yes="0.6000", **fields,
    )  # fmt: skip


def snapshot(*rows: ProspectiveObservation):
    return market_snapshot(list(rows), "atl", "bos")


def test_both_asks_and_consensus_are_offered_with_their_own_timestamps() -> None:
    market = snapshot(consensus(), kalshi("atl", "0.6400"), kalshi("bos", "0.4200"))
    assert market.freshness == "outside_window"
    assert (market.latest_home, market.latest_away) == ("0.61000000", "0.39000000")
    assert (market.latest_kalshi_home_ask, market.latest_kalshi_away_ask) == ("0.6400", "0.4200")
    assert market.latest_observed_at == market.latest_kalshi_observed_at == "2026-12-06T15:00:00Z"
    assert market.kalshi_home_ask is None and market.kalshi_away_ask is None  # nothing is called executable


def test_a_kalshi_book_older_than_the_consensus_keeps_its_own_older_time() -> None:
    market = snapshot(consensus(LATER), kalshi("atl", "0.6400", EARLY), kalshi("bos", "0.4200", EARLY))
    assert market.latest_observed_at == "2026-12-06T15:30:00Z"
    assert market.latest_kalshi_observed_at == "2026-12-06T15:00:00Z"


def test_the_newest_kalshi_snapshot_is_used_not_an_older_one() -> None:
    market = snapshot(
        consensus(LATER),
        kalshi("atl", "0.5000", EARLY), kalshi("bos", "0.5200", EARLY),
        kalshi("atl", "0.6400", LATER), kalshi("bos", "0.4200", LATER),
    )  # fmt: skip
    assert (market.latest_kalshi_home_ask, market.latest_kalshi_away_ask) == ("0.6400", "0.4200")
    assert market.latest_kalshi_observed_at == "2026-12-06T15:30:00Z"


def test_a_book_without_a_no_ask_is_not_a_valid_quote() -> None:
    market = snapshot(consensus(), kalshi("atl", "0.6400", no_ask=None), kalshi("bos", "0.4200"))
    assert market.latest_kalshi_home_ask is None and market.latest_kalshi_away_ask == "0.4200"


def test_a_last_trade_without_an_ask_is_never_offered_as_a_price() -> None:
    market = snapshot(consensus(), kalshi("atl", None), kalshi("bos", None))
    assert market.latest_kalshi_home_ask is None and market.latest_kalshi_away_ask is None
    assert market.latest_kalshi_observed_at is None


def test_a_contract_for_neither_team_is_ignored() -> None:
    market = snapshot(consensus(), kalshi("nyk", "0.5000"))
    assert market.latest_kalshi_home_ask is None and market.latest_kalshi_away_ask is None
    assert market.latest_kalshi_observed_at is None


def test_unmatched_placeholders_with_no_prices_do_not_count() -> None:
    placeholder = _row("kalshi", EARLY, status="kalshi_unmatched")
    market = snapshot(consensus(), placeholder)
    assert market.latest_kalshi_observed_at is None and market.latest_home == "0.61000000"


def test_kalshi_alone_is_still_reported_with_its_time() -> None:
    market = snapshot(kalshi("atl", "0.6400"), kalshi("bos", "0.4200"))
    assert market.freshness == "outside_window" and market.latest_home is None
    assert market.latest_kalshi_home_ask == "0.6400" and market.latest_kalshi_observed_at is not None


def test_in_window_keeps_executable_asks_and_adds_no_pre_window_fields() -> None:
    inside = {"window": "inside", "status": "valid", "comparable": True}
    market = snapshot(
        _row("sportsbook", TIP, bookmaker="fanduel", home_american=-160, away_american=140, home_no_vig="0.6100", away_no_vig="0.3900", **inside),
        _row("consensus", TIP, bookmaker="consensus", home_no_vig="0.6100", away_no_vig="0.3900", **inside),
        _row("kalshi", TIP, ticker="KX", yes_team_id="atl", yes_ask="0.6400", no_ask="0.4000", **{**inside, "comparable": False}),
        kalshi("bos", "0.4200"),  # an older pre-window book on the other side
    )  # fmt: skip
    assert market.freshness == "in_window"
    assert market.kalshi_home_ask == "0.6400" and market.kalshi_away_ask is None
    assert market.latest_kalshi_observed_at is None and market.latest_kalshi_away_ask is None


def test_game_view_serves_the_same_market_block_as_the_slate() -> None:
    rows = [consensus(), kalshi("atl", "0.6400"), kalshi("bos", "0.4200")]
    schedule = ScheduleGame(
        official_game_id=GAME, league_date="2026-12-06", tipoff=TIP, home_id="atl", away_id="bos", status="scheduled"
    )
    view = build_game_view(GAME, rows, [], schedule=schedule, now=EARLY)
    assert view.market == market_snapshot(rows, "atl", "bos")
    assert view.market is not None and view.market.latest_kalshi_observed_at == "2026-12-06T15:00:00Z"


def test_game_view_market_is_unavailable_when_nothing_is_stored() -> None:
    schedule = ScheduleGame(
        official_game_id=GAME, league_date="2026-12-06", tipoff=TIP, home_id="atl", away_id="bos", status="scheduled"
    )
    view = build_game_view(GAME, [], [], schedule=schedule, now=EARLY)
    assert view.market is not None and view.market.freshness == "unavailable"
