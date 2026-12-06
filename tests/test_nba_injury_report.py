"""Official NBA injury report: slot discovery, download, extraction, parsing. Frozen fixtures only, zero live calls.

``tests/fixtures/nba/injury_report`` holds three real reports captured read-only from the league's static host.
Cases the real reports do not show (a team that submitted with no listed player, an unknown status, a truncated
file) use PDFs built from raw bytes by ``build_pdf`` below, so no PDF-writing dependency is needed.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from services.nba import injury_report as ir
from services.nba.injury_report import (
    InvalidReport,
    NoReportAvailable,
    ReportFetchError,
    ReportNotPublished,
    candidate_slots,
    discover_latest,
    download_pdf,
    extract_fragments,
    is_pdf,
    parse_report,
    records_to_rows,
    slot_url,
)
from services.nba.matchup_stats import injury_payload

ET = ZoneInfo("America/New_York")
FIXTURES = Path(__file__).parent / "fixtures" / "nba" / "injury_report"
LATEST = (FIXTURES / "Injury-Report_2026-12-06_04_00AM.pdf").read_bytes()  # 5 pages, 8 teams not yet submitted
SPLIT = (FIXTURES / "Injury-Report_2026-12-05_06_00PM.pdf").read_bytes()  # a player row breaks across pages 2 and 3
ALL_IN = (FIXTURES / "Injury-Report_2026-12-05_08_00PM.pdf").read_bytes()  # 6 pages, every team submitted
LATEST_SLOT = datetime(2026, 12, 6, 4, 0, tzinfo=ET)


def et(*args: int) -> datetime:
    return datetime(*args, tzinfo=ET)


def utc(moment: datetime) -> datetime:
    """Datetimes that share a tzinfo subtract by wall clock, so compare instants in UTC."""

    return moment.astimezone(timezone.utc)


# --- a PDF built from raw bytes ---------------------------------------------------------------------

#: Column left edges taken from the real report.
X = {"date": 24.1, "time": 120.6, "matchup": 201.0, "team": 265.2, "player": 426.0, "status": 586.7, "reason": 667.1}


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[list[tuple[float, float, str]]]) -> bytes:
    """Each page is ``(x, y, word)`` triples in PDF coordinates (y grows upward)."""

    objects: list[bytes] = []
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for index, words in enumerate(pages):
        stream = "".join(
            f"BT /F1 8 Tf 1 0 0 1 {x} {y} Tm ({_escape(text)}) Tj ET\n" for x, y, text in words
        ).encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {5 + 2 * index} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def line(y: float, **cells: str) -> list[tuple[float, float, str]]:
    """One text line: each cell's words are laid out left to right from the column edge."""

    words: list[tuple[float, float, str]] = []
    for column, text in cells.items():
        x = X[column]
        for word in text.split():
            words.append((x, y, word))
            x += 5.0 * len(word) + 3.0
    return words


def page(number: int, total: int, *lines: list[tuple[float, float, str]], title: str = "12/06/26 04:00 AM", header: bool = False):
    words = [(289.0, 533.3, "Injury"), (356.0, 533.3, "Report:")]
    x = 438.0
    for part in title.split():
        words.append((x, 533.3, part))
        x += 55.0
    if header:
        words += [
            (23.1, 480.1, "Game"), (53.0, 480.1, "Date"), (119.6, 480.1, "Game"), (149.4, 480.1, "Time"),
            (200.0, 480.1, "Matchup"), (264.2, 480.1, "Team"), (425.0, 480.1, "Player"), (456.9, 480.1, "Name"),
            (585.7, 480.1, "Current"), (624.1, 480.1, "Status"), (666.1, 480.1, "Reason"),
        ]  # fmt: skip
    for body in lines:
        words += body
    words += [(398.5, 49.9, "Page"), (420.4, 49.9, str(number)), (427.8, 49.9, "of"), (438.3, 49.9, str(total))]
    return words


GAME = {"date": "12/06/2026", "time": "07:00 (ET)", "matchup": "BOS@ATL"}


def synthetic(*body: list[tuple[float, float, str]], title: str = "12/06/26 04:00 AM") -> bytes:
    return build_pdf([page(1, 1, *body, title=title, header=True)])


