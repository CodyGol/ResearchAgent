"""Deterministic sports market math, slate projection, and scoring rules."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from domain.sports import (
    Competitor,
    EventStatus,
    MarketType,
    OddsFormat,
    ProbabilisticForecast,
    RawOddsQuote,
    SelectionSide,
    Sport,
    SportsDataError,
    SportsEvent,
    fixture_fingerprint,
)
from services.sports.odds import (
    parse_quoted_price,
    raw_implied_probability,
    remove_margin_proportional,
)
from services.sports.quality import (
    assess_market,
    assess_quotes,
    fair_probability_changes,
    price_movement,
)
from services.sports.scoring import (
    binary_brier_score,
    binary_log_loss,
    forecast_binds_to_event,
    mean_score,
    multiclass_brier_score,
)
from services.sports.slate import build_slate_projection

NOW = datetime(2026, 10, 20, 17, 0, tzinfo=timezone.utc)
START = datetime(2026, 10, 20, 23, 30, tzinfo=timezone.utc)
MAX_AGE = timedelta(minutes=30)


def _event(**overrides: object) -> SportsEvent:
    payload: dict[str, object] = {
        "id": "evt_nba_1",
        "sport": Sport.NBA,
        "league": "nba",
        "home": Competitor(id="bos", name="Boston Celtics"),
        "away": Competitor(id="nyk", name="New York Knicks"),
        "start_time": START,
        "status": EventStatus.SCHEDULED,
    }
    payload.update(overrides)
    return SportsEvent(**payload)  # type: ignore[arg-type]


def _raw(**overrides: object) -> RawOddsQuote:
    payload: dict[str, object] = {
        "id": "q_home",
        "event_id": "evt_nba_1",
        "market_type": MarketType.MONEYLINE,
        "side": SelectionSide.HOME,
        "bookmaker": "draftkings",
        "provider": "the_odds_api",
        "captured_at": NOW - timedelta(minutes=5),
        "source_format": OddsFormat.AMERICAN,
        "source_price": "-110",
    }
    payload.update(overrides)
    return RawOddsQuote(**payload)  # type: ignore[arg-type]


def _pair() -> list[RawOddsQuote]:
    return [
        _raw(),
        _raw(id="q_away", side=SelectionSide.AWAY, source_price="-110"),
    ]


class TestOddsParsing:
    def test_american_even_money_and_juice(self):
        assert parse_quoted_price(OddsFormat.AMERICAN, "+100") == Decimal("2")
        assert parse_quoted_price(OddsFormat.AMERICAN, "-110") == Decimal(210) / Decimal(110)
        assert parse_quoted_price(OddsFormat.AMERICAN, "+150") == Decimal("2.5")

    def test_fractional_and_decimal(self):
        assert parse_quoted_price(OddsFormat.FRACTIONAL, "6/4") == Decimal("2.5")
        assert parse_quoted_price(OddsFormat.DECIMAL, "1.91") == Decimal("1.91")

    @pytest.mark.parametrize(
        ("odds_format", "price"),
        [
            (OddsFormat.AMERICAN, "110"),
            (OddsFormat.AMERICAN, "0"),
            (OddsFormat.AMERICAN, "+0"),
            (OddsFormat.DECIMAL, "1"),
            (OddsFormat.DECIMAL, "0.5"),
            (OddsFormat.FRACTIONAL, "0/1"),
            (OddsFormat.FRACTIONAL, "5/0"),
        ],
    )
    def test_rejects_unusable_prices(self, odds_format: OddsFormat, price: str):
        with pytest.raises(SportsDataError):
            parse_quoted_price(odds_format, price)

    def test_even_two_way_market_has_no_margin_to_remove(self):
        result = remove_margin_proportional([Decimal("0.5"), Decimal("0.5")])
        assert result.applied is False
        assert result.fair_probabilities == [Decimal("0.5"), Decimal("0.5")]
        assert result.overround == 0

    def test_proportional_margin_sums_to_one(self):
        home = raw_implied_probability(Decimal("1.80"))
        away = raw_implied_probability(Decimal("2.10"))
        result = remove_margin_proportional([home, away])
        assert result.applied is True
        assert result.method == "proportional"
        assert result.fair_probabilities is not None
        assert sum(result.fair_probabilities, Decimal(0)) == Decimal(1)

    def test_underround_does_not_invent_fair_probabilities(self):
        result = remove_margin_proportional(
            [raw_implied_probability(Decimal("2.20")), raw_implied_probability(Decimal("2.20"))]
        )
        assert result.applied is False
        assert result.fair_probabilities is None
        assert result.reason == "underround"
        assert result.overround < 0

    def test_three_way_decimal_market_is_coherent(self):
        raw = [
            raw_implied_probability(Decimal(price))
            for price in ("2", "3", "6")
        ]
        result = remove_margin_proportional(raw)
        assert result.applied is False
        assert result.fair_probabilities == raw

    def test_three_way_overround_allocates_a_unit_vector(self):
        raw = [raw_implied_probability(Decimal(price)) for price in ("1.90", "3.40", "4.20")]
        result = remove_margin_proportional(raw)
        assert result.applied is True
        assert result.fair_probabilities is not None
        assert len(result.fair_probabilities) == 3
        assert sum(result.fair_probabilities, Decimal(0)) == Decimal(1)


class TestMarketQuality:
    def test_minus_110_pair_is_an_even_fair_market(self):
        quotes = [parse_to_quote(raw) for raw in _pair()]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "ok"
        assert assessment.prices_are_current is True
        assert [selection.fair_probability for selection in assessment.selections] == [
            Decimal("0.5"),
            Decimal("0.5"),
        ]
        assert assessment.margin_method == "proportional"
        assert assessment.overround is not None
        assert assessment.overround > 0

    def test_stale_prices_keep_fair_probabilities_and_are_not_current(self):
        quotes = [
            parse_to_quote(raw)
            for raw in (
                _raw(captured_at=NOW - timedelta(hours=2)),
                _raw(id="q_away", side=SelectionSide.AWAY, captured_at=NOW - timedelta(hours=2)),
            )
        ]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "stale"
        assert assessment.prices_are_current is False
        assert assessment.selections[0].fair_probability == Decimal("0.5")

    def test_price_at_the_freshness_boundary_is_current(self):
        captured = NOW - MAX_AGE
        quotes = [
            parse_to_quote(raw)
            for raw in (
                _raw(captured_at=captured),
                _raw(id="q_away", side=SelectionSide.AWAY, captured_at=captured),
            )
        ]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.prices_are_current is True

    def test_future_timestamp_beyond_skew_tolerance_blocks_fair_probabilities(self):
        captured = NOW + timedelta(minutes=10)
        quotes = [
            parse_to_quote(raw)
            for raw in (
                _raw(captured_at=captured),
                _raw(id="q_away", side=SelectionSide.AWAY, captured_at=captured),
            )
        ]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "clock_skew"
        assert all(selection.fair_probability is None for selection in assessment.selections)

    def test_small_clock_skew_is_tolerated(self):
        captured = NOW + timedelta(seconds=30)
        quotes = [
            parse_to_quote(raw)
            for raw in (
                _raw(captured_at=captured),
                _raw(id="q_away", side=SelectionSide.AWAY, captured_at=captured),
            )
        ]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "ok"

    def test_one_sided_market_is_incomplete(self):
        assessment = assess_market([parse_to_quote(_raw())], now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "incomplete"
        assert assessment.selections[0].fair_probability is None

    def test_same_timestamp_price_conflict_blocks_the_market(self):
        first = parse_to_quote(_raw(id="q1", source_price="-110"))
        second = parse_to_quote(_raw(id="q2", source_price="-120"))
        away = parse_to_quote(_raw(id="q_away", side=SelectionSide.AWAY))
        assessment = assess_market([first, second, away], now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "conflicting_prices"

    def test_later_quote_replaces_an_earlier_price(self):
        earlier = parse_to_quote(_raw(captured_at=NOW - timedelta(minutes=20), source_price="-110"))
        later = parse_to_quote(
            _raw(id="q_home_later", captured_at=NOW - timedelta(minutes=5), source_price="-130")
        )
        away = parse_to_quote(_raw(id="q_away", side=SelectionSide.AWAY, source_price="-110"))
        assessment = assess_market([earlier, later, away], now=NOW, max_age=MAX_AGE)
        home = next(selection for selection in assessment.selections if selection.side == SelectionSide.HOME)
        assert home.quote_id == "q_home_later"
        assert home.source_price == "-130"

    def test_spread_mirror_and_split_line_warning(self):
        quotes = [
            parse_to_quote(
                _raw(
                    id="spread_home",
                    market_type=MarketType.SPREAD,
                    source_format=OddsFormat.DECIMAL,
                    source_price="1.91",
                    line="-3.25",
                )
            ),
            parse_to_quote(
                _raw(
                    id="spread_away",
                    market_type=MarketType.SPREAD,
                    side=SelectionSide.AWAY,
                    source_format=OddsFormat.DECIMAL,
                    source_price="1.91",
                    line="3.25",
                )
            ),
        ]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "ok"
        assert "split_line" in {warning.value for warning in assessment.warnings}
        assert assessment.display_line == Decimal("-3.25")
        assert sum(
            (selection.fair_probability or Decimal(0) for selection in assessment.selections),
            Decimal(0),
        ) == Decimal(1)

    def test_unmirrored_spread_is_invalid(self):
        quotes = [
            parse_to_quote(
                _raw(
                    market_type=MarketType.SPREAD,
                    source_format=OddsFormat.DECIMAL,
                    source_price="1.91",
                    line="-3.5",
                )
            ),
            parse_to_quote(
                _raw(
                    id="spread_away",
                    market_type=MarketType.SPREAD,
                    side=SelectionSide.AWAY,
                    source_format=OddsFormat.DECIMAL,
                    source_price="1.91",
                    line="-3.5",
                )
            ),
        ]
        assessment = assess_market(quotes, now=NOW, max_age=MAX_AGE)
        assert assessment.status.value == "invalid_line"
        assert all(selection.fair_probability is None for selection in assessment.selections)

    def test_price_movement_requires_the_same_line_and_a_later_timestamp(self):
        earlier = parse_to_quote(_raw(captured_at=NOW - timedelta(hours=3)))
        later = parse_to_quote(_raw(id="q_later", captured_at=NOW - timedelta(minutes=5), source_price="-120"))
        movement = price_movement(earlier, later)
        assert movement.raw_implied_probability_delta != 0
        assert movement.later_captured_at > movement.earlier_captured_at

        moved_line = parse_to_quote(
            _raw(
                id="other_line",
                market_type=MarketType.SPREAD,
                line="-4",
                source_format=OddsFormat.DECIMAL,
                source_price="1.91",
            )
        )
        original_line = parse_to_quote(
            _raw(
                market_type=MarketType.SPREAD,
                line="-3.5",
                source_format=OddsFormat.DECIMAL,
                source_price="1.91",
                captured_at=NOW - timedelta(hours=2),
            )
        )
        with pytest.raises(SportsDataError):
            price_movement(original_line, moved_line)
        with pytest.raises(SportsDataError):
            price_movement(later, earlier)

    def test_fair_probability_change_refuses_a_market_without_fair_prices(self):
        fresh = assess_quotes(
            [parse_to_quote(raw) for raw in _pair()],
            now=NOW,
            max_age=MAX_AGE,
        )[0]
        earlier_quotes = [
            parse_to_quote(raw)
            for raw in (
                _raw(captured_at=NOW - timedelta(hours=3), source_price="+100"),
                _raw(
                    id="q_away",
                    side=SelectionSide.AWAY,
                    captured_at=NOW - timedelta(hours=3),
                    source_price="-120",
                ),
            )
        ]
        # Assess the earlier snapshot as-of three hours ago so those prices were fresh then.
        earlier = assess_market(earlier_quotes, now=NOW - timedelta(hours=3), max_age=MAX_AGE)
        change = fair_probability_changes(earlier, fresh)
        assert change.comparable is True
        assert {item.side for item in change.changes} == {SelectionSide.HOME, SelectionSide.AWAY}

        incomplete = assess_market([parse_to_quote(_raw())], now=NOW, max_age=MAX_AGE)
        blocked = fair_probability_changes(earlier, incomplete)
        assert blocked.comparable is False
        assert blocked.changes == []


class TestSlateProjection:
    def test_fresh_market_is_market_only(self):
        projection = build_slate_projection([_event()], _pair(), generated_at=NOW, max_age=MAX_AGE)
        row = projection.rows[0]
        assert row.analysis_readiness.value == "market_only"
        assert row.readiness_reason.value == "market_only"
        assert "No model forecast" in row.readiness_message
        assert projection.unmatched_quote_ids == []

    def test_postponed_event_is_not_ready_even_with_prices(self):
        projection = build_slate_projection(
            [_event(status=EventStatus.POSTPONED)],
            _pair(),
            generated_at=NOW,
            max_age=MAX_AGE,
        )
        row = projection.rows[0]
        assert row.analysis_readiness.value == "insufficient"
        assert row.readiness_reason.value == "event_not_scheduled"

    def test_in_progress_event_is_outside_the_pregame_window(self):
        projection = build_slate_projection(
            [_event(status=EventStatus.IN_PROGRESS)],
            _pair(),
            generated_at=NOW,
            max_age=MAX_AGE,
        )
        assert projection.rows[0].readiness_reason.value == "pregame_window_closed"

    def test_missing_quotes_and_unmatched_quotes_are_explicit(self):
        orphan = _raw(id="orphan", event_id="evt_other")
        projection = build_slate_projection([_event()], [orphan], generated_at=NOW, max_age=MAX_AGE)
        assert projection.rows[0].readiness_reason.value == "no_market_data"
        assert projection.unmatched_quote_ids == ["orphan"]

    def test_naive_timestamp_is_rejected(self):
        with pytest.raises(ValidationError):
            _raw(captured_at=datetime(2026, 10, 20, 17, 0))

    def test_json_float_line_is_rejected(self):
        with pytest.raises(ValidationError):
            RawOddsQuote.model_validate(
                {
                    "id": "q_home",
                    "event_id": "evt_nba_1",
                    "market_type": "spread",
                    "side": "home",
                    "line": -3.5,
                    "bookmaker": "draftkings",
                    "provider": "the_odds_api",
                    "captured_at": "2026-10-20T16:55:00Z",
                    "source_format": "decimal",
                    "source_price": "1.91",
                }
            )

    def test_fingerprint_changes_when_the_start_time_changes(self):
        first = fixture_fingerprint(Sport.NBA, "NBA", "bos", "nyk", START)
        second = fixture_fingerprint(Sport.NBA, "nba", "BOS", "NYK", START)
        moved = fixture_fingerprint(Sport.NBA, "nba", "bos", "nyk", START + timedelta(days=1))
        assert first == second
        assert first != moved


class TestScoring:
    def test_brier_and_log_loss_for_an_even_forecast(self):
        assert binary_brier_score(Decimal("0.5"), 1) == Decimal("0.25")
        assert binary_log_loss(Decimal("0.5"), 1) == Decimal(2).ln()
        assert multiclass_brier_score([Decimal("0.7"), Decimal("0.2"), Decimal("0.1")], 0) == (
            Decimal("0.3") ** 2 + Decimal("0.2") ** 2 + Decimal("0.1") ** 2
        )

    def test_empty_average_and_extreme_probabilities_fail(self):
        with pytest.raises(SportsDataError):
            mean_score([])
        with pytest.raises(SportsDataError):
            binary_log_loss(Decimal("0"), 1)
        with pytest.raises(SportsDataError):
            binary_brier_score(Decimal("1"), 0)

    def test_forecast_must_be_issued_before_the_bound_kickoff(self):
        with pytest.raises(ValidationError):
            ProbabilisticForecast(
                id="fc_1",
                event_id="evt_nba_1",
                market_type=MarketType.MONEYLINE,
                side=SelectionSide.HOME,
                probability="0.5",
                model_id="market_implied",
                model_version="proportional-v1",
                issued_at=START,
                event_start_time=START,
            )
        forecast = ProbabilisticForecast(
            id="fc_1",
            event_id="evt_nba_1",
            market_type=MarketType.MONEYLINE,
            side=SelectionSide.HOME,
            probability="0.52",
            model_id="market_implied",
            model_version="proportional-v1",
            issued_at=NOW,
            event_start_time=START,
        )
        forecast_binds_to_event(forecast, _event())
        postponed = _event(start_time=START + timedelta(days=1))
        with pytest.raises(SportsDataError):
            forecast_binds_to_event(forecast, postponed)


def parse_to_quote(raw: RawOddsQuote):
    from services.sports.odds import normalize_raw_quote

    return normalize_raw_quote(raw)
