"""ATS game-log parsing. No network."""

from services.nba.ats_log import _split, attach_scores, parse_ats_results

HTML = """
<table class="tr-table datatable">
<tr><th>Date</th><th>H/A/N</th><th>Opponent</th><th>Opp Rank</th><th>DAL Line</th><th>Result</th><th>Diff</th></tr>
<tr>
<td data-sort="1792629000">10/21</td>
<td data-sort="0.0">Away</td>
<td data-sort="Houston"><a href="/houston-rockets">Houston</a></td>
<td>3</td>
<td data-sort="9.5">+9.5</td>
<td data-sort="-18">L by 18</td>
<td data-sort="-8.5">-8.5</td>
</tr>
<tr>
<td data-sort="1792796400">10/23</td>
<td data-sort="1.0">Home</td>
<td>Indiana</td>
<td>19</td>
<td>+7.5</td>
<td><strong>W by 16</strong></td>
<td><strong>+23.5</strong></td>
</tr>
<tr>
<td data-sort="1600000000">10/21</td>
<td>Home</td>
<td>Boston</td>
<td>1</td>
<td>-3.5</td>
<td>W by 10</td>
<td>+6.5</td>
</tr>
<tr>
<td data-sort="1791237600">10/05</td>
<td>Home</td>
<td>Boston</td>
<td>1</td>
<td>-2.5</td>
<td>W by 8</td>
<td>+5.5</td>
</tr>
<tr>
<td data-sort="1792886400">10/24</td>
<td>Neutral</td>
<td>San Antonio</td>
<td>4</td>
<td>-1.5</td>
<td>L by 4</td>
<td>-2.5</td>
</tr>
</table>
"""


def test_log_grades_the_2026_27_games_and_drops_the_prior_season() -> None:
    games = parse_ats_results(HTML)
    assert [game["opponent"] for game in games] == ["HOU", "IND", "SAS"]
    assert games[0]["date"] == "2026-10-21"
    assert games[0]["location"] == "AWAY"
    assert games[0]["home"] is False
    assert games[1]["location"] == "HOME"
    assert games[2]["location"] == "NEUTRAL"
    assert games[2]["home"] is None
    home = _split([game for game in games if game["location"] == "HOME"])
    assert home.wins == 1 and home.losses == 0
    assert home.units == round(100 / 110, 2)
    assert home.roi_pct == 90.9
    assert games[0]["spread"] == 9.5
    assert games[0]["result"] == "MISSED"
    assert games[0]["units"] == -1.0
    assert games[1]["result"] == "COVERED"
    assert games[1]["cumulative"] == round(-1 + (100 / 110), 2)
    assert games[0]["cumulative"] == -1.0


def test_scores_attach_when_the_opponent_and_night_match() -> None:
    games = parse_ats_results(HTML)
    attach_scores(
        games,
        {
            "events": [
                {
                    "date": "2026-10-22T00:30Z",
                    "competitions": [
                        {
                            "status": {"type": {"completed": True}},
                            "competitors": [
                                {"homeAway": "away", "score": {"value": 101.0, "displayValue": "101"}, "team": {"abbreviation": "DAL"}},
                                {"homeAway": "home", "score": {"value": 119.0, "displayValue": "119"}, "team": {"abbreviation": "HOU"}},
                            ],
                        }
                    ],
                }
            ]
        },
        "DAL",
    )
    assert games[0]["team_score"] == 101
    assert games[0]["opp_score"] == 119
    assert games[1]["team_score"] is None
