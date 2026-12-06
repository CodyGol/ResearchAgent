"""The official NBA injury report, fetched and parsed in pure Python. Never imported by a GET path.

The league publishes one PDF per 15-minute slot at a fixed URL:
``{HOST}/Injury-Report_{YYYY-MM-DD}_{HH}_{MM}{AM|PM}.pdf`` with the clock in ``America/New_York``, 12-hour and
zero-padded. A slot that has no report answers ``403 AccessDenied`` (XML), not 404.

The pipeline is four small steps, each testable alone:

1. ``candidate_slots`` / ``slot_url``: which URLs to probe, newest first.
2. ``download_pdf``: bytes, or a categorized error.
3. ``extract_fragments``: ``(x, y, text)`` words per page. pypdf's ``layout`` mode reverses the vertical order of
   this PDF, so words are placed by their own coordinates instead.
4. ``parse_pages``: columns come from the header row, game and team cells carry forward across rows and pages, and a
   wrapped reason is attached to the nearest player row.

Three team states stay distinct and are never inferred from absence: ``NOT YET SUBMITTED``
(``submitted=False``), submitted with no listed player (``submitted=True``, no player), and submitted with players.
A team missing from the report is simply not present.
"""

from __future__ import annotations

import io
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx
from pydantic import BaseModel, ConfigDict
from pypdf import PdfReader

from domain.nba_teams import NbaTeam, team_by_official_name
from services.nba.matchup_compute import LEAGUE_ZONE
from services.nba.matchup_stats import display_name

logger = logging.getLogger(__name__)

HOST = "https://ak-static.cms.nba.com/referee/injury"
SLOT_STEP_MINUTES = 15  # observed cadence: every :00, :15, :30 and :45
LOOKBACK = timedelta(hours=12)
REQUEST_TIMEOUT_SECONDS = 15.0
MAX_FETCH_ERRORS = 3  # stop probing after this many network failures instead of waiting out every slot

_LINE_TOLERANCE = 1.5  # points; words closer than this vertically share a line
_COLUMN_SLACK = 3.0  # data text starts about one point right of its header label
_REASON_REACH = 16.0  # a wrapped reason line sits at most 14 points from its player row; the next row is 22+ away
_NOT_SUBMITTED = "NOT YET SUBMITTED"
_TITLE = re.compile(r"Injury\s+Report:\s*(\d{2})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2})\s*(AM|PM)", re.IGNORECASE)
_FOOTER = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE)
_DATE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
_STATUSES = {
    "out": "Out",
    "doubtful": "Doubtful",
    "questionable": "Questionable",
    "probable": "Probable",
    "available": "Available",
}
#: The report abbreviates a name the team table spells out.
_TEAM_ALIASES = {"la clippers": "Los Angeles Clippers"}
_COLUMNS = ("date", "time", "matchup", "team", "player", "status", "reason")


class InvalidReport(ValueError):
    """The bytes are not a readable, complete injury report. Skip to an older slot."""


class ReportNotPublished(LookupError):
    """The slot has no report (HTTP 403 or 404)."""


class ReportFetchError(ConnectionError):
    """Retryable: timeout, network failure, rate limit or a server error."""


class NoReportAvailable(RuntimeError):
    """Fatal for this run: no probed slot held a valid report."""


class Fragment(BaseModel):
    model_config = ConfigDict(frozen=True)

    x: float
    y: float
    text: str


class InjuryRecord(BaseModel):
    """One player row, or one team-only row when a team has no listed player."""

    model_config = ConfigDict(frozen=True)

    game_date: date
    game_time: str
    matchup: str
    team: str
    team_id: str
    #: ``First Last``. ``None`` on a team-only row.
    player_name: str | None
    #: Out, Doubtful, Questionable, Probable or Available. Text that is none of these is kept as printed.
    status: str | None
    reason: str | None
    #: ``False`` only for ``NOT YET SUBMITTED``. ``True`` with no player means submitted with no listed injuries.
    submitted: bool
    #: When the league published the report (UTC). Not when it was fetched.
    report_time: datetime


class InjuryReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    report_time: datetime
    source_url: str
    pages: int
    records: list[InjuryRecord]


# --- 1. which URLs ----------------------------------------------------------------------------------


