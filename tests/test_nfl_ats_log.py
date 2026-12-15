"""NFL regular-season window. No network."""

from services.nba.ats_log import parse_ats_results
from services.nfl.ats_log import NFL

HTML = """
<table class="tr-table datatable">
<tr><th>Date</th><th>H/A/N</th><th>Opponent</th><th>Opp Rank</th><th>DAL Line</th><th>Result</th><th>Diff</th></tr>
<tr>
<td data-sort="1765753200">12/14</td>
<td>Home</td>
<td>Philadelphia</td>
<td>1</td>
<td>-3.0</td>
<td>W by 6</td>
<td>+3.0</td>
</tr>
<tr>
<td data-sort="1787263200">08/20</td>
<td>Home</td>
<td>Green Bay</td>
<td>8</td>
<td>-2.5</td>
<td>W by 7</td>
<td>+4.5</td>
</tr>
<tr>
<td data-sort="1789336800">09/13</td>
<td>Away</td>
<td>NY Giants</td>
<td>21</td>
<td>-3.0</td>
<td>L by 8</td>
<td>-11.0</td>
</tr>
<tr>
<td data-sort="1790546400">09/27</td>
<td>Neutral</td>
<td>New Orleans</td>
<td>12</td>
<td>-1.5</td>
<td>W by 3</td>
<td>+1.5</td>
</tr>
<tr>
<td data-sort="1799622000">01/10</td>
<td>Home</td>
<td>Washington</td>
<td>19</td>
<td>-6.5</td>
<td>W by 10</td>
<td>+3.5</td>
</tr>
<tr>
<td data-sort="1800226800">01/17</td>
<td>Away</td>
<td>Philadelphia</td>
<td>2</td>
<td>+3.0</td>
<td>L by 4</td>
<td>-7.0</td>
</tr>
</table>
"""


def test_nfl_keeps_weeks_1_through_18_and_stamps_neutral() -> None:
    games = parse_ats_results(HTML, NFL)
    assert [game["date"] for game in games] == ["2026-09-13", "2026-09-27", "2027-01-10"]
    assert [game["opponent"] for game in games] == ["NYG", "NO", "WSH"]
    assert [game["location"] for game in games] == ["AWAY", "NEUTRAL", "HOME"]
    assert games[1]["home"] is None
