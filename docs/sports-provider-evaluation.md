# Sports provider evaluation

Retrieved 2026-10-21, with the adapter and terms check on 2026-10-21. No odds API was called. `THE_ODDS_API_KEY` is unset. Nothing here is a purchase.

Two hosts both present themselves as “The Odds API”. They are not the same integration. Prices below are advertised. A trial is still required before either one is wired to `/sports`.

## Path A — Tavily discovery

Tavily is already the research agent's search client. The probe used the installed key and did not go through `tools/search.py`, because that function always sets `search_depth=advanced`.

Measured result: 14 basic searches, 42 hits, **0 eligible quotes**. Thirteen games had a page that names both teams. Colts at Vikings returned no hit. Zero hits contained a source clock. Details and the rerun command are in [sports-data-quality.md](sports-data-quality.md).

What Tavily is fit for: finding public URLs that might mention a game, and supporting sourced research later. What it is not fit for: a quote store. A snippet has no contract identity, no bookmaker timestamp, and no license to store the number. Opening one ESPN odds URL confirmed the team mapping and did not produce a timestamped game line we were willing to store.

Advertised search cost, from [Tavily credits](https://docs.tavily.com/documentation/api-credits) on 2026-10-21: basic is 1 credit, advanced is 2. Pay-as-you-go is $0.008 per credit. The free Researcher plan is 1,000 credits per month. This probe did not read a credit meter. If the advertised basic rate applies, 14 requests are 14 credits, about $0.11 at the pay-as-you-go rate. Polling 14 games every 15 minutes would burn the free plan quickly and would still produce snippets, not quotes. That polling figure is an illustration, not a plan.

## Path B — structured odds

### the-odds-api.com (hyphen)

Verified from the current docs on 2026-10-21:

- NFL page: [the-odds-api.com/sports-odds-data/nfl-odds](https://the-odds-api.com/sports-odds-data/nfl-odds)
- API guide: [v4 odds](https://the-odds-api.com/liveapi/guides/v4/)
- Terms: [terms-and-conditions](https://the-odds-api.com/terms-and-conditions.html), last updated 31 August 2026
- Pricing page [the-odds-api.com](https://the-odds-api.com/) returned HTTP 403 to a direct fetch. Dollar prices are not confirmed.

The current-odds call the adapter uses is one GET:

```text
https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds?regions=us&markets=h2h,spreads,totals&oddsFormat=american&apiKey=REDACTED
```

`h2h` is moneyline, `spreads` is the point spread, `totals` is the game total. The key is a query parameter. The v4 guide costs this call at markets × regions, so this request is 3 credits when the account is allowed to ask for those markets. Response headers `x-requests-remaining`, `x-requests-used`, and `x-requests-last` are copied into the dry-run report when the server sends them. The adapter makes one attempt, times out after 10 seconds, and does not retry a 429.

Each market's `last_update` is the quote time. The bookmaker-level `last_update` is not used when the market timestamp is missing. `commence_time` is the kickoff and is matched to our schedule within 2 minutes. A larger difference is `kickoff_mismatch` and produces no quotes.

A team pair is matched only when the provider's home and away names, after case and whitespace folding, equal our Week 7 names. A swapped home team is rejected. Events that are not one of the 14 games are `outside_week7`. An NFL draw on `h2h` rejects that market instead of dropping the draw and computing a two-way price.

Trial command, from the repo root:

```bash
uv run python scripts/dry_run_nfl_week7_odds.py
```

Set `THE_ODDS_API_KEY` in the environment first. The script prints a JSON report and does not write a file. Exit 2 means the key is missing and no request was sent. Exit 1 means the provider returned an auth, quota, timeout, or malformed response. Exit 0 means the response was assessed in memory.

On 2026-10-21 one live request succeeded. Fourteen Week 7 games matched, fourteen later-week games were excluded, 756 selections were parsed, and 378 markets were eligible. Quota headers were `x-requests-last: 3`, `x-requests-used: 3`, `x-requests-remaining: 497`. That command wrote no rows. Persistence is a separate manual command, `scripts/ingest_nfl_week7_odds.py`, and it runs only when the operator starts it.

Terms read on that page, for The Odds API Pty Ltd:

| Use | Status |
|-----|--------|
| Store observations, including indefinitely | Permitted by the posted terms |
| Display raw odds in a commercial UI | Permitted, if the feed is not the product being sold |
| Display derived values, including a no-vig probability | Permitted by the "values you derive" clause |
| Resell or re-host the raw feed | Prohibited |
| Attribution | Not required |
| Retention after the key is revoked or the subscription ends | Not stated |
| Whether a free key includes spreads and totals | The terms page does not say. The 2026-10-21 trial key did return all three markets and reported 497 credits remaining after a 3-credit call. That is one account's response, not a plan name. |
| Dollar price of a paid plan | Not confirmed. The homepage fetch returned 403. |

Historical odds remain a separate paid endpoint and are not called.

### theoddsapi.com (no hyphen)

Pricing text returned from [theoddsapi.com/pricing](https://theoddsapi.com/pricing) on 2026-10-21. The page says it was last updated 2026-07-03.

| Plan | Advertised price | Advertised quota | Advertised markets |
|------|------------------|------------------|--------------------|
| Free | $0 | 25 requests/day | NFL, NBA, MLB moneylines. US books. |
| Pro | $29/month | 20,000/month, 667/day | h2h, spreads, totals. 25+ sports. |
| Business | $99/month | 200,000/month | Pro markets plus props, historical archive, Pinnacle. |

The historical docs on that host say the archive starts 2026-05-13, `captured_at` is when that vendor stored a change, and `last_update` is the book's time when present (null on older rows). Free and Pro receive 403 on historical. A removed line has no closing row. NFL is in the historical sport list in that text. This is still a vendor description. We did not send a request.

## Score

| Need | Tavily, measured | Structured feed, not yet called |
|------|------------------|----------------------------------|
| 14 Week 7 games | 13 games had a relevant URL. 0 were quotable. | Unknown until a trial returns ids we can match to our 14. |
| Moneyline, spread, total | 0, 1, and 0 unambiguous signals. None eligible. | Both hosts advertise all three. The no-hyphen free tier advertises moneylines only. |
| Freshness | 0 source clocks in 42 hits. | Hyphen docs include `last_update`. No-hyphen docs include `last_update` and say it can be null. |
| History | None. | Paid on both hosts. Snapshot rules differ. Neither says the latest row is a closing line. |
| Rate and cost | Meter not returned. Advertised basic cost is 1 credit. | Hyphen current slate of 3 markets × 1 region = 3 credits per poll. No-hyphen Pro advertises 20,000 requests/month at $29. |
| Rights | Not granted for storing page odds. | Not read. Must be confirmed before display. |
| Maintenance | Parsing prose will keep failing the contract. | One adapter on `SportsOddsProvider`, after a recorded sample response. |

A Week 7 poll every 15 minutes for three markets and one region, for the five days from 22 Oct through 26 Oct, is `5 × 24 × 4 = 480` polls. On the hyphen docs that is `480 × 3 = 1,440` credits. That estimate assumes 24-hour polling, which we should not do. A tighter window, for example the 12 hours before each game's kickoff, is several hundred credits, not tens of thousands. The no-hyphen Pro quota would cover a conservative Week 7 poll if one HTTP call returns the slate. Both sentences are arithmetic on advertised rules, not an invoice.

## Recommendation

Do not ingest odds through Tavily. The probe produced zero eligible quotes.

Do not turn on production ingestion yet. The dry-run adapter is in place and the posted terms allow storage and derived probabilities, but no authenticated response has been compared with the 14 games. **No-go for production writes** until that one request returns matched events, bookmaker timestamps, and complete markets, and the quota headers show what it cost.

The next action is to set `THE_ODDS_API_KEY` and run `uv run python scripts/dry_run_nfl_week7_odds.py` once. Do not buy a historical plan for that call. Do not point `/sports` at the adapter until the report's `eligible_for_novig` count is understood and the account is confirmed to include spreads and totals.

Still unknown: the dollar price after the homepage 403, whether `last_update` is populated for these games, and whether one upcoming-NFL response actually contains all 14 Week 7 games.
