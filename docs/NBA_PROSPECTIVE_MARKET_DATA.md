# Prospective NBA market data

Champion remains `nba-elo-v1`. The locked 2026-27 test is not recomputed. No historical odds request is made, and no paid archive is purchased.

## Collection strategy

The current Odds API plan serves `GET /v4/sports/basketball_nba/odds`. The October 2026 NFL dry run showed the cost rule in the response headers: one region times the number of markets. US moneylines are one market, so one request costs 1 credit and returns the whole upcoming slate. Bookmaker `last_update` is present on that payload, and both outcomes are required before a book is kept.

Expected cost of a due collection: 1 credit. Games that share the 15-minute window share that request. A clock with no game in the window makes no request after the first audit slate has been stored.

The official CDN schedule currently returns HTTP 403. Identity for a collection comes from the NBA.com games page for the selected league date: `gameId`, `teamId`, and `gameTimeUtc`. The existing schedule parser rejects a card that fails those checks. Team names are only used to find the matching moneyline inside a snapshot that was already joined to that official id.

The observation window is the scheduled tip minus 15 minutes, plus or minus 5 minutes. The Elo probability is generated at the collection time. A bookmaker timestamp after that time, after tipoff, or more than 15 minutes older than the cutoff is stored and marked invalid. It is not a comparison.

On 2026-12-03 the odds `commence_time` was exactly 10 minutes after NBA.com `gameTimeUtc` for every game on the slate. A moneyline is joined only when both official teams match and exactly one event is inside that 10-minute gap. Two events in the gap are rejected. The NFL two-minute kickoff rule is unchanged.

Kalshi bids, executable asks, sizes, and the last trade are stored on a separate row. The last trade is not an executable price. No expected value is calculated.

This run's mode before the odds call: `already_collected`. Odds request planned: False.

| Official id | League date | Matchup | Tipoff | Window |
| --- | --- | --- | --- | --- |
| 0022600358 | 2026-12-14 | was at bos | 2026-12-15T00:30:00+00:00 | already_collected |

## Stored observations

Games: 58. Model rows: 109. Sportsbook rows: 890. Kalshi rows: 206. Valid matched comparisons: 24.
Odds requests recorded: 34. Credits consumed, from `x-requests-last`: 34. Historical calls: 0.
Teams: atl, bkn, bos, cha, chi, cle, dal, den, det, gsw, hou, ind, lac, lal, mem, mia, mil, min, nop, nyk, okc, orl, phi, phx, por, sac, sas, tor, uta, was. Months: 2026-12. Market types: elo, h2h, kalshi, result, window.

Status counts:

- `final`: 47
- `kalshi_unmatched`: 14
- `missed_window`: 26
- `model_missing`: 14
- `odds_unmatched`: 4
- `outside_window`: 953
- `quote_after_cutoff`: 14
- `valid`: 311

The first request used the two-minute commence tolerance, so those three games stayed `odds_unmatched`. The saved response was joined afterward with the 10-minute rule and was not requested again. The priced rows are `outside_window` because this collection ran hours before tip. They are not valid comparisons.

Latest odds HTTP status: None. Events in that response: 0. Events with both moneylines: 0. Events with a bookmaker timestamp: 0.
Books seen: none. Rows persisted this run: 0. Duplicate rows left untouched: 0. Kalshi public requests: 0.

## Evaluation

Completed games joined by official id: 0. Status: `not_measured`. Fewer than 8 comparable games. Incremental value is not measured.

When finals exist, Elo, the sportsbook consensus, and a blend are scored on the later slice only. The blend weight is fit on the earlier slice. A lower score is not a profit, and a sample under 8 valid games does not change the champion.

## Season path

Run this collector once per tip cluster, inside the 15-minute window. One US moneyline request covers every game in that cluster. Store each response as a new JSONL record. After the game is final, join the result on the official game id and rerun the chronological comparison. Do not poll between clusters, do not call `/historical/`, and do not send orders.
