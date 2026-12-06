# NBA game lifecycle

Champion remains `nba-elo-v1`. This report does not change a model prediction or a market observation. Missed pregame prices are not backfilled. The historical odds endpoint is not called.

A local scheduler cannot guarantee collection while the Mac is unavailable. One tip cluster, Utah at Portland, has been collected inside its window. Two clusters on the same night were missed. Automatic collection is not yet reliable across tip clusters.

## Availability

Read on 2026-12-04 and left unchanged:

- `pmset` sleep is 1 minute on battery and on AC power. Display sleep is 2 minutes on battery and 5 minutes on AC.
- Wake on LAN (`womp`) is off on battery and on while connected to power. `networkoversleep` is off.
- The launch agent `com.researchagent.nba-collection` uses `StartInterval` 300 and `RunAtLoad` false. It does not use `KeepAlive`.
- launchd does not replay a `StartInterval` fire that occurs while the Mac is asleep. After wake, the next tick runs one fresh decision. If the window has closed, the reason is `window_passed` and the Odds API is not called.
- A window with no run during tip-minus-20 through tip-minus-10 is `machine_unavailable`. A run in that interval whose odds request was not HTTP 200 is `provider_failure`.

### Tick gaps

- 2026-12-03T21:53:31+00:00 to 2026-12-03T22:08:52+00:00 (15 minutes)
- 2026-12-03T22:19:31+00:00 to 2026-12-04T01:54:32+00:00 (215 minutes)
- 2026-12-04T02:54:56+00:00 to 2026-12-04T04:41:00+00:00 (106 minutes)
- 2026-12-04T05:31:18+00:00 to 2026-12-04T06:58:30+00:00 (87 minutes)
- 2026-12-04T07:08:33+00:00 to 2026-12-04T16:31:30+00:00 (562 minutes)
- 2026-12-04T16:31:30+00:00 to 2026-12-04T17:00:04+00:00 (28 minutes)

## What stays awake

When a tick is already running and the next tip falls between 30 minutes before its window and the window close, the collector starts `caffeinate -i` until that window closes. That is a process assertion. It does not change system sleep settings, and it does not wake a Mac that is already asleep. One local notification is posted in that half hour, only if a tick runs. If the Mac is asleep before then, the window is missed and recorded after wake. No late odds request is made.

## Upcoming tip clusters

| Official game ID | Tipoff | Window opens | Window closes |
| --- | --- | --- | --- |
| 0022601202 | 2026-12-05T00:00:00+00:00 | 2026-12-04T23:40:00+00:00 | 2026-12-04T23:50:00+00:00 |
| 0022601203 | 2026-12-05T02:30:00+00:00 | 2026-12-05T02:10:00+00:00 | 2026-12-05T02:20:00+00:00 |

## Daily collection coverage

| Tipoff date (UTC) | Games | In-window sportsbook | Missed windows | Reasons |
| --- | --- | --- | --- | --- |
| 2026-12-04 | 3 | 1 | 2 | machine_unavailable |

## Collected games

| Official game ID | Scheduled tipoff | Model prediction timestamp | Valid sportsbook observation status | Kalshi observation status | Collection-window status | Final outcome status | Reconciliation timestamp | Data-quality rejection reasons |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0022600337 | 2026-12-04T00:30:00+00:00 | 2026-12-03T19:52:55+00:00 | odds_unmatched, outside_window | kalshi_unmatched, outside_window | missed_window (machine_unavailable) | final | 2026-12-04T18:01:45+00:00 | kalshi_unmatched, odds_unmatched |
| 0022600338 | 2026-12-04T01:00:00+00:00 | 2026-12-03T19:52:55+00:00 | odds_unmatched, outside_window | kalshi_unmatched, outside_window | missed_window (machine_unavailable) | final | 2026-12-04T18:01:45+00:00 | kalshi_unmatched, odds_unmatched |
| 0022600340 | 2026-12-04T03:00:00+00:00 | 2026-12-04T02:44:50+00:00 | valid | valid | collected | final | 2026-12-04T18:01:45+00:00 | kalshi_unmatched, odds_unmatched |

## Portland–Utah

The stored Portland–Utah comparison still matches the in-window rows: Elo home probability 0.88358307 (0.884), consensus 0.77617368 (0.776), nine valid moneylines with bookmaker timestamps before the prediction, Kalshi Portland ask 0.7900, and a separate last trade on the earlier Utah row. Official game ID 0022600340. Home Portland, away Utah. The appended outcome is home 118, away 109, reconciled at 2026-12-04T18:01:45+00:00. The priced rows were not edited.

Outcome rows are appended separately. The original observation lines stay in place.
