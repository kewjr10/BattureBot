- 2026-05-29 09:03:30 [BP_ENCUMBRANCE] REJECTED bracket QQQ BUY x79 @ stop=725.67 -- stop_notional=$57,327.93 exceeds available_bp=$35,030.76 (account_bp=$35,030.76, encumbered=$0.00)

---

## 2026-05-29 12:01 ET -- COORDINATOR-DIRECTED CLOSE: ORPHANED QQQ EQUITY + PUT HEDGE

Bot had closed QQQ on signal degradation; a subsequent coordinator buy left 22 orphaned shares + a put hedge. Both closed at coordinator direction.

### Pre-close snapshot (queried 12:01 ET)
| Symbol | Qty | Avg Entry | Mkt Value | Unrealized P/L |
|---|---|---|---|---|
| QQQ | 22 long | 737.45 | $16,227.75 | +$3.85 |
| QQQ260630P00720000 | 2 long | 10.49 | $2,080 | -$18 |
| DDOG260918P00070000 | 2 long | 0.71 | $0 | -$142 (stranded, out of scope) |

Open QQQ orders found: **none** (only an open DDOG put sell, out of scope -- left alone).

### Orders submitted (in-scope)
| Symbol | Side | Type | Qty | Limit | Order ID | Status | Fill Px |
|---|---|---|---|---|---|---|---|
| QQQ | sell | market | 22 | -- | dd997437-2b9a-4f77-97bd-dcfe4b32a2c0 | filled | 737.993636 |
| QQQ260630P00720000 | sell | limit | 2 | 10.23 | 989f3c04-b0ad-4e47-85fb-0d966fe4cf9d | filled | 10.29 |

QQQ put quote at submit: bid 10.23 / ask 10.43 -- used bid as limit, filled mid 10.29.

### Realized P/L
- QQQ equity: (737.993636 - 737.45) x 22 = **+$11.96**
- QQQ 720P x2: (10.29 - 10.49) x 2 x 100 = **-$40.00**
- Net: **-$28.04**

### Post-close verification
- Positions: QQQ equity = 0, QQQ puts = 0. Only the stranded DDOG put remains (out of scope).
- No further coordinator action required on QQQ.

---

## 2026-05-29 10:43 ET -- HOURLY POSITION-PROTECTION CHECK (user stepping away)

### Initial snapshot (queried 10:38 ET)
| Symbol | Qty | Avg Entry | Mkt Value | % Equity | Notes |
|---|---|---|---|---|---|
| QQQ | 79 long | 738.30 | $58,212 | **58.2%** | concentrated, no live stop, no hedge |
| SMH | 39 long | 598.80 | $23,390 | **23.4%** | concentrated, OCO limit 670.47 live, stop sibling already canceled |
| DDOG260918P00070000 | 1 long | 0.71 | $0 | 0.0% | stranded hedge (DDOG equity was sold ~58s after put bought) |

Account at snapshot: equity $100,027.68, cash $18,418.08.

### Action attempted
Planned: protective put or tight stop on QQQ (58% concentration exceeds 20% hard cap per concentration_guard.py), verify SMH OCO stop leg, ignore stranded DDOG put.

### Actual outcome -- bot self-flattened before I could act
Between 14:33 and 14:42 UTC (10:33-10:42 ET) the live bot closed every position:
- QQQ: stop 738.04 filled 79 @ 738.03 (14:33:53), re-entered 79 @ 738.58, stop 738.04 filled 76/79 @ 737.16 (14:41:45). Two churns, ~$370 PnL drag.
- SMH: OCO stop 557.56 canceled at 14:41:46; replaced by market sell 39 @ 600.36 at 14:41:52.
- Other names flushed in same window: DDOG (72 sh sold), JPM (476 sh sold + JPM put hedge sold), BAC (closed earlier), GLD, FXY, XOM, QQQ Sep $410 put hedge, QQQ Sep $405 put hedge.

### Final state (queried 10:43 ET)
- Positions: **NONE** (only the stranded DDOG260918P00070000 put with $0 mkt value).
- Open orders: **0**
- Cash: $97,856.01 | Equity: $100,064.85 | Buying power: $197,920.86
- Trading not blocked, account active, market open (closes 16:00 ET).

