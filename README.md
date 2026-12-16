# nh-test

## Kick an intraday run

The schedule trigger can lag by about an hour. An owner comment starts one `ladder-intraday` run without a personal access token.

1. Create one issue titled `ladder-kick` and add the label `ladder-kick`. The workflow does not create the issue or the label.
2. On that issue, from the repository owner account, post a new comment whose body starts with `kick`.

That comment starts `ladder-intraday` once, on the same intraday path as the schedule (`LADDER_MODE=intraday`), including the time guards. The guards follow US Eastern time: 18:00–19:10 and 02:00–03:10 ET, which is 08:00–09:10 and 16:00–17:10 KST in standard time and an hour earlier in KST during US daylight time. The run queues behind any ladder job already in progress. Editing an existing comment does not start a run. Any other comment skips the job: no secret is used and no broker call is made.

## Cancel one duplicate

On issue **#18** (the `ladder-kick` issue), from the repository owner account, post a new comment whose whole body is:

```
cancel-dup NAIL BUY 28 10
```

Ticker, side, price, and quantity, in that order. The run cancels one matching open order only when the broker inquiry shows two or more identical orders. Fewer than two cancels nothing. The log lists every open order for that ticker (side, price, quantity, order number, order date) before it decides. It uses the same time guards and the same full cancel as `ladder-adjust`, and it cancels nothing else. The order it cancels is the newest match (later order date, then higher order number).

## Reset the current slot

On issue **#18**, from the repository owner account, post a new comment whose whole body is one of:

```
reset
```

```
reset day
```

```
reset premarket
```

`reset` runs `ladder-reset` for whichever slot the clock is in. `reset day` is the 09:10 KST slot (order type 63 once the US after-hours book has closed). `reset premarket` is the 17:10 KST slot (order type 61 once US premarket is open). The other slot logs `reset skip slot` and places nothing. A slot already marked done today logs `OK skip` and places nothing. The time guards still apply. The run queues behind any ladder job already in progress. Editing an existing comment does not start a run.

If the scheduled reset never starts, the next `ladder-intraday` run after the slot opens places that same reset when the ladder book is empty. It does not cancel orders that are already open.

## NAIL share counts

NAIL sells 20 shares on every rung. Buys above 20, including the first buy at 22, are 20 shares. The first buy at 20, and at any rung below 20, stays 40 shares. After that 40-share buy fills, the rung is stored in `double_used` and later buys there are 20. The anchor is a pair of rung indexes. Changing the share count does not move those indexes, and a saved `double_used` list is left as written. Reset still cancels the open NAIL ladder orders and places the two sells and two buys for the saved anchor.

## Rebuild SOXL at 20 shares

SOXL ladder buys and sells are 20 shares. The standing sell of 150 at 75 is retired: reset and intraday do not place it, and soxl-rebuild cancels an open one. The standing buy of 400 at 18.7 (`soxl-buy-400-18-7-v2`) is placed by reset only, again after each reset until 400 shares have filled. An open match is kept. Intraday, adjust, cancel-dup, and soxl-rebuild leave it alone. The previous id `soxl-buy-400-18-7` does not block it. Ladder shares from sell 36 are 475 minus 100 base minus 120 exception, which is 255. At 20 shares a rung that book ends at 103 for the last 15 shares.

Actions → soxl-rebuild → Run workflow prints the cancel and place lines and sends nothing. The live input is off by default. An owner comment on issue **#18** whose body starts with `soxl-rebuild` does the same. That comment sends orders only when the repository variable `SOXL_REBUILD_LIVE` is exactly `on`. `LIVE_TRADING` does not turn it on. The job uses the same account as the ladder. It keeps the core pair at sell 36 / buy 30 and treats the buy of 4 at 30 as already handled, so a later reset does not step that fill. It cancels every open SOXL order in the ladder account, including one that is not a rung, except the standing buy of 400 at 18.7. It does not place that buy. It does not cancel KORU or NAIL. A reset that already has sell 20 at 36, sell 20 at 39, buy 20 at 30, and buy 20 at 28 leaves those orders in place. A buy that only changes the share count is not a ladder fill, so the anchor stays sell 36 / buy 30. After the cancels it reads the open book again and does not place a second order on a rung that is still open. A live run still stops for the time guards (08:00–09:10 and 16:00–17:10 KST while the US is on standard time, an hour earlier in KST during daylight time), which sit ahead of the 10:00 KST broker cancel.

## Check account 201-12

Actions → acct-check → Run workflow. The job requests an OAuth token and calls `/n2/acctinfo` only. It prints each account masked (for example `201-12-68***5`) with its `acct_type`, then `201-12 present yes` or `201-12 present no`. It does not place orders and does not write state.

## TQQQ standing buys