# --- 1. which URLs ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slot", "name"),
    [
        (et(2026, 12, 6, 17, 0), "2026-12-06_05_00PM"),
        (et(2026, 12, 6, 12, 30), "2026-12-06_12_30PM"),
        (et(2026, 12, 6, 0, 0), "2026-12-06_12_00AM"),
        (et(2026, 12, 6, 12, 0), "2026-12-06_12_00PM"),
        (et(2026, 12, 6, 1, 15), "2026-12-06_01_15AM"),
        (et(2026, 12, 6, 23, 45), "2026-12-06_11_45PM"),
        (et(2026, 12, 6, 9, 5), "2026-12-06_09_05AM"),
    ],
)
def test_slot_url_is_zero_padded_twelve_hour_eastern(slot: datetime, name: str) -> None:
    assert slot_url(slot) == f"{ir.HOST}/Injury-Report_{name}.pdf"


def test_slot_url_converts_any_timezone_to_eastern() -> None:
    assert slot_url(datetime(2026, 12, 6, 22, 0, tzinfo=timezone.utc)).endswith("2026-12-06_05_00PM.pdf")
    assert slot_url(datetime(2026, 7, 6, 21, 0, tzinfo=timezone.utc)).endswith("2026-07-06_05_00PM.pdf")  # EDT


def test_slot_url_ignores_the_machine_locale_and_timezone() -> None:
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Tokyo"
    time.tzset()
    try:
        assert slot_url(et(2026, 12, 6, 17, 0)).endswith("2026-12-06_05_00PM.pdf")
        assert candidate_slots(datetime(2026, 12, 6, 9, 7, tzinfo=timezone.utc))[0] == LATEST_SLOT
    finally:
        if previous is None:
            os.environ.pop("TZ")
        else:
            os.environ["TZ"] = previous
        time.tzset()


def test_candidate_slots_start_at_the_current_quarter_hour_and_walk_back_twelve_hours() -> None:
    slots = candidate_slots(datetime(2026, 12, 6, 9, 7, 41, tzinfo=timezone.utc))  # 04:07 Eastern
    assert slots[0] == et(2026, 12, 6, 4, 0)
    assert slots[1] == et(2026, 12, 6, 3, 45)
    assert len(slots) == 49 and slots[-1] == et(2026, 12, 5, 16, 0)
    assert all(utc(a) - utc(b) == timedelta(minutes=15) for a, b in zip(slots, slots[1:], strict=False))
    assert all(slot.tzinfo is not None and slot.utcoffset() == timedelta(hours=-5) for slot in slots)


def test_candidate_slots_cross_midnight_month_and_year() -> None:
    names = [slot_url(slot).rsplit("Report_", 1)[1] for slot in candidate_slots(et(2027, 1, 1, 0, 10))]
    assert names[:3] == ["2027-01-01_12_00AM.pdf", "2026-12-31_11_45PM.pdf", "2026-12-31_11_30PM.pdf"]
    month = [slot_url(slot).rsplit("Report_", 1)[1] for slot in candidate_slots(et(2027, 3, 1, 0, 5))]
    assert month[:2] == ["2027-03-01_12_00AM.pdf", "2027-02-28_11_45PM.pdf"]  # 2027 is not a leap year


def test_candidate_slots_cross_noon() -> None:
    names = [slot_url(slot).rsplit("Report_", 1)[1] for slot in candidate_slots(et(2026, 12, 6, 12, 20))]
    assert names[:4] == ["2026-12-06_12_15PM.pdf", "2026-12-06_12_00PM.pdf", "2026-12-06_11_45AM.pdf", "2026-12-06_11_30AM.pdf"]


def test_candidate_slots_across_the_spring_change_skip_the_hour_that_does_not_exist() -> None:
    slots = candidate_slots(et(2027, 3, 14, 4, 0))  # 02:00-03:00 never happens on this Eastern day
    hours = [slot.hour for slot in slots if slot.date() == date(2027, 3, 14)]
    assert 2 not in hours and hours[0] == 4
    assert all(utc(a) - utc(b) == timedelta(minutes=15) for a, b in zip(slots, slots[1:], strict=False))
    assert utc(slots[-1]) == utc(slots[0]) - timedelta(hours=12)