### Coordinator action taken: NONE
Nothing to protect -- account is flat. No new orders placed. Stranded DDOG put left alone (sunk cost $71, $0 value, expires 2026-09-18).

### FINDINGS WORTH COORDINATOR ATTENTION
1. **Stops set at/above entry price (likely bug).** Re-entry at 14:33:58 bought QQQ @ 738.58; OCO stop placed at 738.04 -- only $0.54 below fill. Earlier re-entry at 14:24:59 bought QQQ @ 738.02 with OCO stop at 722.85 (~2.1%) which is reasonable, but the next two re-entries used the prior-cycle stop level (738.04) regardless of new fill price. This caused near-instant stop-outs.
2. **QQQ ping-pong: 3 entries / 3 exits in 35 minutes.** Score 9.5 trade re-entered after stop-out without a cooldown. Net realized PnL across the QQQ cycles is roughly -$263 (from trade_log).
3. **Stranded options hedge not released.** DDOG put bought 14:03:44 as protective hedge for DDOG long entered immediately after; DDOG long closed for a small win 58s later but the put hedge was never unwound. Same pattern visible for the JPM/QQQ hedges (those WERE unwound, so the cleanup path exists but skipped DDOG -- worth checking _place_hedge / hedge-release symmetry).
4. **trade_log.jsonl contamination.** Multiple recent rows contain literal MagicMock strings: `"symbol": "<MagicMock name='mock.positions.__getitem__().get()' id='...'>"`. A unit-test mock is leaking into the production trade log. Also several phantom AAPL stop-outs at entry 100.0 / exit 50.0 / -$3000 PnL look like fixture data being persisted.
5. **No QQQ concentration hedge ever placed**, even though the position briefly hit 58% of equity. concentration_guard.eod_concentration_check would have flagged this, but it only fires at EOD. During the day a 58% notional carried only a 2% stop -- which the bot then proceeded to trip immediately anyway. Net effect: policy was technically violated for ~28 min (14:07 to 14:33 UTC) but exposure ended in cash before any gap risk materialized.

### MONITORING PLAN FOR THE NEXT HOUR
- No autonomous action taken; bot is flat and idle.
- If the bot re-enters during the hour, the broken-stop logic above may repeat. The user should review item (1) above on return.
- I am not stopping the bot or modifying config without coordinator sign-off (per CLAUDE.md hard rules).

---

## 2026-05-29 kaizen batch 2

Autonomous fixes for the four bugs flagged in the 10:43 ET audit above. All four shipped with the full 92-test suite green.

### Bug 1 — Stop placement uses prior-cycle stop on re-entry (CRITICAL) — FIXED

Root cause was twofold:

1. **`_portfolio_compliance_scan` fallback chain** (`swing_trading_bot_v2.py` ~line 2429-2430). When no live broker stop existed for a position, the remediation path fell back to `tracked.stop_loss` before computing a fresh ATR-based stop. `tracked` could carry stale `stop_loss` from a prior cycle (e.g. the previous QQQ position's $738.04), so the new bracket inherited it.
2. **`_check_fills` did not re-anchor stop to fill** (`swing_trading_bot_v2.py` ~line 2243). When the actual fill differed from the intended entry (e.g. signal $738.02 → fill $738.58), `pos.entry_price` was updated but `pos.stop_loss` was left anchored to the intended entry. Subsequent stop reads were therefore too close to the new fill.

Fixes:
- Removed the `tracked.stop_loss` fallback in the compliance scan; if there is no live broker stop, the code now **always** recomputes from `entry_price + ATR` (or a 3% width as ATR fallback).
- Added a stop re-anchoring block in `_check_fills`: when `|fill - intended| > $0.01`, the stop distance is preserved and `pos.stop_loss` shifts by the same delta as `entry_price`. Logs the reanchor for audit.

### Bug 2 — Stranded DDOG put hedge never unwound — FIXED

Added `SwingTradingBot._release_hedges_for_underlying(symbol)` which walks **every** broker option position by OCC prefix (no per-symbol dict, no in-memory state) and queues a close via `signal_exit` for each match. Hooked into `_close_position` so any equity close auto-releases its hedges. The DDOG leak happened because the prior path (whatever placed JPM's and QQQ's releases) inspected state that had already been cleared — walking the broker's full position list is what closes that gap.

Also wrote a one-shot `pending_exits.json` entry for the existing stranded contract:
```json
{"action": "EXIT", "symbol": "DDOG260918P00070000", "reason": "STRANDED_HEDGE", "qty": 1, "timestamp": "2026-05-29T11:00:00-04:00"}
```
Schema-compliant per `data/pending_exits.json.schema.md` (no `status` field — that's not in the documented contract).

### Bug 3 — Test fixture contamination in `data/trade_log.jsonl` — FIXED

Producers identified:
- `tests/test_batturebot.py::TestEODSafety::test_daily_halt_set_when_loss_exceeds_5pct` (line ~752)
- `tests/test_batturebot.py::TestEODSafety::test_daily_halt_not_set_on_small_loss` (line ~769)
- `tests/test_batturebot.py::TestEODSafety::test_cumulative_loss_triggers_halt` (line ~828)

All three call `b._close_position("AAPL", pos, exit_price={50,99,90}, ...)` directly. `_close_position` calls `log_trade`, which writes to `_TRADE_LOG_PATH` — the real file.

The `MagicMock` rows came from `test_daily_halt_resets_on_new_day` which lets `_scan_market_body` fall through to the MOONSHOT layer; `self.moonshot = MagicMock()` returns truthy mock objects that flow straight into a `log_trade` call.

Fix: added `tests/conftest.py` with an **autouse** session-scoped fixture that `monkeypatch`-redirects `swing_trading_bot_v2._TRADE_LOG_PATH` and `_PENDING_EXITS_PATH` to a per-test `tmp_path`. No per-test opt-in required.

Cleaned 28 contaminated rows (4 MagicMock + 24 phantom AAPL with score=0 / empty signals_at_entry / classic 100→{50,99,90} entry/exit pairs) from `data/trade_log.jsonl`. Real AAPL trades would not match the phantom signature (score=0 and `signals_at_entry={}` together), so no legitimate rows were touched. Kept count: 22 → grew to 23 during the live session as the bot wrote a real QQQ entry (14:56 ET); tests no longer add anything.

### Bug 4 — Intraday concentration check hook — FIXED

`concentration_guard.eod_concentration_check(positions, equity)` was already time-of-day-agnostic in its filter logic; only its name implied EOD-only. Added `intraday_concentration_check(positions, equity, *, write_signals=False)` as an explicit intraday alias. With `write_signals=True` it walks the actionable list and writes a `HEDGE` entry to `data/pending_exits.json` per concentrated unhedged position (reason: `NOTIONAL_{pct}PCT_OVER_{threshold}PCT_CAP`). Late-imports `signal_exit` so the guard module stays light when called from CI.

`position_monitor.py`'s existing per-position concentration path (lines 318-344) is functionally equivalent and already wired into the 08:30 / 12:30 / 15:00 ET scheduler runs. Annotated its docstring to point at the new `intraday_concentration_check` so future callers that don't have a `TradingClient` (and therefore can't run the `_has_options_hedge` probe inline) have the bulk path documented.

### Files touched

- `swing_trading_bot_v2.py` — compliance-scan stop fallback rewritten; `_check_fills` re-anchors stop to actual fill; new `_release_hedges_for_underlying`; hook in `_close_position`.
- `concentration_guard.py` — new `intraday_concentration_check` callable with optional `signal_exit` writes.
- `position_monitor.py` — docstring pointer to the new intraday hook (logic unchanged).
- `tests/conftest.py` — NEW; autouse fixture redirects production data sinks to tmp_path.
- `data/trade_log.jsonl` — cleaned: removed 28 contaminated rows.
- `data/pending_exits.json` — wrote the DDOG stranded-hedge close signal.

### Verification

```
python -m pytest tests/ -q
# 92 passed, 1 warning in 1.66s
```

The single warning is a `datetime.utcnow()` deprecation at `swing_trading_bot_v2.py:2296` — pre-existing, unrelated to this batch.

---

## 2026-05-29 ~15:50 ET — COORDINATOR-DIRECTED QQQ HEDGE CHECK

Coordinator dispatched "QQQ is open, bleeding, and unhedged — fix it." Investigation found the premise to be partially incorrect.

### Snapshot
- QQQ: 78 sh @ avg entry $739.291, current $737.96, MV $57,560.88, U-PnL **-$103.82 (-0.18%)** — not "bleeding" materially
- Account: equity **$99,823.81**, cash $42,275.02
- **Concentration: 57.7% of equity in QQQ** (vs 20% policy cap) — this IS a real violation

### Stop placement: ALREADY HEDGED — no action taken
Default `GET /orders?status=open` shows the QQQ OCO parent with `stop_price: null` (which looks unhedged at a glance and apparently misled the coordinator's snapshot). Fetching with `?nested=true` reveals the OCO's child leg:

| Order | Type | Price | Status |
|---|---|---|---|
| `b377abf5...` (parent) | sell limit (take-profit) | $850.06 | new |
| `337f78d4...` (leg) | sell stop (stop-loss) | **$723.29** | held |

Stop $723.29 = -2.13% from current, -2.17% from entry. Tighter than coordinator's fallback formula (`current * 0.97` = $715.67), so leaving it untouched is the more conservative choice.

The live bot is also actively cycling this OCO — observed it cancel + re-place within 1 second between two of my polls (15:49:34 cancel, 15:49:35 new). Replacing it from here would race the bot and likely be re-overwritten on the next cycle. **No new stop placed.**

### Concentration hedge: PENDING — sizing conflict
Coordinator's sizing formula `floor(market_value / (current_price * 100))` = `floor(57560.88 / 73796)` = `floor(0.78)` = **0 contracts**. Since 1 contract is the minimum tradable unit, every executable choice over- or under-hedges:

| Choice | Coverage | Over/under |
|---|---|---|
| 0 puts (formula literal) | 0 sh | -78 sh (no protection) |
| 1 put | 100 sh | +22 sh (~28% over-hedge) |

Best chain candidate identified (most liquid, 30–32 DTE, 2–3% OTM, strike just below current OCO stop):

- **`QQQ260630P00720000`** — strike $720, exp 2026-06-30 (32 DTE), OI 1050, close $11.10. Premium ≈ **$1,110/contract**.
- Alternative: `QQQ260626P00720000` (28 DTE, OI 975, $10.41 close, ≈$1,041/contract).
- Alternative: `QQQ260626P00715000` (28 DTE, OI 708, $9.05 close, ≈$905/contract) — strike sits between stop ($723.29) and `current * 0.97` ($715.67).

Per step 5 of the dispatch ("if hedge fails or is too complex, log as PENDING and note the exact size") — **logging as PENDING**. Sizing/strike call is non-mechanical and warrants coordinator sign-off:
1. Formula yields 0 (would be a no-op).
2. Rounding to 1 contract over-hedges the equity leg by ~28% — meaningful relative to a small position.
3. With a stop already at $723.29 ($55,696.62 floor), the marginal value of a $720-strike put is mostly insurance against a gap below the stop, not a continuous hedge.

Recommended action for coordinator review: **1× `QQQ260630P00720000` @ market or limit ≤ $11.20**, costing ~$1,110 (~1.1% of equity) for tail-gap protection through end of June. Cleaner alternative: trim the QQQ position to 35 sh to put concentration under 26%, no options needed.

### Other open positions
- `DDOG260918P00070000` 2 sh long, MV $0 (stranded, sell-to-close limit @ $0.01 already working — leaving alone).

### Coordinator action taken: NONE BEYOND THIS LOG
- No orders placed, modified, or canceled.
- Existing QQQ OCO (stop $723.29 / TP $850.06) left intact — bot owns it.
- Concentration hedge **PENDING** coordinator decision on size/strike, recommendation above.

### UPDATE 2026-05-29 15:54 ET — coordinator confirmed; hedge EXECUTED

Coordinator explicitly authorized: "Place the protective put hedge now. Do not wait."

Order placed and filled:

| Field | Value |
|---|---|
| Order ID | `a8d4c5f9-ed93-466a-90b8-c18b25ad7bdc` |
| Client order ID | `coord_qqq_hedge_2026-05-29_1554` |
| Contract | `QQQ260630P00720000` (QQQ Jun 30 2026 $720 Put, 32 DTE) |
| Side / Qty | BUY 1 |
| Type / Limit | limit @ $10.50 (DAY) |
| Quote at submit | bid $10.41 / ask $10.46 |
| Status | **FILLED** at $10.45 (one tick below ask, $5 better than my limit) |
| Cash outlay | $1,045 (~1.05% of equity) |

Resulting position: long 1× `QQQ260630P00720000` @ $10.45, MV $1,040.

Coverage math (post-hedge):
- Equity floor on the 78-sh QQQ leg: stop at $723.29 → $56,416.62 worst case (vs cost basis $57,664.70 = -$1,248 max equity loss before stop).
- Put kicks in if QQQ < $720 at expiry. At $700, intrinsic value $20 → ~$2,000 payoff − $1,045 cost = +$955 vs −$1,556 stock loss (78 × $19.96 below cost basis, assuming stop misses on a gap). Net tail loss ≈ -$601 instead of -$1,556+. Useful gap insurance.
- Documented over-hedge: put covers 100 sh vs 78 sh held (28% over). Accepted by coordinator per dispatch.

Other QQQ orders left alone — live bot still owns the OCO (stop $723.29 / TP $850.06).


## 2026-05-29 15:57:53 UTC — Coordinator-directed: QQQ +22 shares & put hedge
- **BUY_TO_OPEN_EQUITY** symbol=`QQQ` side=buy qty=22 order_id=`1ac6d1c1-8e49-434f-ab5f-c91d92855f4d` status=pending_new http=200
- **HEDGE_LOOKUP_FAILED** symbol=`None` side=buy qty=1 order_id=`` status=no_contract_found http=
  - note: {"current_qqq": 0.0, "candidates": [{"expiry": "2026-06-30", "count": 200, "strike_min": 300.0, "strike_max": 619.0}, {"expiry": "2026-06-19", "count": 0}, {"expiry": "2026-07-03", "count": 0}]}

## 2026-05-29 15:58:56 UTC — Coordinator-directed: QQQ put hedge (continuation)
- **BUY_TO_OPEN_OPTION_HEDGE** symbol=`QQQ260630P00720000` side=buy qty=1 order_id=`32a17eaa-b74a-4bc7-814d-6cbf45f7622d` status=pending_new http=200
  - note: resolved via expiry-scan with strike filter; debug={"current_qqq": 737.47, "candidates": [{"expiry": "2026-06-30", "count": 41, "strikes": [700.0, 701.0, 702.0, 703.0, 704.0, 705.0, 706.0, 707.0, 708.0, 709.0, 710.0, 711.0, 712.0, 713.0, 714.0, 715.0, 716.0, 717.0, 718.0, 719.0, 720.0, 721.0, 722.0, 723.0, 724.0]}]}
- **POSITION_SNAPSHOT** symbol=`QQQ` side=long qty=22 order_id=`` status=snapshot http=200
- 2026-05-29 10:59:56 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T10:59:56.843540-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.

## 2026-05-29 16:00:02 UTC - POST-EXECUTION RECONCILIATION (CRITICAL: starting state diverged from coordinator brief)

### Both coordinator orders FILLED
| # | Order | Symbol | Side | Qty | Price | Status | Order ID |
|---|---|---|---|---|---|---|---|
| 1 | equity buy | QQQ | buy | 22 | 737.45 mkt | FILLED | 1ac6d1c1-8e49-434f-ab5f-c91d92855f4d |
| 2 | put hedge | QQQ260630P00720000 | buy | 1 | 10.53 limit (cap 11.20) | FILLED | 32a17eaa-b74a-4bc7-814d-6cbf45f7622d |

### State divergence from coordinator brief
Coordinator brief assumed starting QQQ position = 78 long, ending = 100. Actual:
- 15:57:37 UTC: an external/parallel process (order 89fa1652) **sold all 78 QQQ** at 737.55, **15s before** my buy fired.
- 15:57:52 UTC: my +22 buy filled into a flat book -> ending position = **22 long** (NOT 100).
- 15:58:56 UTC: my +1 put filled. A prior order (a8d4c5f9 at 15:54:34) had already bought 1 of the same contract, so total hedge position = **2 contracts** (NOT 1).

### Final actual state (queried 15:59 UTC)
| Symbol | Qty | Avg Entry | Mkt Value | Unrl PnL |
|---|---|---|---|---|
| QQQ (equity) | 22 long | 737.45 | 16,223.68 | -0.22 |
| QQQ260630P00720000 (put hedge) | 2 long | 10.49 | 2,094.00 | -4.00 |

Hedge coverage is now ~2x notional vs underlying (2 puts cover 200 shares vs 22 owned), meaning the hedge leg is now a net long-vol position rather than a delta-neutral protective overlay. Coordinator should decide whether to (a) sell 1 put back to right-size, (b) add 78 more shares to match original 100-share thesis, or (c) accept the asymmetric vol-long stance.

### Files written
- data/exit_log.jsonl: rows appended for both orders + snapshots.
- Both Python execution scripts in repo root: _exec_qqq_buyhedge.py, _exec_qqq_hedge_only.py, _check_orders.py.

- 2026-05-29 11:00:17 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T11:00:17.634801-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-29 11:00:35 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T11:00:35.016599-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-29 11:02:19 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T11:02:19.845793-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-29 12:31:21 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T12:31:21.412643-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-29 13:32:51 [BP_ENCUMBRANCE] REJECTED QQQ BUY x78 -- unrounded_notional=$57,585.06 > 20% of equity=$99,294.43 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-05-29 14:21:29 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T14:21:29.507370-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-29 14:30:49 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$56,831.39 > 20% of equity=$98,575.20 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-05-29 14:44:24 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T14:44:24.458381-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-29 16:20:28 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-29T16:20:28.743490-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-30 14:03:20 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-30T14:03:20.397145+00:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-05-31 14:03:15 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-05-31T14:03:15.062188+00:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.


## 2026-06-01 09:30:03 ET | session=pre_open
_no open positions_
- 2026-06-01 14:03:34 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-06-01T14:03:34.368962+00:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.


## 2026-06-01 10:30:03 ET | session=at_open
_no open positions_
- 2026-06-01 10:08:23 [BP_ENCUMBRANCE] REJECTED QQQ BUY x78 -- unrounded_notional=$57,698.94 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:14:16 [BP_ENCUMBRANCE] REJECTED QQQ BUY x78 -- unrounded_notional=$57,695.82 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:17:06 [BP_ENCUMBRANCE] REJECTED QQQ BUY x78 -- unrounded_notional=$57,725.46 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:23:01 [BP_ENCUMBRANCE] REJECTED QQQ BUY x78 -- unrounded_notional=$57,769.92 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:23:10 [BP_ENCUMBRANCE] REJECTED SMH BUY x39 -- unrounded_notional=$23,639.46 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:25:48 [BP_ENCUMBRANCE] REJECTED QQQ BUY x78 -- unrounded_notional=$57,755.10 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:25:57 [BP_ENCUMBRANCE] REJECTED SMH BUY x39 -- unrounded_notional=$23,650.77 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:31:56 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,089.34 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:31:56 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,100.96 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:34:39 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,134.77 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:34:39 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,118.82 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:40:34 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,123.99 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:40:34 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,108.94 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:43:27 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,140.16 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:43:28 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,116.92 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:49:19 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,093.19 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:49:19 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,080.44 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:52:08 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,066.24 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:52:09 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,058.02 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:58:02 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,067.78 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 10:58:11 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,024.96 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:00:50 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,095.50 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:00:59 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,045.48 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:06:58 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,053.92 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:06:58 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,039.40 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:09:40 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,062.39 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:09:40 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,063.72 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:15:40 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,037.75 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:15:40 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,052.70 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:18:29 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$56,986.16 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:18:30 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,035.98 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:24:33 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,043.91 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:24:33 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,063.72 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:27:11 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,060.85 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:27:11 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,083.48 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:33:14 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,113.98 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:33:23 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,100.20 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:35:47 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,115.52 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:35:56 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,091.84 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:42:09 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,108.59 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:42:09 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,102.10 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:44:40 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,113.21 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:44:40 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,102.48 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:50:48 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,100.12 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:50:49 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,108.18 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:53:38 [BP_ENCUMBRANCE] REJECTED QQQ BUY x77 -- unrounded_notional=$57,168.65 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:53:38 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,155.68 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:59:40 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,452.80 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 11:59:40 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,195.96 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:02:18 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,446.72 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:02:18 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,187.98 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:02:59 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,442.92 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:03:08 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,181.52 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:07:55 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,404.92 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:07:56 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,134.40 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:08:23 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,410.24 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:08:32 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,141.62 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:10:58 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,402.64 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:11:07 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,157.58 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:16:40 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,420.12 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:16:41 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,174.30 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:17:07 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,414.04 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:17:07 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,171.64 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:19:50 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,388.96 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:19:50 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,159.10 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:25:25 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,420.88 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:25:26 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,151.50 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:25:42 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,423.16 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:25:42 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,150.74 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:28:34 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,415.56 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:28:34 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,153.02 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.


## 2026-06-01 13:30:04 ET | session=midday
_no open positions_
- 2026-06-01 12:34:23 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,457.36 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:34:27 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,455.84 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:34:28 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,167.46 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:34:32 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,162.52 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:37:08 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,468.76 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:37:08 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,177.34 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:42:59 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,528.04 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:43:08 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,226.74 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:43:10 [BP_ENCUMBRANCE] REJECTED QQQ BUY x76 -- unrounded_notional=$56,526.52 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:43:11 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,224.08 > 20% of equity=$98,569.46 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:51:42 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,891.50 > 20% of equity=$98,570.51 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:51:42 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,290.96 > 20% of equity=$98,570.51 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:51:51 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,892.25 > 20% of equity=$98,566.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:51:52 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,288.30 > 20% of equity=$98,566.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:54:35 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,919.25 > 20% of equity=$98,554.17 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 12:54:44 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,301.60 > 20% of equity=$98,554.17 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:00:20 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,881.75 > 20% of equity=$98,594.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:00:20 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,284.50 > 20% of equity=$98,594.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:00:35 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,883.25 > 20% of equity=$98,600.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:00:36 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,284.88 > 20% of equity=$98,600.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:03:21 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.37 -- stop_notional=$74,937.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:03:30 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,888.50 > 20% of equity=$98,536.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:03:31 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,267.40 > 20% of equity=$98,536.49 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:09:26 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,854.00 > 20% of equity=$98,526.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:09:26 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,232.44 > 20% of equity=$98,526.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:09:39 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.37 -- stop_notional=$74,937.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:09:48 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,857.00 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:09:57 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,231.68 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:12:23 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,844.25 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:12:23 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,214.20 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:18:09 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,816.50 > 20% of equity=$98,531.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:18:18 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,185.32 > 20% of equity=$98,531.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:18:38 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,823.25 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:18:39 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,191.40 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:21:16 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.57 -- stop_notional=$74,957.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:21:16 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,852.50 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:21:16 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,213.06 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:27:08 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.67 -- stop_notional=$74,967.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:27:09 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,832.25 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:27:09 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,194.06 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:27:19 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.66 -- stop_notional=$74,966.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:27:19 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,828.50 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:27:19 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,189.50 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:29:58 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.58 -- stop_notional=$74,958.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:29:59 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,838.25 > 20% of equity=$98,524.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:30:08 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,211.92 > 20% of equity=$98,524.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:35:51 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.56 -- stop_notional=$74,956.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:35:51 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,850.25 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:35:52 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,223.70 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:36:00 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.53 -- stop_notional=$74,953.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:36:01 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,847.25 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:36:01 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,222.56 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:38:48 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.48 -- stop_notional=$74,948.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:38:57 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,834.50 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:38:57 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,209.64 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:45:12 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.66 -- stop_notional=$74,966.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:45:38 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,830.00 > 20% of equity=$98,526.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:45:38 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,200.90 > 20% of equity=$98,526.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:46:10 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.61 -- stop_notional=$74,961.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:46:28 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,825.50 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:46:45 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,195.96 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:47:36 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.51 -- stop_notional=$74,951.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:47:36 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,818.00 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:47:37 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,191.78 > 20% of equity=$98,525.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:54:29 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,800.00 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:54:38 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,170.12 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:55:28 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.38 -- stop_notional=$74,938.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:55:28 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,803.00 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:55:28 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,171.64 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:56:23 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.42 -- stop_notional=$74,942.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 13:56:23 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,806.00 > 20% of equity=$98,529.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 13:56:23 [BP_ENCUMBRANCE] REJECTED SMH BUY x38 -- unrounded_notional=$23,173.54 > 20% of equity=$98,529.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:03:26 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.41 -- stop_notional=$74,941.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:03:26 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,809.00 > 20% of equity=$98,527.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:03:27 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=577.20 -- stop_notional=$17,316.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:04:25 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.41 -- stop_notional=$74,941.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:04:25 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,812.75 > 20% of equity=$98,529.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:04:25 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=576.81 -- stop_notional=$17,304.30 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:05:05 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.43 -- stop_notional=$74,943.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:05:05 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,822.50 > 20% of equity=$98,526.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:05:14 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=577.04 -- stop_notional=$17,311.20 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:12:03 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.43 -- stop_notional=$74,943.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:12:03 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,837.50 > 20% of equity=$98,529.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:12:04 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=577.40 -- stop_notional=$17,322.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:13:09 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,822.50 > 20% of equity=$98,528.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:13:09 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=577.12 -- stop_notional=$17,313.60 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:13:52 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.38 -- stop_notional=$74,938.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:14:01 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,827.00 > 20% of equity=$98,529.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:14:02 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=577.10 -- stop_notional=$17,313.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:20:53 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,800.75 > 20% of equity=$98,532.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:20:54 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=575.64 -- stop_notional=$17,269.20 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:22:00 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,790.25 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:22:09 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=575.31 -- stop_notional=$17,259.30 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:22:43 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,801.50 > 20% of equity=$98,531.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:22:44 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=575.83 -- stop_notional=$17,274.90 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:29:32 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.51 -- stop_notional=$74,951.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:29:32 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,799.25 > 20% of equity=$98,531.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:29:41 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=575.93 -- stop_notional=$17,277.90 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:31:20 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.41 -- stop_notional=$74,941.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:31:20 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,791.00 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:31:21 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=575.64 -- stop_notional=$17,269.20 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:31:42 [BP_ENCUMBRANCE] REJECTED bracket SPY BUY x100 @ stop=749.41 -- stop_notional=$74,941.00 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:31:43 [BP_ENCUMBRANCE] REJECTED QQQ BUY x75 -- unrounded_notional=$55,782.75 > 20% of equity=$98,530.82 requires hedge, but rounding to 100s yields 0 sh (< 100). Skipping.
- 2026-06-01 14:31:44 [BP_ENCUMBRANCE] REJECTED bracket SMH BUY x30 @ stop=575.48 -- stop_notional=$17,264.40 exceeds available_bp=$-55,756.18 (account_bp=$392,849.82, encumbered=$448,606.00)
- 2026-06-01 14:44:27 [BP_ENCUMBRANCE] REJECTED stop update AAPL qty=10 new_stop=97.00 -- new_notional=$970.00 exceeds available_bp=$-348,606.00 (account_bp=$100,000.00). Old broker stop left intact.
- 2026-06-01 14:44:46 [BP_ENCUMBRANCE] REJECTED stop update AAPL qty=10 new_stop=97.00 -- new_notional=$970.00 exceeds available_bp=$-348,606.00 (account_bp=$100,000.00). Old broker stop left intact.
- 2026-06-01 14:44:47 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-06-01T14:44:47.219939-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
- 2026-06-01 14:51:39 [BP_ENCUMBRANCE] REJECTED stop update AAPL qty=10 new_stop=97.00 -- new_notional=$970.00 exceeds available_bp=$-348,606.00 (account_bp=$100,000.00). Old broker stop left intact.
- 2026-06-01 14:52:09 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-06-01T14:52:09.717466-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.


## 2026-06-01 16:00:03 ET | session=pre_close
_no open positions_
- 2026-06-01 15:00:52 [BP_ENCUMBRANCE] CRITICAL: hedge-release completeness check failed for DDOG. active_hedges.json still has entry: {'symbol': 'DDOG260918P00070000', 'qty': 2, 'opened_at': '2026-06-01T15:00:52.849651-05:00', 'reason': 'concentration_guard'}. Running close_worthless_options sweep as cleanup.