The TQQQ program is separate from the SOXL/KORU/NAIL ladder. It trades only the type-01 account whose number contains `201-12`, and it stores progress in `.tqqq-state/state.json`. It does not cancel other orders in that account. The same run also keeps one TLTW buy of 100 shares at 18.00 (`tltw-buy-100-18`) until that buy has filled 100 shares once. TQQQ levels are sent first, highest price first. Other TLTW and SCHD orders are left alone.

It runs weekdays at 10:11 KST (day session, order type 63) and 18:11 KST (US premarket, order type 61). On issue **#18**, from the repository owner account, a new comment whose body starts with `tqqq-reset` runs the same reset.

Orders stay off until the repository variable `TQQQ_LIVE` is exactly `on`. While it is unset or any other value, the run prints each planned buy with its price and quantity and places nothing. Do not set `NHPLUG_ACCOUNT_SUFFIX` on the ladder workflows. The TQQQ workflow sets it to `201-12` for itself.

## KODEX 200 target weekly covered call

This program is separate from the overseas ladder and from TQQQ. It buys one Korean ETF, KODEX 200타겟위클리커버드콜, KRX code `498400`, on the type-01 account whose number contains `201-12`. The workflow sets `NHPLUG_ACCOUNT_SUFFIX` to `201-12` for itself. Do not set that variable on the ladder workflows.

It is a ladder of limit buys, one rung at a time. A rung is a price and a share count. The book is:

| Rung | Limit (KRW) | Shares |
| --- | --- | --- |
| 0 | 12500 | 500 |
| 1 | 11300 | 600 |
| 2 | 10300 | 700 |
| 3 | 9400 | 800 |
| 4 | 8600 | 900 |
| 5 | 7900 | 1000 |

The first run starts at rung 0 with nothing filled. A partial fill reduces the remaining shares of the current rung and leaves the resting order in place. When the remaining shares reach zero, the bot advances to the next rung. If that happens during the KRX regular session, from 09:00 KST and before 15:20 KST, it places the next buy in the same run. Before 09:00 KST, or at or after 15:20 KST, it records the fill and does not send a buy. After rung 5 fills, it stops.

Domestic day orders expire at the close. There is no good-till-cancelled order, so each trading day the bot places the current rung again when no buy of its own is still open. It keeps at most one live buy. It does not cancel overseas orders. The only cancel it sends is a domestic cancel for `498400`, and only for an order number it stored (a rung change, or a dispatch that moves the starting rung). Another open order in that account, including TQQQ and TLTW, is left alone.

Progress is stored in `.kodex-cc-state/state.json` (rung, remaining shares, last order number and date). The workflow restores it from the Actions cache and from the `kodex-cc-state` artifact, the same way the TQQQ job keeps its own file. The ladder state file is not read or written.

The job runs on weekdays at 09:05, 10:07, 11:37, 13:07, 14:37, and 15:17 KST. Those are 00:05, 01:07, 02:37, 04:07, 05:37, and 06:17 UTC. It has its own concurrency group, so a second run waits and does not place a duplicate order.

On issue **#18** (the `ladder-kick` issue), from the repository owner account, post a new comment whose whole body is:

```
kodex
```

That starts one `kodex-cc-ladder` run on the same path as the schedule, including the session skips. It does not change the saved rung. The run waits behind any kodex job already in progress. Editing an existing comment does not start a run. Any other comment skips the job: no secret is used and no broker call is made. `kick`, `reset`, `cancel-dup`, `tqqq-reset`, and `soxl-rebuild` do not start this job, and `kodex` does not start those jobs.

A Korean market holiday, including the December 31 year-end close, prints `skip: market holiday` and does not call the broker. Weekends do the same. A weekday run before 09:00 KST prints `skip: before 09:00` and does not call the order endpoints. A run that would buy at or after 15:20 KST prints `skip: after 15:20` and does not send that buy. If NH answers `rsp_cd` 23962, the run prints `skip: KRX closed` and exits successfully. Other broker rejects still fail.

Orders stay off until the repository variable `KODEX_CC_LIVE` is exactly `on`. While it is unset or any other value, the run still reads the account and, during the regular session, prints the buy it would send. It does not call the order endpoints. A dry run looks like this:

```
OPEN balance 498400 qty 0
OPEN 498400 none
ORDER 498400 BUY 12500 qty 500 dry
OK dry
```

A fill on the resting order looks like this:

```
OPEN balance 498400 qty 100
OPEN 498400 BUY 12500 qty 400 no 77
FILL 498400 12500 qty 100 remaining 400
OK dry
```

Actions → kodex-cc-ladder → Run workflow. The optional `start_rung` input (`0` through `5`) replaces the saved rung with that rung's full quantity. Leave it empty to keep the saved progress. A scheduled run never sets it.