def test_candidate_slots_require_an_aware_clock() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        candidate_slots(datetime(2026, 12, 6, 4, 0))


# --- 2. download ------------------------------------------------------------------------------------


def client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("status", [403, 404])
def test_a_missing_slot_is_not_published(status: int) -> None:
    client = client_for(lambda request: httpx.Response(status, text="<Error><Code>AccessDenied</Code></Error>"))
    with pytest.raises(ReportNotPublished):
        download_pdf(client, "https://x/report.pdf")


@pytest.mark.parametrize("status", [429, 500, 503])
def test_rate_limits_and_server_errors_are_retryable(status: int) -> None:
    with pytest.raises(ReportFetchError, match=str(status)):
        download_pdf(client_for(lambda request: httpx.Response(status)), "https://x/report.pdf")


def test_timeouts_are_retryable() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(ReportFetchError, match="ReadTimeout"):
        download_pdf(client_for(slow), "https://x/report.pdf")


def test_a_200_is_returned_as_bytes_without_being_trusted() -> None:
    body = b"<html>maintenance</html>"
    assert download_pdf(client_for(lambda request: httpx.Response(200, content=body)), "https://x/r.pdf") == body
    assert not is_pdf(body) and is_pdf(LATEST)


# --- 3. extraction ----------------------------------------------------------------------------------


def test_extraction_rejects_a_non_pdf_body() -> None:
    with pytest.raises(InvalidReport, match="not a PDF"):
        extract_fragments(b"<html>Injury Report</html>")


def test_extraction_rejects_a_truncated_pdf() -> None:
    with pytest.raises(InvalidReport, match="PDF could not be read|no extractable text"):
        extract_fragments(LATEST[:1500])


def test_extraction_rejects_a_pdf_with_no_text() -> None:
    with pytest.raises(InvalidReport, match="no extractable text"):
        extract_fragments(build_pdf([[]]))


def test_extraction_returns_words_with_coordinates_per_page() -> None:
    pages = extract_fragments(LATEST)
    assert len(pages) == 5
    first = [fragment for fragment in pages[0] if fragment.text == "Murray,"]
    assert len(first) == 1 and 420 < first[0].x < 430 and first[0].y > 400


# --- 4. parsing the real reports --------------------------------------------------------------------


def test_the_latest_real_report_parses_in_full() -> None:
    report = parse_report(LATEST, slot=LATEST_SLOT)
    assert report.report_time == datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)
    assert report.pages == 5 and len(report.records) == 73
    assert len({record.team_id for record in report.records}) == 22
    assert {record.status for record in report.records if record.status} == {
        "Out", "Questionable", "Probable", "Available"
    }  # fmt: skip


def test_players_are_first_last_with_the_reason_joined_across_wrapped_lines() -> None:
    players = {record.player_name: record for record in parse_report(LATEST).records if record.player_name}
    assert players["Jaren Jackson Jr."].reason == "Injury/Illness - Right MCL Tear"
    assert players["DaRon Holmes II"].team == "Denver Nuggets"
    murray = players["Dejounte Murray"]  # a reason wrapped above and below its row
    assert (murray.status, murray.reason) == ("Questionable", "Return to Competition Reconditioning")
    assert players["Jamir Watkins"].reason == "Injury/Illness - Left ACL Repair / Surgery"
    assert players["Quadir Copeland"].reason == "G League - Two-Way"  # a hyphen at a line break closes up
    assert players["Yanic Konan Niederhauser"].reason == "Injury/Illness - Right Toe Injury Management"


def test_game_and_team_cells_carry_forward_across_rows_and_pages() -> None:
    records = {record.player_name: record for record in parse_report(LATEST).records if record.player_name}
    utah = records["Lauri Markkanen"]  # page 2, continuing the Utah block from page 1
    assert (utah.team, utah.matchup, utah.game_time, utah.game_date) == ("Utah Jazz", "MIL@UTA", "05:00 (ET)", date(2026, 12, 6))
    wizards = records["Jamir Watkins"]  # page 3, the Wizards block began on page 2
    assert (wizards.team, wizards.matchup, wizards.game_time) == ("Washington Wizards", "WAS@NYK", "06:00 (ET)")
    assert records["Josh Dix"].matchup == "LAL@OKC"  # the OKC block begins on page 4


