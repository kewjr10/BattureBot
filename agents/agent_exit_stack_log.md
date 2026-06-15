# Exit Stack Coherence Review — EXIT_COHERENCE_2026-06-15

## Task 1: Exit Mechanism Map

Every exit path in `swing_trading_bot_v2.py` `monitor_positions()`, in evaluation order:

| Priority | Exit Mechanism | Trigger | Broker Action | Lines |
|----------|---------------|---------|---------------|-------|
| 1 | **INTRADAY_TRAIL** | `close` ≤ `peak × (1 - 0.01)` and `peak > entry` | `_force_exit_position` → cancel OCO, market sell (RTH) / MOO (after hours) | 7462–7530 |
| 2 | **SAME_DAY_PROFIT_LOCK** | hold_days=0, ≥15:30 ET, gain ≥ 0.5% | `_force_exit_position` → cancel OCO, market sell | 7537–7575 |
| 3 | **OVERNIGHT_HOLD_GATE** | hold_days=0, ≥15:45 ET, gain < 3% OR below EMA50 | `_force_exit_position` → cancel OCO, market sell | 7577–7619 |
| 4 | **Breakeven trail** | +2% gain → stop trailed to entry | `_update_stop_order` → cancel+replace broker stop | 7698–7707 |
| 5 | **Time stop** | hold_days ≥ 30 (TIME_STOP_DAYS) | `_force_exit_position` → cancel OCO, market sell | 7641–7647 |
| 6 | **Dead money** | hold_days = 3, no move from entry | `_force_exit_position` → cancel OCO, market sell | 7649–7658 |
| 7 | **Same-day below-threshold** | hold_days=0, ≥15:30 ET, loss ≥ 3% (default OFF) | `_force_exit_position` → cancel OCO, market sell | 7660–7696 |
| 8 | **Graduated trail stop** | `close ≤ highest_close × (1 - trail_pct)` where trail_pct = 12%/8%/5% | `_force_exit_position` (when grad > broker stop) / `_close_position` (when broker stop tighter) | 7721–7744 |
| 9 | **Hard stop (ATR)** | `close ≤ pos.stop_loss` (broker's resting GTC stop) | `_close_position` (bookkeeping only — broker already filled) | 7721–7744 |
| 10 | **Take-profit 12%** | `high ≥ pos.take_profit_full` (broker's resting limit) | `_close_position` (bookkeeping only — broker already filled) | 7746–7750 |

### Separate from monitor_positions:
- **`_reconcile_stop_fills()`**: Runs BEFORE monitor loop. Detects broker-side stop fills (intrabar wicks) that the daily-close check would miss. Calls `_close_position` (bookkeeping only — broker already executed).
- **`_portfolio_compliance_scan()`**: Periodic sweep that ensures every position has stop+TP via OCO. Cancels stale orders and re-submits OCO.
- **Broker OCO (mechanical)**: The broker holds a GTC OCO bracket (stop + TP). This executes intraday independently of the bot. The bot reconciles via `_reconcile_stop_fills` and the daily-bar monitor.

## Task 2: Conflicts Found

### CRITICAL: Bot-initiated exits called `_close_position` (bookkeeping only) without placing broker orders or canceling OCO

**Root cause**: `_close_position` is deliberately designed to place NO broker orders (per its docstring, line 4716-4717: "_close_position places NO broker order"). This is correct for broker-initiated exits (stop fills), but WRONG for bot-initiated exits where the broker hasn't executed the trade.

**Affected exit paths (all PRE-FIX):**

| Exit | Impact |
|------|--------|
| INTRADAY_TRAIL (during RTH) | Position removed from tracking, NO market order sent, OCO still live. Position remains open at broker. |
| INTRADAY_TRAIL (after hours) | MOO placed but OCO not canceled. Double-exit risk: MOO fills at open AND OCO stop fires on same gap. |
| SAME_DAY_PROFIT_LOCK | Position removed, no broker close, OCO still active. |
| OVERNIGHT_HOLD_EXIT | Position removed, no broker close, OCO still active. |
| Time stop (day 30) | Position removed, no broker close, OCO still active. |
| Dead money (day 3) | Position removed, no broker close, OCO still active. |
| Graduated trail stop | When grad trail > broker stop, position removed but broker stop hasn't filled. |

### SECONDARY: Double-exit risk on race condition

Even with the OCO cancel fix, a race exists:
1. Bot sends cancel_order_by_id for OCO stop
2. BEFORE cancel processes, broker fills the OCO stop (fast market gap)
3. Bot sends market sell → position now SHORT

**Fix**: `_force_exit_position` checks `broker.get_positions()` AFTER cancel and BEFORE market order. If broker position is already flat (OCO stop filled in the meantime), skips market order.

## Task 3: Fixes Applied

### New methods added to `SwingTradingBot`:

1. **`_cancel_exit_orders(symbol, pos)`** (line 6000)
   - Cancels tracked stop leg (`pos.stop_order_id`)
   - Cancels tracked TP leg (`pos.tp_order_id`)
   - Sweeps all remaining exit-side broker orders (catches compliance-placed OCO legs whose IDs diverged from tracked IDs)
   - Releases margin_ledger reservations
   - Best-effort: logs warnings, never raises

2. **`_force_exit_position(symbol, pos, exit_price, exit_reason, time_in_force="day")`** (line 6067)
   - Calls `_cancel_exit_orders` to prevent double-execution
   - Checks `broker.get_positions()` to verify position still exists (prevents accidental short on race)
   - Places market order (or MOO with `time_in_force="opg"`)
   - Calls `_close_position` for bookkeeping
   - Returns `True`/`False` — on failure, position stays tracked for compliance to re-arm

### Exit sites updated:

All bot-initiated exit paths changed from `self._close_position(...)` to `self._force_exit_position(...)`:
- INTRADAY_TRAIL: Consolidated RTH market order and after-hours MOO into single `_force_exit_position` call with `time_in_force` parameter
- SAME_DAY_PROFIT_LOCK
- OVERNIGHT_HOLD_EXIT
- Time stop
- Dead money
- Same-day below-threshold (default OFF)
- Graduated trail stop (only when `grad_trail > broker_stop`; hard stop path stays as `_close_position` since broker already filled)

Broker-initiated exits (`_reconcile_stop_fills`, hard `stop_loss`, `full_tp`) remain as `_close_position` — correct, since broker already executed.

## Task 4: Stress Test Results

35 tests in `tests/test_exit_stack_coherence.py`, all passing:

### Force-exit mechanics (5 tests):
- ✅ Cancel stop + TP BEFORE market sell
- ✅ Short positions buy-to-cover (correct side)
- ✅ Skip market order if broker already flat (prevents accidental short)
- ✅ Return False on broker order failure (position stays tracked)
- ✅ MOO time_in_force="opg" for after-hours exits

### Cancel-exit mechanics (3 tests):
- ✅ Cancel tracked stop and TP legs
- ✅ Sweep untracked orphan orders
- ✅ Tolerate cancel failure (already-filled orders)

### Priority order (2 tests):
- ✅ Trailing stop evaluates before profit lock
- ✅ Profit lock (15:30) evaluates before overnight gate (15:45)

### 20 Price Scenarios:
| # | Scenario | Expected Exit | Result |
|---|----------|--------------|--------|
| S01 | Gap up +3%, reversal | trailing_stop | ✅ OCO canceled, market sell |
| S02 | Gap down through ATR stop | stop_loss | ✅ Bookkeeping only (broker filled) |
| S03 | Slow grind, trail ratchets 3× | trailing_stop | ✅ OCO canceled, market sell |
| S04 | Spike +5% then crash | trailing_stop | ✅ Catches at 1% from peak |
| S05 | Steady rise to 12% TP | full_tp | ✅ Bookkeeping only (broker filled) |
| S06 | Same-day +1% at 15:30 | same_day_profit_lock | ✅ OCO canceled, market sell |
| S07 | Same-day -0.5% at 15:30 | (no exit) | ✅ Below 0.5% threshold |
| S08 | +2.5% at 15:45, below EMA50 | overnight_hold_exit | ✅ OCO canceled, market sell |
| S09 | +4% at 15:45, above EMA50 | (hold overnight) | ✅ Above 3% threshold |
| S10 | Day 3, flat at entry | dead_money | ✅ OCO canceled, market sell |
| S11 | Day 30 | time_stop | ✅ OCO canceled, market sell |
| S12 | +8% peak, retrace to +7.5% | (no trail fire) | ✅ Only 0.5% from peak (<1%) |
| S13 | +8% peak, retrace to +6.9% | trailing_stop | ✅ 1.1% from peak (>1%) |
| S14 | After-hours trail fire | trailing_stop (MOO) | ✅ tif="opg" |
| S15 | Trail fires, ORDER_HALT | (no exit) | ✅ Position stays tracked |
| S16 | Grad trail > broker stop | grad_trail_stop | ✅ force_exit (broker stop not filled) |
| S17 | Broker stop tighter | stop_loss | ✅ Bookkeeping only (broker filled) |
| S18 | +0.3% at 15:30 | (no exit) | ✅ Below 0.5% min |
| S19 | +2%, breakeven arm, drop | break_even_stop | ✅ Broker stop at entry |
| S20 | Trail exit re-entry | trailing_stop | ✅ Re-entry allowed |

### Double-exit prevention (3 tests):
- ✅ All cancel calls precede the market order
- ✅ No accidental short when broker already flat
- ✅ Cancel failure doesn't block market order

### Short-side (2 tests):
- ✅ Short trailing stop buys-to-cover
- ✅ Short graduated trail force-exits correctly
