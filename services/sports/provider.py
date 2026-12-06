"""Provider port for upcoming NBA events and pregame quotes.

The fixture adapter is the only implementation. It does not call a network
and does not calculate probabilities. Odds conversion stays in services.sports.odds.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from domain.sports import RawOddsQuote, Sport, SportsEvent, WeekScope

FIXTURE_PROVIDER_NAME = "fixture_nba"
NFL_WEEK7_FIXTURE_NAME = "nfl_week7_2026.json"


class ProviderError(Exception):
    """The provider did not return a usable slate. The ingest run is untrustworthy."""

    retryable = False


class ProviderTimeout(ProviderError):
    """The provider did not answer in time. A later run may succeed."""

    retryable = True


class ProviderMalformed(ProviderError):
    """The payload is not a slate. Retrying the same body will fail the same way."""

    retryable = False


class RejectedRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str | None = None
    reason: str


class ProviderBatch(BaseModel):
    """Events and raw quotes that already match the internal contracts."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    events: list[SportsEvent]
    quotes: list[RawOddsQuote]
    rejected: list[RejectedRecord]


class SportsOddsProvider:
    """Structural interface for a pregame NBA feed. Adapters map vendor fields here."""

    name: str

    def fetch_upcoming(self) -> ProviderBatch:
        raise NotImplementedError


def default_fixture_path() -> Path:
    """Checked-in NBA slate. Kept for the original projection tests."""

    return _fixture_file("nba_slate.json")


def nfl_week7_fixture_path() -> Path:
    """Checked-in 2026 NFL Week 7 schedule. No odds prices."""

    return _fixture_file(NFL_WEEK7_FIXTURE_NAME)


def _fixture_file(name: str) -> Path:
    repo = Path(__file__).resolve().parents[2] / "research-client" / "fixtures" / name
    bundled = Path(__file__).resolve().parent / "fixtures" / name
    if repo.is_file():
        return repo
    return bundled


class FixtureSportsProvider(SportsOddsProvider):
    """Reads the checked-in NBA slate. `fault` simulates a dead or garbage feed."""

    name = FIXTURE_PROVIDER_NAME

    def __init__(
        self,
        payload: object | None = None,
        *,
        path: Path | None = None,
        fault: str | None = None,
        scope: WeekScope | None = None,
        provider_name: str | None = None,
    ) -> None:
        if fault not in (None, "timeout", "malformed"):
            raise ValueError("fault must be timeout, malformed, or omitted")
        self._payload = payload
        self._path = path
        self._fault = fault
        self._scope = scope
        self.name = provider_name or (FIXTURE_PROVIDER_NAME if scope is None else _scope_provider_name(scope))

    def fetch_upcoming(self) -> ProviderBatch:
        if self._fault == "timeout":
            raise ProviderTimeout("fixture provider timed out")
        if self._fault == "malformed":
            raise ProviderMalformed("fixture provider returned a malformed response")
        payload = self._load()
        if not isinstance(payload, dict):
            raise ProviderMalformed("fixture payload is not an object")
        events_raw = payload.get("events")
        quotes_raw = payload.get("quotes")
        if not isinstance(events_raw, list) or not isinstance(quotes_raw, list):
            raise ProviderMalformed("fixture payload is missing events or quotes")

        scope = self._scope if self._scope is not None else _scope_from_payload(payload)
        events: list[SportsEvent] = []
        quotes: list[RawOddsQuote] = []
        rejected: list[RejectedRecord] = []
        for index, item in enumerate(events_raw):
            parsed = _parse_event(item, index, scope)
            if isinstance(parsed, RejectedRecord):
                rejected.append(parsed)
                continue
            events.append(_stamp_provider(parsed, self.name))
        known = {event.id for event in events}
        for index, item in enumerate(quotes_raw):
            parsed_quote = _parse_quote(item, index, known)
            if isinstance(parsed_quote, RejectedRecord):
                rejected.append(parsed_quote)
                continue
            quotes.append(parsed_quote)
        return ProviderBatch(
            provider=self.name,
            events=events,
            quotes=quotes,
            rejected=rejected,
        )

    def _load(self) -> object:
        if self._payload is not None:
            return self._payload
        path = self._path or default_fixture_path()
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ProviderMalformed(f"fixture file is missing: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ProviderMalformed("fixture file is not JSON") from exc


def load_fixture_document(path: Path | None = None) -> dict[str, object]:
    document_path = path or default_fixture_path()
    payload = json.loads(document_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ProviderMalformed("fixture file is not an object")
    return payload


def production_fixture_provider(fault: str | None = None) -> FixtureSportsProvider:
    """The Week 7 schedule fixture used by ingest and the sports page."""

    path = nfl_week7_fixture_path()
    document = load_fixture_document(path)
    scope_raw = document.get("scope")
    if not isinstance(scope_raw, dict):
        raise ProviderMalformed("NFL Week 7 fixture is missing a scope")
    scope = WeekScope.model_validate(scope_raw)
    return FixtureSportsProvider(path=path, scope=scope, fault=fault)


def _scope_provider_name(scope: WeekScope) -> str:
    return f"fixture_{scope.sport.value}_{scope.season_year}_{scope.season_type.value}_w{scope.week}"


def _scope_from_payload(payload: dict[str, object]) -> WeekScope | None:
    raw = payload.get("scope")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ProviderMalformed("fixture scope is not an object")
    return WeekScope.model_validate(raw)


def _stamp_provider(event: SportsEvent, provider_name: str) -> SportsEvent:
    provider_ids = dict(event.provider_ids)
    provider_ids.setdefault(provider_name, event.id)
    return event.model_copy(update={"provider_ids": provider_ids})


def _parse_event(
    item: object,
    index: int,
    scope: WeekScope | None,
) -> SportsEvent | RejectedRecord:
    source_id = item.get("id") if isinstance(item, dict) else None
    label = source_id if isinstance(source_id, str) else f"event[{index}]"
    if not isinstance(item, dict):
        return RejectedRecord(source_id=label, reason="invalid_event")
    try:
        event = SportsEvent.model_validate(item)
    except ValidationError:
        return RejectedRecord(source_id=label, reason="invalid_event")
    if scope is None:
        if event.sport is not Sport.NBA:
            return RejectedRecord(source_id=event.id, reason="sport_not_nba")
        return event
    if (
        event.sport is not scope.sport
        or event.season_year != scope.season_year
        or event.season_type is not scope.season_type
        or event.week != scope.week
    ):
        return RejectedRecord(source_id=event.id, reason="outside_week_scope")
    return event


def _parse_quote(
    item: object,
    index: int,
    known_event_ids: set[str],
) -> RawOddsQuote | RejectedRecord:
    source_id = item.get("id") if isinstance(item, dict) else None
    label = source_id if isinstance(source_id, str) else f"quote[{index}]"
    if not isinstance(item, dict):
        return RejectedRecord(source_id=label, reason="invalid_quote")
    try:
        quote = RawOddsQuote.model_validate(item)
    except ValidationError:
        return RejectedRecord(source_id=label, reason="invalid_quote")
    if quote.event_id not in known_event_ids:
        return RejectedRecord(source_id=quote.id, reason="unmatched_event")
    return quote