def test_a_player_row_that_breaks_across_a_page_keeps_its_whole_reason() -> None:
    nelson = next(r for r in parse_report(SPLIT).records if r.player_name == "Izaiyah Nelson")
    assert nelson.reason == "Injury/Illness - Left Ankle Injury Recovery"  # "Recovery" is printed at the top of page 3


def test_not_yet_submitted_is_its_own_state() -> None:
    records = parse_report(LATEST).records
    waiting = [record for record in records if not record.submitted]
    assert {record.team for record in waiting} == {
        "Miami Heat", "Indiana Pacers", "Charlotte Hornets", "Toronto Raptors",
        "Brooklyn Nets", "Chicago Bulls", "Golden State Warriors", "New Orleans Pelicans",
    }  # fmt: skip
    assert all(r.player_name is None and r.status is None and r.reason == "NOT YET SUBMITTED" for r in waiting)
    assert all(r.game_date == date(2026, 12, 7) for r in waiting)
    assert all(record.submitted for record in records if record.player_name)


def test_a_report_where_every_team_submitted_has_no_waiting_rows() -> None:
    report = parse_report(ALL_IN)
    assert report.pages == 6 and len(report.records) == 83 and all(record.submitted for record in report.records)


def test_the_header_time_must_match_the_slot_it_was_served_under() -> None:
    with pytest.raises(InvalidReport, match="header says 2026-12-06 04:00 but the slot is 2026-12-06 04:15"):
        parse_report(LATEST, slot=et(2026, 12, 6, 4, 15))


def test_without_a_slot_the_report_time_is_the_header_time() -> None:
    assert parse_report(SPLIT).report_time == datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)  # 06:00 PM Eastern


def test_a_slot_in_the_repeated_autumn_hour_is_accepted() -> None:
    pdf = synthetic(line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Out", reason="Illness"), title="11/01/26 01:30 AM")
    second_pass = datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=1)  # 01:30 EST, the second 01:30 of the day
    report = parse_report(pdf, slot=second_pass)
    assert report.report_time == datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)
    assert all(record.report_time == report.report_time for record in report.records)


def test_every_team_name_in_the_real_reports_resolves_including_la_clippers() -> None:
    names = {record.team: record.team_id for pdf in (LATEST, SPLIT, ALL_IN) for record in parse_report(pdf).records}
    assert names["LA Clippers"] == "lac" and names["Los Angeles Lakers"] == "lal"
    assert len(set(names.values())) == len(names) >= 22


# --- parsing cases the real reports do not show -----------------------------------------------------


def test_a_team_that_submitted_with_no_listed_player_is_submitted_not_unknown() -> None:
    records = parse_report(synthetic(line(452.1, **GAME, team="Boston Celtics"))).records
    assert [(r.team, r.player_name, r.reason, r.submitted) for r in records] == [("Boston Celtics", None, None, True)]


def test_the_three_team_states_stay_distinct_through_the_payload() -> None:
    body = [
        line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Out", reason="Injury/Illness - Illness"),
        line(430.0, team="Atlanta Hawks"),  # submitted, no listed player
        line(408.0, date="12/07/2026", time="07:30 (ET)", matchup="NYK@MIA", team="New York Knicks", reason="NOT YET SUBMITTED"),
    ]
    records = parse_report(synthetic(*body)).records
    payload = injury_payload("2026-12-06T09:00:00Z", records_to_rows(records))
    assert payload.teams["bos"].submitted and [p.player_name for p in payload.teams["bos"].players] == ["Jayson Tatum"]
    assert payload.teams["atl"].submitted and payload.teams["atl"].players == []  # healthy is not inferred; it is "none listed"
    assert not payload.teams["nyk"].submitted and payload.teams["nyk"].players == []
    assert "mia" not in payload.teams  # a team absent from the report is not present, so it stays unknown


