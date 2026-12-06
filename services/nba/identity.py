"""Map basketball-reference keys to official NBA game ids.

A row maps only when the home team, the away team, and the league date agree.
Team names are not a join key. The UTC calendar date is not a join key.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import team_by_tricode
from services.nba.results import CompletedGame

_PREFIXES = {"001", "002", "004", "005"}
_POSTPONED = {"P", "Y", "POST", "POSTPONED"}


class IdentityRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    game_id: str | None = None
    detail: str = ""


class OfficialGame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_id: str
    game_code: str
    league_date: date
    utc_date: date | None
    home_id: str
    away_id: str
    home_tricode: str
    away_tricode: str
    home_team_id: str
    away_team_id: str
    status_code: str
    status_text: str
    postponed_status: str
    arena: str | None = None
    source: str


class OfficialParse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    games: list[OfficialGame] = Field(default_factory=list)
    rejections: list[IdentityRejection] = Field(default_factory=list)
    source: str | None = None
    retrieved_at: str | None = None


class IdentityLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_key: str
    bref_canonical_key: str
    official_game_id: str
    home_id: str
    away_id: str
    league_date: date
    utc_date: date | None
    status_code: str
    status_text: str
    postponed_status: str
    game_code: str
    source: str
    evidence: list[str]


class MappingReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    historical_games: int
    mapped: int
    unmapped: int
    ambiguous: int
    rejected_official_rows: int
    official_rows_read: int
    official_postponed_excluded: int
    field_agreement: int
    mapped_nonfinal: int
    utc_date_differs: int
    utc_join_would_differ: int
    unmapped_reasons: dict[str, int]
    source: str | None = None
    retrieved_at: str | None = None
    links: list[IdentityLink] = Field(default_factory=list)

    @property
    def field_precision(self) -> float | None:
        if self.mapped == 0:
            return None
        return self.field_agreement / self.mapped


def parse_official_schedule(document: object) -> OfficialParse:
    """Read a compact extract or the NBA mobile full-schedule document."""

    if not isinstance(document, dict):
        return OfficialParse(rejections=[IdentityRejection(reason="malformed_schedule", detail="document is not an object")])
    source = document.get("source") if isinstance(document.get("source"), str) else None
    retrieved = document.get("retrieved_at") if isinstance(document.get("retrieved_at"), str) else None
    if isinstance(document.get("lscd"), list):
        rows = list(_mobile_rows(document))
    elif isinstance(document.get("games"), list):
        rows = [row for row in document["games"] if isinstance(row, dict)]
    else:
        return OfficialParse(
            rejections=[IdentityRejection(reason="malformed_schedule", detail="games are missing")],
            source=source,
            retrieved_at=retrieved,
        )
    found: dict[str, OfficialGame] = {}
    rejections: list[IdentityRejection] = []
    for row in rows:
        game, rejection = _official_game(row, source or "")
        if rejection is not None:
            rejections.append(rejection)
            continue
        assert game is not None
        previous = found.get(game.game_id)
        if previous is None:
            found[game.game_id] = game
            continue
        if previous.model_dump() == game.model_dump():
            rejections.append(IdentityRejection(reason="duplicate_game", game_id=game.game_id))
            continue
        found.pop(game.game_id, None)
        rejections.append(IdentityRejection(reason="conflicting_game", game_id=game.game_id, detail="same game id, different identity"))
    games = sorted(found.values(), key=lambda item: (item.league_date, item.game_id))
    return OfficialParse(games=games, rejections=rejections, source=source, retrieved_at=retrieved)


def load_official_schedule(path: Path) -> OfficialParse:
    return parse_official_schedule(json.loads(path.read_text()))


def map_identities(historical: list[CompletedGame], parsed: OfficialParse) -> MappingReport:
    """Join on home id, away id, and league date. Ambiguous keys map nothing."""

    candidates = [game for game in parsed.games if not _is_postponed(game)]
    postponed = len(parsed.games) - len(candidates)
    grouped: dict[tuple[str, str, date], list[OfficialGame]] = {}
    for game in candidates:
        grouped.setdefault((game.home_id, game.away_id, game.league_date), []).append(game)
    by_utc: dict[tuple[str, str, date], list[OfficialGame]] = {}
    for game in candidates:
        if game.utc_date is not None:
            by_utc.setdefault((game.home_id, game.away_id, game.utc_date), []).append(game)
    coverage_start = min((game.league_date for game in candidates), default=None)
    coverage_end = max((game.league_date for game in candidates), default=None)
    links: list[IdentityLink] = []
    reasons: dict[str, int] = {}
    ambiguous = 0
    field_agreement = 0
    nonfinal = 0
    utc_differs = 0
    utc_would_differ = 0
    for game in historical:
        key = (game.home_id, game.away_id, game.league_date)
        options = grouped.get(key, [])
        if len(options) > 1:
            ambiguous += 1
            continue
        if len(options) == 0:
            reason = _unmapped_reason(game.league_date, coverage_start, coverage_end)
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        official = options[0]
        evidence = ["home_team", "away_team", "league_date", "game_code"]
        agrees = (
            official.home_id == game.home_id
            and official.away_id == game.away_id
            and official.league_date == game.league_date
            and official.game_code == _expected_code(game.league_date, official.away_tricode, official.home_tricode)
        )
        if not agrees:
            reasons["failed_field_check"] = reasons.get("failed_field_check", 0) + 1
            continue
        if official.utc_date is not None and official.utc_date != official.league_date:
            utc_differs += 1
            utc_options = by_utc.get((game.home_id, game.away_id, game.league_date), [])
            if official.game_id not in {item.game_id for item in utc_options}:
                utc_would_differ += 1
        if official.status_code != "3":
            nonfinal += 1
        field_agreement += 1
        links.append(
            IdentityLink(
                source_key=game.source_key,
                bref_canonical_key=game.canonical_key,
                official_game_id=official.game_id,
                home_id=game.home_id,
                away_id=game.away_id,
                league_date=game.league_date,
                utc_date=official.utc_date,
                status_code=official.status_code,
                status_text=official.status_text,
                postponed_status=official.postponed_status,
                game_code=official.game_code,
                source=official.source,
                evidence=evidence,
            )
        )
    unmapped = sum(reasons.values())
    return MappingReport(
        historical_games=len(historical),
        mapped=len(links),
        unmapped=unmapped,
        ambiguous=ambiguous,
        rejected_official_rows=len(parsed.rejections),
        official_rows_read=len(parsed.games) + len(parsed.rejections),
        official_postponed_excluded=postponed,
        field_agreement=field_agreement,
        mapped_nonfinal=nonfinal,
        utc_date_differs=utc_differs,
        utc_join_would_differ=utc_would_differ,
        unmapped_reasons=reasons,
        source=parsed.source,
        retrieved_at=parsed.retrieved_at,
        links=links,
    )


def _mobile_rows(document: dict[str, object]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for block in document.get("lscd") or []:
        if not isinstance(block, dict):
            continue
        month = block.get("mscd")
        games = month.get("g") if isinstance(month, dict) else None
        if not isinstance(games, list):
            continue
        for game in games:
            if isinstance(game, dict):
                home = game.get("h") if isinstance(game.get("h"), dict) else {}
                away = game.get("v") if isinstance(game.get("v"), dict) else {}
                rows.append(
                    {
                        "game_id": game.get("gid"),
                        "game_code": game.get("gcode"),
                        "league_date": game.get("gdte"),
                        "utc_date": game.get("gdtutc"),
                        "home_tricode": home.get("ta"),
                        "away_tricode": away.get("ta"),
                        "home_team_id": home.get("tid"),
                        "away_team_id": away.get("tid"),
                        "status_code": game.get("st"),
                        "status_text": game.get("stt"),
                        "postponed_status": game.get("ppdst"),
                        "arena": game.get("an"),
                    }
                )
    return rows


def _official_game(row: dict[str, object], source: str) -> tuple[OfficialGame | None, IdentityRejection | None]:
    game_id = row.get("game_id")
    if not isinstance(game_id, str) or len(game_id) != 10 or not game_id.isdigit() or game_id[:3] not in _PREFIXES:
        shown = game_id if isinstance(game_id, str) else None
        return None, IdentityRejection(reason="invalid_game_id", game_id=shown)
    home = _team(row.get("home_tricode"), row.get("home_team_id"))
    away = _team(row.get("away_tricode"), row.get("away_team_id"))
    if isinstance(home, IdentityRejection):
        home.game_id = game_id
        return None, home
    if isinstance(away, IdentityRejection):
        away.game_id = game_id
        return None, away
    if home[0] == away[0]:
        return None, IdentityRejection(reason="missing_team_identity", game_id=game_id, detail="home and away are the same team")
    league_date = _date(row.get("league_date"))
    if league_date is None:
        return None, IdentityRejection(reason="missing_league_date", game_id=game_id)
    code = row.get("game_code")
    expected = _expected_code(league_date, away[1], home[1])
    if not isinstance(code, str) or code != expected:
        return None, IdentityRejection(reason="conflicting_game_code", game_id=game_id, detail=expected)
    status_code = str(row.get("status_code") or "")
    status_text = row.get("status_text") if isinstance(row.get("status_text"), str) else ""
    postponed = row.get("postponed_status") if isinstance(row.get("postponed_status"), str) else ""
    arena = row.get("arena") if isinstance(row.get("arena"), str) and row.get("arena").strip() else None
    row_source = row.get("source") if isinstance(row.get("source"), str) and row.get("source") else source
    return OfficialGame(
        game_id=game_id,
        game_code=code,
        league_date=league_date,
        utc_date=_date(row.get("utc_date")),
        home_id=home[0],
        away_id=away[0],
        home_tricode=home[1],
        away_tricode=away[1],
        home_team_id=home[2],
        away_team_id=away[2],
        status_code=status_code,
        status_text=status_text,
        postponed_status=postponed,
        arena=arena,
        source=row_source,
    ), None


def _team(tricode: object, team_id: object) -> tuple[str, str, str] | IdentityRejection:
    if not isinstance(tricode, str) or not tricode.strip():
        return IdentityRejection(reason="missing_team_identity", detail="tricode is missing")
    team = team_by_tricode(tricode)
    if team is None:
        return IdentityRejection(reason="unknown_team", detail=tricode.strip())
    if isinstance(team_id, bool) or team_id is None:
        return IdentityRejection(reason="missing_team_identity", detail="official team id is missing")
    official_id = str(team_id).strip()
    if official_id != team.nba_team_id:
        return IdentityRejection(reason="team_id_mismatch", detail=f"{tricode} {official_id}")
    return team.team_id, team.tricode, team.nba_team_id


def _date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _expected_code(league_date: date, away_tricode: str, home_tricode: str) -> str:
    return f"{league_date:%Y%m%d}/{away_tricode}{home_tricode}"


def _is_postponed(game: OfficialGame) -> bool:
    if game.postponed_status.strip().upper() in _POSTPONED:
        return True
    return "postpon" in game.status_text.casefold()


def _unmapped_reason(league_date: date, start: date | None, end: date | None) -> str:
    if start is None or end is None or league_date < start or league_date > end:
        return "outside_official_coverage"
    return "team_date_not_listed"
