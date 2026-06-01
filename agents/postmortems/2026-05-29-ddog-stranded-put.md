# Postmortem — DDOG Stranded Put (2026-05-29)

**Status:** Closed. Belt-and-suspenders systemic fixes implemented same-day.
**Severity:** Low (account-impact). High (process-failure exposed). $71 sunk
cost on a single stranded contract — but the failure mode (hedge placed,
underlying sold, hedge never released, then queued to an executor that
couldn't fill) is the kind of plumbing failure that would have been
catastrophic on a different position size.
**Owner:** Dispatch coordinator + codebase agent.

---

## Summary

DDOG was entered long twice during the 2026-05-29 session. Each entry
crossed the 15%-of-equity hedge threshold and triggered a protective put
purchase (`DDOG260918P00070000`). Both equity legs were closed within
~60s of entry (threshold-tie exits). The corresponding put hedges were
**not** released — first 1, then 2 contracts accumulated.

Hours later a position-monitor stop-check flagged the contract as $0
market value / -100% P&L. Instead of being closed immediately, an entry
was written to `data/pending_exits.json` with `qty=1` (later corrected
to qty=2 after the second entry strand was identified). The
`execute_pending_exits.ps1` 5-minute executor existed but did not fill
the option leg in any tick during that window — most likely because the
ask quote was zero / illiquid and the executor's limit→retry→market
escalation was authored for equity behavior, not deep-OTM expiring
options.

By the time a manual close was attempted after hours, no market quote
existed and a $0.01 GTC limit was required to flush the contract from
the book.

Net account impact: ~$71 sunk cost. The harm was not the dollar amount
— it was that the system's protective-hedge plumbing had a missing
"close it now" path for the case where a hedge has already gone to zero
and there's no point waiting for a smarter executor.

---

## Trade Timeline (UTC / ET)

| When (ET)       | Action                                            | Detail                                                           |
|-----------------|---------------------------------------------------|------------------------------------------------------------------|
| 10:00:36        | DDOG long entry #1                                | 72 sh @ $237.52, notional $17,101 (17.1% of $100K equity)        |
| ~10:03:44       | `_place_hedge` → buy 1x DDOG260918P00070000 put   | notional > 15% triggered protective put                          |
| ~10:04          | DDOG long #1 closed                               | exit_reason=`threshold_tie`, +$76.32 PnL                         |
| ~10:04          | **Hedge release should have fired — did not.**    | Old hedge-release path read in-memory state already cleared.     |
| 11:04:53        | DDOG long entry #2                                | 70 sh @ $239.57, notional $16,770 (16.8% of equity)              |
| ~11:05          | `_place_hedge` → buy 1x DDOG260918P00070000 put   | second hedge — accumulates to 2 contracts at broker              |
| ~11:05          | DDOG long #2 closed                               | exit_reason=`threshold_tie`, -$23.10 PnL                         |
| ~11:05          | **Hedge release should have fired — did not.**    | Same root cause.                                                 |
| 10:43 ET *      | Position-monitor stop-check identifies orphan     | DDOG260918P00070000 1 long, $0 mkt value, -100% P&L (snap at 10:43 was before entry #2 was strand-detected; the 2nd contract strand was noted later) |
| 11:00 ET        | Coordinator writes pending_exits.json entry       | qty=1, reason=STRANDED_HEDGE — sat for hours unconsumed          |
| After hours     | Manual $0.01 GTC limit sell submitted             | Only acceptable exit price given zero-bid illiquid contract       |

* Snapshot timestamp from `agents/agent_position_monitor_log.md`.

---

## Root Causes

In strict upstream-to-downstream order:

1. **The original hedge-release path read in-memory state that
   `_close_position` had already cleared.** When the equity leg was
   closed, the position's tracked record was deleted from
   `self.open_positions` BEFORE the hedge release ran (the prior order
   of operations dropped the position dict first, then attempted a
   per-symbol-dict hedge lookup that found nothing). JPM and QQQ
   hedges in the same window happened to unwind because their
   placement-and-release sat inside a single monitoring cycle where
   the dict had not yet been cleared — DDOG's two cycles each crossed
   the boundary. This was the failure the user identified up-front.

2. **No durable hedge-tracking sidecar.** Even when in-memory state
   was correct, a bot restart between hedge placement and release
   would have stranded the contract. The release path had no
   on-disk source-of-truth to reconcile against.

3. **`signal_exit` defaulted to queue-only for every input.** When the
   stop-check finally identified the stranded put, it queued the
   close to `pending_exits.json` and walked away. A long option at
   -100% P&L is not a "wait 5 minutes for an executor" scenario — it
   needs to be closed now because every tick of theta and gamma is
   working further against the holder.

4. **The 5-minute queue executor's escalation ladder was authored for
   equity behavior.** `execute_pending_exits.ps1` does
   limit (ask × 1.003) → retry (ask × 1.006) → market. For a
   $0.00-bid deep-OTM expiring contract, "ask × 1.003" is still zero
   or unmatched against zero bid, retry doesn't help, and an options
   "market" order on an illiquid contract can sit unfilled. There was
   no explicit "if option leg is worthless, submit $0.01 GTC and stop
   trying anything fancier" branch.

5. **No periodic worthless-options sweep.** Nothing checked at a
   regular cadence whether any open option position had market value
   ≤ 1% of cost basis. A sweep would have caught the strand within
   30 minutes regardless of which release path failed.

6. **No completeness check after hedge release.** Once
   `_release_hedges_for_underlying(symbol)` ran, nothing verified
   that the work it implied had actually been done. A silent failure
   in that path produced no escalation.

Root causes 1 and 2 were partially addressed by the 2026-05-29 batch-2
kaizen (the broker-walk OCC-prefix release introduced earlier the same
day). This postmortem covers the four belt-and-suspenders fixes (A–D)
that close the remaining gaps so the failure pattern cannot recur.

---

## Fixes Applied

All four shipped together with the full 107-test suite green (was 92;
added 15 new tests for these fixes).

### Fix A — Zero-value options sweep (`close_worthless_options(broker)`)

New module-level function in `swing_trading_bot_v2.py`. Walks broker
positions, filters to options (`asset_class in {us_option, option}` or
OCC regex match), and for any long contract with
`market_value <= 0.01 * abs(cost_basis)` submits a $0.01 GTC limit
sell-to-close. Pre-checks for an existing live sell order on the same
contract so repeated ticks don't stack identical orders. Skips short
options (a short going to zero is the WIN scenario for the short).
Each action is logged to `data/exit_log.jsonl`.

Wired into **all three** call sites:

- **(a) Bot startup.** Called from `main()` after bot construction,
  before the schedule loop begins — catches anything stranded across
  a restart.
- **(b) Post-close.** Called from `_close_position` after
  `_release_hedges_for_underlying` and the completeness check — every
  natural turnover event runs the sweep.
- **(c) 30-minute scheduled tick.** Added to the `schedule` registrar
  in `main()`: `schedule.every(30).minutes.do(lambda: close_worthless_options(bot.broker))`.
  Catches strands that decayed to zero in a session with no equity
  closes.

### Fix B — `active_hedges.json` sidecar

New on-disk source-of-truth for every protective option leg placed by
`_place_hedge`. Schema:

```json
{
  "DDOG": {
    "symbol":    "DDOG260918P00070000",
    "qty":       2,
    "opened_at": "2026-05-29T10:03:44-04:00",
    "reason":    "concentration_guard"
  }
}
```

Three module-level helpers manage it: `record_hedge`,
`release_hedge_record`, and `_read_active_hedges`. `_place_hedge`
calls `record_hedge` immediately after a successful broker
submission. Multiple buys of the same OCC contract on the same
underlying sum their qty; a different OCC contract for the same
underlying overwrites (the release path still walks the broker for
orphans, so an overwrite never strands).

`_release_hedges_for_underlying` is now two-pass:

1. **Sidecar pass** — read the entry for the underlying and queue an
   EXIT signal for the recorded OCC + qty. This is the
   source-of-truth pass.
2. **Broker-walk pass** — iterate every broker option position and
   close any whose OCC prefix matches the underlying that wasn't
   already handled in pass 1. This catches contracts placed before
   the sidecar existed, or by an out-of-band path, or after a
   sidecar write failed.

After both passes, `release_hedge_record(underlying)` clears the
sidecar entry regardless of what was found.

### Fix C — Hedge-release completeness check (`_verify_hedge_release_complete`)

New method on `SwingTradingBot`, called from `_close_position` right
after `_release_hedges_for_underlying`. Reads `active_hedges.json`
and confirms no entry remains for the underlying. If one is found:

- Logs `CRITICAL` to the bot log AND to
  `agents/agent_position_monitor_log.md` via
  `_log_position_monitor_warning`.
- Calls `close_worthless_options(self.broker)` as a last-resort
  sweep.
- Drops the stale sidecar entry (even if the sweep didn't close
  anything — the underlying is gone, the tracker is stale).

Returns `True` if release was clean, `False` if residual found.

### Fix D — `signal_exit` direct-close fast path for worthless options

`signal_exit(symbol, reason, qty, action, broker=None)` now accepts an
optional `broker` reference. When provided AND the symbol matches the
OCC pattern AND `action == "EXIT"`, the function:

1. Looks up the position via `_find_option_position(broker, symbol)`.
2. Reads `unrealized_plpc`.
3. If `unrealized_plpc <= -0.95` (down 95%+), calls
   `_direct_close_worthless_option(broker, symbol, position, reason)`
   which submits a $0.01 GTC limit sell-to-close directly via the
   broker API. On success, returns immediately — `pending_exits.json`
   is **not** written.

If the direct close fails for any reason, the function falls through
to the normal queue-write path so the 5-minute executor still gets a
swing at it.

`_release_hedges_for_underlying` now passes `self.broker` to
`signal_exit`, so the fast path triggers automatically without a
separate code branch.

Equities and shallower-down options take the normal queue path
unchanged. This rule is narrow on purpose: it only fires when both
"this is an option" AND "this is already at zero" are true.

---

## Files Changed

| File                                                  | Change                                                                                  |
|-------------------------------------------------------|-----------------------------------------------------------------------------------------|
| `swing_trading_bot_v2.py`                             | `_ACTIVE_HEDGES_PATH`, `_EXIT_LOG_PATH`, moved `_OCC_PREFIX_RE` up;                     |
|                                                       | `_read_active_hedges`, `_write_active_hedges`, `record_hedge`, `release_hedge_record`,  |
|                                                       | `_log_exit_event`, `close_worthless_options`, `_find_option_position`,                  |
|                                                       | `_direct_close_worthless_option`; extended `signal_exit` with `broker=` kwarg + Fix D;  |
|                                                       | rewrote `_release_hedges_for_underlying` as 2-pass (sidecar + broker walk) and pass     |
|                                                       | `broker=self.broker` through; added `_verify_hedge_release_complete`; wired sweep into  |
|                                                       | `_close_position`; wired sweep into `main()` startup and 30-min schedule.               |
| `broker.py`                                           | `AlpacaBroker.submit_options_order` now accepts `limit_price=None`; required when       |
|                                                       | `order_type='limit'`. Added `from typing import Optional`.                              |
| `tests/test_batturebot.py`                            | Added `import json`; new test classes `TestWorthlessOptionsSweep` (5 tests),            |
|                                                       | `TestActiveHedgesSidecar` (5 tests), `TestSignalExitDirectCloseFastPath` (3 tests),     |
|                                                       | `TestHedgeReleaseCompletenessCheck` (2 tests). 15 new tests total.                      |
| `tests/conftest.py`                                   | Autouse fixture now also redirects `_ACTIVE_HEDGES_PATH` and `_EXIT_LOG_PATH` to        |
|                                                       | `tmp_path` so tests never write to production sidecar / exit log files.                 |
| `agents/postmortems/2026-05-29-ddog-stranded-put.md`  | This file.                                                                              |

---

## Verification

### Tests

```
$ python -m pytest tests/ -q --ignore=archive
........................................................................ [ 67%]
...................................                                      [100%]
107 passed, 1 warning in 2.13s
```

Baseline was 92 (kept green by every previous kaizen batch); +15 new
tests for the four fixes; total 107.

Targeted run of just the new suites:

```
$ python -m pytest tests/ -q --ignore=archive -k "Worthless or ActiveHedges or DirectClose or Completeness"
...............                                                          [100%]
15 passed, 92 deselected in 1.44s
```

### Smoke tests covered by the new test classes

- `TestWorthlessOptionsSweep`: 1c-threshold (sweep), 5%-of-cost ignored,
  short-option ignored, equity ignored, existing-sell-order skipped.
- `TestActiveHedgesSidecar`: round-trip record→release, same-OCC qty
  summing, different-OCC overwrite, idempotent release of missing
  underlying, input validation rejection.
- `TestSignalExitDirectCloseFastPath`: -100% plpc option → direct close
  + no queue write; -30% plpc option → queue path; equity at any plpc
  → queue path unchanged.
- `TestHedgeReleaseCompletenessCheck`: clean sidecar → True;
  residual entry → CRITICAL + sweep + sidecar clear → False.

---

## What the account should do if the $0.01 GTC order doesn't fill before Sep expiry

**Nothing.** Let it expire worthless.

- Expiry: 2026-09-18.
- Cost basis: ~$71 (already sunk).
- Market value: $0.
- Risk if held to expiry: zero. A long OTM put that expires below the
  strike — the underlying DDOG would have to crash below $70 for the
  option to print intrinsic value at expiry. DDOG was trading
  ~$239 at the time the contract was placed; a 70%+ collapse in ~3.5
  months is not a tail we are betting on, and even if it happened,
  the upside would offset the original sunk cost.
- Margin / BP impact: long options reserve zero buying power once
  cost basis is sunk. The contract sitting at $0 in the account costs
  nothing per day.
- Tax / settlement: paper account — irrelevant.

The $0.01 GTC limit sell is in the book as a clean-up gesture. If it
fills, we recover $1–$2 per contract minus fees. If it doesn't, the
contract simply ceases to exist on 2026-09-18. There is no scenario
where holding to expiry costs more than already-sunk $71.

**Do not place a market order on this contract to "force a close."** A
market order on a $0-bid deep-OTM option may print at any price the
market-maker chooses; the GTC limit at $0.01 is the only safe exit.