def test_a_three_line_reason_and_a_second_game_with_no_time_cell() -> None:
    body = [
        line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Questionable", reason="Hyperextension"),
        line(466.1, reason="Injury/Illness - Left Knee"),  # lines sit at +14, 0 and -14 around the player row
        line(438.1, reason="Return to Competition"),
        line(400.0, matchup="DAL@PHX", team="Dallas Mavericks", player="Doncic, Luka", status="Out", reason="Rest"),
    ]
    records = parse_report(synthetic(*body)).records
    assert records[0].reason == "Injury/Illness - Left Knee Hyperextension Return to Competition"
    assert (records[1].matchup, records[1].game_time, records[1].game_date) == ("DAL@PHX", "07:00 (ET)", date(2026, 12, 6))


def test_an_unrecognized_status_is_preserved_as_printed() -> None:
    body = line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Day-To-Day", reason="Illness")
    record = parse_report(synthetic(body)).records[0]
    assert record.status == "Day-To-Day"
    assert records_to_rows([record])[0]["Current Status"] == "Day-To-Day"


def test_status_text_is_normalized_regardless_of_case() -> None:
    body = [
        line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="OUT", reason="A"),
        line(430.0, team="Boston Celtics", player="Brown, Jaylen", status="probable", reason="B"),
        line(408.0, team="Boston Celtics", player="White, Derrick", status="Doubtful", reason="C"),
    ]
    assert [r.status for r in parse_report(synthetic(*body)).records] == ["Out", "Probable", "Doubtful"]