def candidate_slots(now: datetime) -> list[datetime]:
    """Newest-first Eastern slots from the current one back ``LOOKBACK``.

    Stepping happens on the UTC clock and each step is converted to Eastern, so day, month, year, AM/PM and
    daylight-saving rollovers cannot skip or repeat a slot (Eastern offsets are whole hours).
    """

    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    step = timedelta(minutes=SLOT_STEP_MINUTES)
    newest = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    newest -= timedelta(minutes=newest.minute % SLOT_STEP_MINUTES)
    return [(newest - step * index).astimezone(LEAGUE_ZONE) for index in range(LOOKBACK // step + 1)]


def slot_url(slot: datetime) -> str:
    """``.../Injury-Report_2026-12-06_05_00PM.pdf``. Built by hand because ``%p`` follows the machine's locale."""

    local = slot.astimezone(LEAGUE_ZONE)
    hour12 = local.hour % 12 or 12
    meridiem = "AM" if local.hour < 12 else "PM"
    return f"{HOST}/Injury-Report_{local:%Y-%m-%d}_{hour12:02d}_{local.minute:02d}{meridiem}.pdf"


# --- 2. download ------------------------------------------------------------------------------------


def download_pdf(client: httpx.Client, url: str) -> bytes:
    """The response body. A missing slot is ``ReportNotPublished``; network trouble is ``ReportFetchError``."""

    try:
        response = client.get(url)
    except httpx.TransportError as exc:  # timeouts, DNS, connection resets
        raise ReportFetchError(f"{type(exc).__name__} fetching {url}") from exc
    if response.status_code in (403, 404):
        raise ReportNotPublished(url)
    if response.status_code != 200:
        raise ReportFetchError(f"HTTP {response.status_code} fetching {url}")
    return response.content


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


# --- 3. extraction ----------------------------------------------------------------------------------


def extract_fragments(data: bytes) -> list[list[Fragment]]:
    """Words with coordinates, one list per page. HTTP 200 is not proof of a PDF, so the magic bytes come first."""

    if not is_pdf(data):
        raise InvalidReport("response is not a PDF (missing %PDF- header)")
    pages: list[list[Fragment]] = []
    try:
        for page in PdfReader(io.BytesIO(data)).pages:
            found: list[Fragment] = []

            def visit(text, cm, tm, font_dict, font_size, found=found):  # noqa: ANN001 - pypdf callback signature
                if text.strip():
                    found.append(
                        Fragment(
                            x=round(tm[4] * cm[0] + tm[5] * cm[2] + cm[4], 1),
                            y=round(tm[4] * cm[1] + tm[5] * cm[3] + cm[5], 1),
                            text=text.strip(),
                        )
                    )

            page.extract_text(visitor_text=visit)
            pages.append(found)
    except Exception as exc:  # noqa: BLE001 - third-party boundary: pypdf raises many types on malformed input
        raise InvalidReport(f"PDF could not be read ({type(exc).__name__})") from exc
    if not any(pages):
        raise InvalidReport("PDF has no extractable text")
    return pages


# --- 4. parsing -------------------------------------------------------------------------------------


@dataclass
class _Row:
    page: int
    y: float
    cells: dict[str, list[Fragment]]


def parse_pages(pages: list[list[Fragment]]) -> tuple[datetime, list[InjuryRecord]]:
    """Records plus the report's own header time as a naive Eastern wall clock (see ``parse_report``)."""

    lines = [_lines(fragments) for fragments in pages]
    header_time = _header_time(lines)
    _check_footers(lines)
    edges = _column_edges(lines)

    rows: list[_Row] = []
    for number, page_lines in enumerate(lines, start=1):
        for line in page_lines:
            text = " ".join(fragment.text for fragment in line)
            if _TITLE.search(text) or _FOOTER.search(text) or _is_header(line):
                continue
            cells: dict[str, list[Fragment]] = defaultdict(list)
            for fragment in line:
                cells[_column(fragment.x, edges)].append(fragment)
            rows.append(_Row(number, line[0].y, dict(cells)))

    anchors = [row for row in rows if any(name != "reason" for name in row.cells)]
    reasons: dict[int, list[_Row]] = defaultdict(list)
    for row in rows:
        if "reason" in row.cells and len(row.cells) == 1:
            reasons[_nearest(row, anchors)].append(row)

    records: list[InjuryRecord] = []
    report_time = header_time.replace(tzinfo=LEAGUE_ZONE).astimezone(timezone.utc)
    context: dict[str, str] = {}
    for index, anchor in enumerate(anchors):
        for name in ("date", "time", "matchup", "team"):
            if name in anchor.cells:
                context[name] = _words(anchor.cells[name])
        if not {"date", "time", "matchup", "team"} <= context.keys():
            raise InvalidReport("a row appeared before its game date, time, matchup and team were known")
        reason_rows = sorted([anchor, *reasons[index]], key=lambda row: (row.page, -row.y))
        reason = _words([f for row in reason_rows for f in row.cells.get("reason", [])]) or None
        team = _resolve_team(context["team"])
        common = {
            "game_date": _game_date(context["date"]),
            "game_time": context["time"],
            "matchup": context["matchup"],
            "team": context["team"],
            "team_id": team.team_id,
            "report_time": report_time,
        }
        if "player" in anchor.cells:
            status_text = _words(anchor.cells.get("status", []))
            if not status_text:
                raise InvalidReport(f"player row without a status on page {anchor.page}")
            records.append(
                InjuryRecord(
                    **common,
                    player_name=display_name(_words(anchor.cells["player"])),
                    status=_STATUSES.get(status_text.lower(), status_text),
                    reason=reason,
                    submitted=True,
                )
            )
        elif reason is not None and reason.upper() == _NOT_SUBMITTED:
            records.append(
                InjuryRecord(**common, player_name=None, status=None, reason=reason, submitted=False)
            )
        elif reason is None and "status" not in anchor.cells:
            records.append(InjuryRecord(**common, player_name=None, status=None, reason=None, submitted=True))
        else:
            raise InvalidReport(f"unrecognized team-only row on page {anchor.page}: {reason!r}")
    if not records:
        raise InvalidReport("the report has a header but no team rows")
    return header_time, records


def parse_report(data: bytes, *, slot: datetime | None = None, source_url: str = "") -> InjuryReport:
    """Bytes to a validated report.

    With ``slot`` the report's own header time must equal the slot's wall clock; a mismatch means the file is not
    the report the URL claims. The wall clocks are compared (not UTC) because an Eastern wall time repeats during
    the autumn change. ``report_time`` comes from ``slot`` when given, which carries the correct offset.
    """

    pages = extract_fragments(data)
    header_time, records = parse_pages(pages)
    if slot is None:
        report_time = header_time.replace(tzinfo=LEAGUE_ZONE).astimezone(timezone.utc)
    else:
        local = slot.astimezone(LEAGUE_ZONE)
        if local.replace(tzinfo=None) != header_time:
            raise InvalidReport(f"header says {header_time:%Y-%m-%d %H:%M} but the slot is {local:%Y-%m-%d %H:%M}")
        report_time = local.astimezone(timezone.utc)
        records = [record.model_copy(update={"report_time": report_time}) for record in records]
    return InjuryReport(report_time=report_time, source_url=source_url, pages=len(pages), records=records)


def _lines(fragments: list[Fragment]) -> list[list[Fragment]]:
    """Top-to-bottom lines (PDF y grows upward), each left-to-right."""

    lines: list[list[Fragment]] = []
    for fragment in sorted(fragments, key=lambda item: -item.y):
        if lines and lines[-1][0].y - fragment.y <= _LINE_TOLERANCE:
            lines[-1].append(fragment)
        else:
            lines.append([fragment])
    return [sorted(line, key=lambda item: item.x) for line in lines]


def _header_time(lines: list[list[list[Fragment]]]) -> datetime:
    found: set[datetime] = set()
    for page_lines in lines:
        matches = [m for line in page_lines if (m := _TITLE.search(" ".join(f.text for f in line)))]
        if len(matches) != 1:
            raise InvalidReport("a page has no 'Injury Report: <date> <time>' title")
        month, day, year, hour, minute, meridiem = matches[0].groups()
        clock = int(hour) % 12 + (12 if meridiem.upper() == "PM" else 0)
        found.add(datetime(2000 + int(year), int(month), int(day), clock, int(minute)))
    if len(found) != 1:
        raise InvalidReport("pages disagree on the report time")
    return found.pop()


def _check_footers(lines: list[list[list[Fragment]]]) -> None:
    """Every page says ``Page N of M`` and all M pages are present, so a truncated file is rejected."""

    for number, page_lines in enumerate(lines, start=1):
        matches = [m for line in page_lines if (m := _FOOTER.search(" ".join(f.text for f in line)))]
        if len(matches) != 1 or (int(matches[0].group(1)), int(matches[0].group(2))) != (number, len(lines)):
            raise InvalidReport(f"page {number} of {len(lines)} has a missing or inconsistent 'Page N of M' footer")


def _is_header(line: list[Fragment]) -> bool:
    words = {fragment.text for fragment in line}
    return {"Matchup", "Team", "Reason"} <= words


def _column_edges(lines: list[list[list[Fragment]]]) -> list[float]:
    """Left edge of each column, read from the header row."""

    for page_lines in lines:
        for line in page_lines:
            if not _is_header(line):
                continue
            games = [fragment.x for fragment in line if fragment.text == "Game"]
            named = {fragment.text: fragment.x for fragment in line}
            if len(games) == 2 and {"Matchup", "Team", "Player", "Current", "Reason"} <= named.keys():
                edges = [min(games), max(games), named["Matchup"], named["Team"], named["Player"], named["Current"], named["Reason"]]
                if edges == sorted(edges):
                    return edges
    raise InvalidReport("column header row not found")


def _column(x: float, edges: list[float]) -> str:
    chosen = 0
    for index, edge in enumerate(edges):
        if x >= edge - _COLUMN_SLACK:
            chosen = index
    return _COLUMNS[chosen]


def _nearest(row: _Row, anchors: list[_Row]) -> int:
    """Index of the player row a wrapped reason line belongs to.

    Normally the closest row on the same page. A row can break across a page: its last reason line then sits at
    the top of the next page, above that page's first row and out of its reach, and belongs to the previous
    page's last row.
    """

    same_page = [(abs(anchor.y - row.y), index) for index, anchor in enumerate(anchors) if anchor.page == row.page]
    if same_page and min(same_page)[0] <= _REASON_REACH:
        return min(same_page)[1]
    above_first_row = all(anchor.y < row.y for anchor in anchors if anchor.page == row.page)
    earlier = [index for index, anchor in enumerate(anchors) if anchor.page == row.page - 1]
    if above_first_row and earlier:
        return earlier[-1]
    raise InvalidReport(f"reason text on page {row.page} has no player row within reach")


def _words(fragments: list[Fragment]) -> str:
    """Join words with spaces, except after a hyphen that ends a longer word (``Two-`` ``Way``), which closes up.

    A lone ``-`` is a separator (``Injury/Illness - Left Knee``) and keeps its spaces.
    """

    out = ""
    previous = ""
    for fragment in fragments:
        if out:
            closes_up = len(previous) > 1 and previous.endswith("-") and fragment.text[:1].isalpha()
            out += fragment.text if closes_up else f" {fragment.text}"
        else:
            out = fragment.text
        previous = fragment.text
    return out.strip()


def _game_date(text: str) -> date:
    match = _DATE.fullmatch(text.strip())
    if match is None:
        raise InvalidReport(f"unrecognized game date {text!r}")
    month, day, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise InvalidReport(f"invalid game date {text!r}") from exc


def _resolve_team(name: str) -> NbaTeam:
    folded = " ".join(name.casefold().split())
    team = team_by_official_name(_TEAM_ALIASES.get(folded, name))
    if team is None:
        raise InvalidReport(f"unknown team {name!r}")
    return team


# --- discovery --------------------------------------------------------------------------------------


def discover_latest(now: datetime, client: httpx.Client) -> InjuryReport:
    """The newest valid report within ``LOOKBACK``, with its own ``report_time``.

    An older report is returned only with its true time and a warning, never relabeled. When nothing is valid:
    network failures raise ``ReportFetchError`` (retry later); otherwise ``NoReportAvailable``.
    """

    fetch_errors: list[str] = []
    invalid: list[str] = []
    slots = candidate_slots(now)
    probed: set[str] = set()
    for slot in slots:
        url = slot_url(slot)
        if url in probed:  # the repeated autumn hour names the same wall clock twice
            continue
        probed.add(url)
        try:
            data = download_pdf(client, url)
        except ReportNotPublished:
            continue
        except ReportFetchError as exc:
            logger.warning("injury report slot %s unreachable: %s", slot.isoformat(), exc)
            fetch_errors.append(str(exc))
            if len(fetch_errors) >= MAX_FETCH_ERRORS:
                raise ReportFetchError(f"stopped after {len(fetch_errors)} network failures: {fetch_errors[-1]}") from exc
            continue
        try:
            report = parse_report(data, slot=slot, source_url=url)
        except InvalidReport as exc:
            logger.warning("injury report %s is not valid: %s", url, exc)
            invalid.append(f"{slot:%Y-%m-%d %H:%M}: {exc}")
            continue
        if slot != slots[0]:
            logger.warning("newest injury slot had no valid report; using the one published %s", report.report_time.isoformat())
        return report
    if fetch_errors:
        raise ReportFetchError(f"no valid report; {len(fetch_errors)} network failures, last: {fetch_errors[-1]}")
    detail = f" ({len(invalid)} published but invalid, newest: {invalid[0]})" if invalid else ""
    raise NoReportAvailable(f"no valid injury report in the last {LOOKBACK.total_seconds() / 3600:g} hours{detail}")


def records_to_rows(records: list[InjuryRecord]) -> list[dict[str, object]]:
    """The row shape ``matchup_stats.injury_payload`` reads. Its handling of the three team states is unchanged."""

    return [
        {
            "Game Date": record.game_date.strftime("%m/%d/%Y"),
            "Game Time": record.game_time,
            "Matchup": record.matchup,
            "Team": _resolve_team(record.team).official_name,
            "Player Name": record.player_name or "",
            "Current Status": record.status or "",
            "Reason": record.reason or "",
        }
        for record in records
    ]