def test_a_truncated_report_is_rejected_by_its_page_footer() -> None:
    pdf = build_pdf([page(1, 2, line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Out", reason="A"), header=True)])
    with pytest.raises(InvalidReport, match="page 1 of 1"):
        parse_report(pdf)


def test_a_report_with_no_column_header_is_rejected() -> None:
    pdf = build_pdf([page(1, 1, line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Out", reason="A"))])
    with pytest.raises(InvalidReport, match="column header"):
        parse_report(pdf)


def test_a_report_with_no_rows_is_rejected() -> None:
    with pytest.raises(InvalidReport, match="no team rows"):
        parse_report(synthetic())


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (line(452.1, **GAME, team="Springfield Isotopes", player="Simpson, Homer", status="Out"), "unknown team"),
        (line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", reason="Illness"), "without a status"),
        (line(452.1, **GAME, team="Boston Celtics", reason="Some new notice"), "unrecognized team-only row"),
        (line(452.1, team="Boston Celtics", player="Tatum, Jayson", status="Out"), "before its game"),
        (line(452.1, **{**GAME, "date": "6 Dec"}, team="Boston Celtics", player="Tatum, Jayson", status="Out"), "game date"),
    ],
)
def test_layout_drift_fails_loudly_instead_of_guessing(body: list[tuple[float, float, str]], message: str) -> None:
    with pytest.raises(InvalidReport, match=message):
        parse_report(synthetic(body))


def test_a_reason_far_from_every_row_is_rejected() -> None:
    body = [line(452.1, **GAME, team="Boston Celtics", player="Tatum, Jayson", status="Out"), line(200.0, reason="Orphan")]
    with pytest.raises(InvalidReport, match="no player row within reach"):
        parse_report(synthetic(*body))


# --- discovery --------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 6, 9, 20, tzinfo=timezone.utc)  # 04:20 Eastern, so the newest slot is 04:15


def names_of(requests: list[httpx.Request]) -> list[str]:
    return [request.url.path.rsplit("Report_", 1)[1] for request in requests]


def serving(files: dict[str, bytes | int], seen: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        body = files.get(request.url.path.rsplit("Report_", 1)[1], 403)
        if isinstance(body, int):
            return httpx.Response(body, text="<Error><Code>AccessDenied</Code></Error>")
        return httpx.Response(200, content=body, headers={"content-type": "application/pdf"})

    return client_for(handler)


def test_the_newest_published_slot_wins_and_probing_stops() -> None:
    seen: list[httpx.Request] = []
    report = discover_latest(datetime(2026, 12, 6, 9, 7, tzinfo=timezone.utc), serving({"2026-12-06_04_00AM.pdf": LATEST}, seen))
    assert names_of(seen) == ["2026-12-06_04_00AM.pdf"]
    assert report.report_time == datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)
    assert report.source_url.endswith("Injury-Report_2026-12-06_04_00AM.pdf")


def test_an_older_report_keeps_its_own_time_and_is_never_relabeled(caplog: pytest.LogCaptureFixture) -> None:
    seen: list[httpx.Request] = []
    with caplog.at_level(logging.WARNING):
        report = discover_latest(NOW, serving({"2026-12-06_04_00AM.pdf": LATEST}, seen))
    assert names_of(seen) == ["2026-12-06_04_15AM.pdf", "2026-12-06_04_00AM.pdf"]
    assert report.report_time == datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc) != NOW
    assert "newest injury slot had no valid report" in caplog.text


def test_a_404_and_a_403_both_mean_not_published() -> None:
    report = discover_latest(NOW, serving({"2026-12-06_04_15AM.pdf": 404, "2026-12-06_04_00AM.pdf": LATEST}))
    assert report.report_time.hour == 9


def test_a_200_that_is_not_a_pdf_is_skipped_for_an_older_slot() -> None:
    files = {"2026-12-06_04_15AM.pdf": b"<html>Service unavailable</html>", "2026-12-06_04_00AM.pdf": LATEST}
    assert discover_latest(NOW, serving(files)).report_time.minute == 0


def test_a_truncated_pdf_and_a_pdf_for_another_slot_are_skipped() -> None:
    files = {"2026-12-06_04_15AM.pdf": LATEST[:2000], "2026-12-06_04_00AM.pdf": LATEST}
    assert discover_latest(NOW, serving(files)).report_time.minute == 0
    mislabeled = {"2026-12-06_04_15AM.pdf": LATEST, "2026-12-06_04_00AM.pdf": LATEST}  # 04:00 content under the 04:15 name
    assert discover_latest(NOW, serving(mislabeled)).source_url.endswith("04_00AM.pdf")


def test_one_network_failure_falls_back_to_an_older_report() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("Report_", 1)[1]
        calls.append(name)
        if name == "2026-12-06_04_15AM.pdf":
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, content=LATEST) if name == "2026-12-06_04_00AM.pdf" else httpx.Response(403)

    assert discover_latest(NOW, client_for(handler)).report_time.minute == 0
    assert calls == ["2026-12-06_04_15AM.pdf", "2026-12-06_04_00AM.pdf"]


def test_repeated_network_failures_stop_early_and_are_retryable() -> None:
    seen: list[httpx.Request] = []

    def down(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        raise httpx.ConnectError("unreachable", request=request)

    with pytest.raises(ReportFetchError, match="stopped after 3 network failures"):
        discover_latest(NOW, client_for(down))
    assert len(seen) == ir.MAX_FETCH_ERRORS


def test_nothing_published_in_twelve_hours_is_a_fatal_no_report() -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(NoReportAvailable, match="no valid injury report in the last 12 hours$"):
        discover_latest(NOW, serving({}, seen))
    assert len(seen) == 49 and len(set(names_of(seen))) == 49


def test_published_but_invalid_reports_are_reported_as_such() -> None:
    junk = {f"2026-12-06_04_{m}AM.pdf": b"nope" for m in ("15", "00")}
    with pytest.raises(NoReportAvailable, match=r"2 published but invalid, newest: 2026-12-06 04:15: response is not a PDF"):
        discover_latest(NOW, serving(junk))


def test_the_repeated_autumn_hour_is_probed_once_per_url() -> None:
    seen: list[httpx.Request] = []
    now = datetime(2026, 11, 1, 6, 10, tzinfo=timezone.utc)  # 01:10 EST, after the clocks fell back
    with pytest.raises(NoReportAvailable):
        discover_latest(now, serving({}, seen))
    assert len(names_of(seen)) == len(set(names_of(seen)))


def test_the_report_time_is_the_publish_time_not_the_fetch_time() -> None:
    fetched_at = datetime(2026, 12, 6, 9, 14, 59, tzinfo=timezone.utc)
    report = discover_latest(fetched_at, serving({"2026-12-06_04_00AM.pdf": LATEST}))
    assert report.report_time == datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc) and report.report_time != fetched_at
