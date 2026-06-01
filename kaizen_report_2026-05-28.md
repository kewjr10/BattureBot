# BattureBot Kaizen Audit — 2026-05-28

Full enterprise audit covering bug fixes, codebase cleanup, and trading edge.
Bot was LIVE in PAPER mode during the audit; no restart performed. All in-place
changes are conservative additions or defensive guards that do not alter
behavior in the current Alpaca PAPER configuration.

`python -c "import ast; ..."` validation passed after every change.

---

## PHASE 1 — Bug Audit

### CRITICAL / HIGH — Fixed in place

| # | Severity | File | Lines | Issue | Fix |
|---|----------|------|-------|-------|-----|
| 1 | HIGH (latent) | `swing_trading_bot_v2.py` | `_update_stop_order` (~1864-1895) | Calls `self.broker.cancel_order_by_id` and `submit_stop_order` without a `hasattr` guard. `SchwabBroker` (LIVE) does not implement either method, so the first trailing-stop adjustment would raise `AttributeError` and crash `monitor_positions` for that cycle. | Added `hasattr` guard that logs DEBUG and returns silently when broker lacks either method. In-memory `pos.stop_loss` is still tracked. |
| 2 | HIGH (latent) | `swing_trading_bot_v2.py` | `_place_hedge` (~1925-1950) | Calls `self.broker.submit_options_order` without a `hasattr` guard. `SchwabBroker` does not implement it, so any large-notional entry in LIVE mode would crash the entry path. | Added `hasattr` guard that logs WARNING and skips the hedge (position stays unhedged but bot doesn't crash). |

Both fixes are pure defensive guards: in the current `BROKER_MODE = "PAPER"`
configuration (`AlpacaBroker`) the new code paths are dead, so live behavior is
unchanged.

### MEDIUM / LOW — Documented, not fixed

These would benefit from a planned change while the bot is offline; not safe to
apply mid-session.

| # | Severity | File | Issue |
|---|----------|------|-------|
| 3 | HIGH | `swing_trading_bot_v2.py` `_scan_market_body` line ~1085 | `if len(self.open_positions) >= self.max_positions: return` short-circuits the entire scan body, which means **HOLD, MOONSHOT, WHEEL, FOREX, FUTURES layers are all skipped whenever the swing layer is at max positions (3).** Almost certainly unintended — those layers each have their own caps. The compliance scan still runs (it's in the outer `finally`), but the options/FX layers never see a scan cycle once swing is full. Fix: move the SWING-specific early-return inside the SWING entry loop only, and let the other layers fall through. |
| 4 | HIGH | `swing_trading_bot_v2.py` docstring + `monitor_positions` | Module docstring promises "partial exit at 6%, exit remainder at 10/12%", and `Position.half_shares` and `partial_exited` suggest a real partial-close order is placed. **It isn't.** `AlpacaBroker.place_bracket_order` only attaches a stop + the full-size 12% TP. When the bot detects partial-target on the daily high, it only flips `partial_exited = True`, moves stop to BE+0.5%, and updates the broker stop. No half-position sell order is ever placed. This is actually a reasonable "lock-in-at-target" strategy — but the docs lie about it, and any downstream consumer of `partial_exited` will be confused. Fix: either (a) place a real half-size limit at `take_profit_partial` alongside the bracket, or (b) update the docstring to say what the code actually does. |
| 5 | MEDIUM | `trade_decider.py:252`, `daily_review.py:343` | Hard-coded model `claude-opus-4-6`. Latest is `claude-opus-4-7`. If Anthropic deprecates 4-6, the macro-decision layer silently fails (returns `[]`) and the daily review writes "[Claude API error: ...]". Fix: bump to `claude-opus-4-7` after a one-off comparison of decisions on a recent scan. |
| 6 | MEDIUM | `swing_trading_bot_v2.py` `_check_fills` (~1505) | Positions with `fill_status = "pending_fill"` are upgraded only when Alpaca's `get_filled_orders` returns the order ID. If a pending order is cancelled, replaced, or never appears in the filled feed, the position stays in `pending_fill` forever and `_check_fills` keeps polling it on every 5-min scan. Fix: add a TTL (e.g. 30 min) after which a still-pending fill is dropped from `open_positions` and an alert is fired. |
| 7 | MEDIUM | `swing_trading_bot_v2.py` `monitor_positions` scale-in (~2000) | Scale-in increments `pos.position_size` by `half_shares` before placing the broker order. The exception path correctly reverts the increment, but **partial fills are not handled** — if the broker returns status `accepted` with `filled_qty < half_shares`, the bot trusts the full add. Fix: read `filled_qty` from the result and only credit the actually filled amount. |
| 8 | MEDIUM | `forex_layer.py:193-197` | Chained-ternary `broker.place_bracket_order_simple(...) if hasattr(...) else broker.place_order(...) if hasattr(...) else {...}`. `place_bracket_order_simple` is **not defined on any broker class**, so the first branch is always dead. Confusing but harmless — code falls through to `place_order`. Fix: delete the dead branch. |
| 9 | MEDIUM | `forex_layer.py:263-266`, `futures_layer.py:288-292` | Exit order placed as a fire-and-forget `... if hasattr(...) else None` statement-expression; return value (and therefore order status / failure) is discarded. The bot then logs the exit as if it succeeded and removes the position from local state. If the broker call fails, the position is silently orphaned. Fix: capture the result, check status, only delete on success. |
| 10 | LOW | `contrarian_monitor.py:781`, `execution_score.py:240` | Both modules call `load()` at module-import time, which hits disk and (for contrarian) re-populates outcomes via `yfinance`. This makes `import swing_trading_bot_v2` slow and noisy. Acceptable since the bot is long-running, but it makes unit tests of unrelated code slow. |
| 11 | LOW | `swing_trading_bot_v2.py:2540`+ | `_save_scan_artifacts` writes `macro_cache.json` with `datetime.utcnow().isoformat()` (deprecated in Python 3.12+, warns and returns naive). Switch to `datetime.now(timezone.utc).isoformat()`. |
| 12 | LOW | `swing_trading_bot_v2.py` `place_bracket_order` (in `SchwabAPI` class) ~291 | Dead code path — the `SchwabAPI` class has a `place_bracket_order` method, but the active code path (`self.broker.place_bracket_order(...)` on `AlpacaBroker`) never reaches it. SchwabAPI is now only used for market data and `get_account_balance`. Trade routing flows entirely through `broker.py`. Could be removed once SchwabBroker is the canonical LIVE path. |
| 13 | LOW | `setup_tasks.ps1:46-47` | Registers Windows tasks for `qc_loop.py` and `qc_spy_loop.py`, **but both files are now in `archive/`**. If anyone runs `setup_tasks.ps1` again the tasks will fail to launch. Update or delete the script. |
| 14 | LOW | `swing_trading_bot_v2.py:1099` | `if self.daily_start_equity <= 0:` snapshots equity once per day. If the very first scan of a day hits the fallback path (`equity <= 0` → `equity = 50_000.0`), the daily loss circuit-breaker baseline is anchored to $50k, not the real account. Subsequent scans won't update it. Fix: skip the snapshot on a fallback equity reading. |

### Logging gaps observed

- `monitor_positions` exit decisions are well-logged. Entries are well-logged. Compliance scan logs.
- `_check_fills` now logs slippage in bps (added by this audit — see Phase 3).
- HOLD / MOONSHOT / WHEEL / FOREX / FUTURES exits log at INFO. Entries log at INFO. Generally OK.
- Order *rejections* by the broker (Alpaca returning a non-2xx) are logged in `AlpacaBroker.place_bracket_order` only as a `requests.raise_for_status()` exception. The caller (`scan_market`) sees this as `result.get("status") not in accepted_statuses` and silently skips. **Recommend** adding an explicit `notifier.send_alert("ENTRY REJECTED: ...", "WARNING")` so failures are visible.

---

## PHASE 2 — Folder Cleanup

Files moved from `BattureBot/` root to `BattureBot/archive/`:

| File | Reason |
|------|--------|
| `agent_runner_tail.py` | One-off script that previously patched the tail of `agent_runner.ps1`. Hard-codes a Linux `/sessions/...` path; cannot run on Windows. Not imported anywhere. |
| `qc_master_loop.py` | QuantConnect LEAN predecessor. Not imported by any active `.py`; not referenced by any active `.ps1`. |
| `qc_runner.py` | QuantConnect LEAN predecessor. Same. |
| `qc_spy_intraday.py` | QuantConnect LEAN strategy file. Inherits from `QCAlgorithm`, not runnable locally. |
| `quantconnect_swing.py` | QuantConnect LEAN strategy file. Same. |

**Kept in root** (despite being borderline):
- `config_keyring.py` — alternative credential loader, documented as a migration template ("copy contents into config.py"). User criteria excluded "config" files.
- `setup_credentials.py` — paired setup helper for the keyring-backed credential flow. Kept by association with `config_keyring.py`.
- `positions_monitor.py` — manual operator dashboard (`python positions_monitor.py --watch 60`).
- `check_trades.py`, `quick_backtest.py`, `test_dryrun.py`, `survivorship_bias_check.py`, `qc_loop.py`, `qc_spy_loop.py` — **already** in `archive/` from prior cleanup; no action needed.

Total root `.py` count reduced from 28 → 23.

---

## PHASE 3 — Trading Edge

### What's already in place — confirmed good

| Concern | Status |
|---------|--------|
| Entry timing (no first/last 30 min) | ✅ `_is_valid_trading_time()` blocks 9:30-10:00 and 15:30-16:00 ET, and weekends. |
| ATR-based stops | ✅ `stop_dist = 1.5 * atr` in `TradeCalculator.calculate` (line 735). |
| Trailing stop | ✅ Graduated trail (20% → 15% → 10%) based on `highest_close` for longs and the symmetric "lowest_close" tracking for shorts. Stop is also moved to breakeven after +3% and to BE+0.5% after partial-target. |
| Min R/R | ✅ `MIN_RR = 2.0` hard-rejected. |
| Earnings blackout | ✅ `EarningsChecker.is_near_earnings` blocks 5 days before/after via `yfinance` calendar. |
| Score-weighted sizing | ✅ 7.5 → 1.0% risk, 7.5-8.0 → 1.5%, 8.0-8.5 → 2.0%, 8.5+ → 2.5%. |
| Max positions | ✅ `MAX_POSITIONS = 3`. |
| Daily loss limit | ✅ -5% of starting equity triggers `daily_halt = True`. (User suggested -2%; see "Recommended tightening" below.) |
| 20% notional cap per position | ✅ `notional_cap_shares = int(equity * 0.20 / entry)`; applied to combined existing+new size. |
| SPY compound filter | ✅ Only BUY in bull regime (close > EMA200, EMA20 > EMA50, within 12% of 52w high, 20d vol < 25%). |
| Macro/Claude decision layer | ✅ `ClaudeDecider` + `trade_decider.structural_filter` (technical score ≥ 7.5 required for macro candidates). |
| Macro HALT | ✅ `decider.halt_trading` short-circuits the entry loop. |
| Compliance scan | ✅ `_portfolio_compliance_scan` reconciles every open broker position against live stop + TP orders, places missing legs, optionally a hedge if notional > 15% equity. |
| 3-bar dead-money exit | ✅ Closes at day 3 if no favorable move. |
| Time stop | ✅ Closes at day 30. |
| 10% confidence threshold for displacement | ✅ A new signal must exceed the best existing holding's score by 10% to be added. |

### Edge improvements applied this session

| # | File | Change | Rationale | Risk |
|---|------|--------|-----------|------|
| E1 | `swing_trading_bot_v2.py` (constant + `scan_symbol`) | Added `MIN_PRICE = 5.0` defensive floor at scan time. | Aligns swing scan with `morning_scan.py`'s already-existing `MIN_PRICE = 5.0`. Current watchlist is all liquid large-caps so the gate fires zero times today, but acts as a guardrail against future watchlist additions and against entering a name that has crashed below $5 since the last watchlist review. | None — pure additional rejection. |
| E2 | `swing_trading_bot_v2.py` `_check_fills` | Added slippage logging in bps on every confirmed fill, flagged ADVERSE/favorable based on side. Replaces the simple "Fill confirmed: SYM @ price" log line. | The bot had **no slippage tracking at all** despite this being one of the clearest sources of edge loss in PAPER → LIVE transition. Now every fill leaves a structured `intended=… filled=… slippage=±X.Xbps (ADVERSE|favorable)` log line that can be grepped later for a slippage histogram. | None — additive logging only, no behavior change. |

### Edge improvements recommended but NOT implemented

Each of these needs a planned offline change and benchmarking against the existing strategy. Estimated impact ratings are subjective — they're back-of-envelope, not backtest-measured.

| # | Gap | Recommendation | Est. impact | Why not now |
|---|-----|----------------|-------------|-------------|
| R1 | **Cross-layer kill-switch bug (Bug #3 above).** When swing is at max positions, HOLD / MOONSHOT / WHEEL / FOREX / FUTURES are also skipped. | Move the `len(self.open_positions) >= self.max_positions: return` early-exit to be SWING-only — wrap only the SWING entry loop, then fall through to the other layer blocks. | **HIGH.** Options layers are completely dark on days when swing fills early. WHEEL premium income alone could be 1-3% monthly drag. | Changes behavior. Needs a clean restart and a sanity-check pass after the next scan. |
| R2 | **No correlation / sector cap.** Bot would happily open BUY-JPM + BUY-GS + BUY-BAC simultaneously. | Add a `MAX_PER_SECTOR = 1` (or 2) constraint at the entry-selection loop in `scan_market`. Use a small ticker→sector dict (one-off). | **MEDIUM.** Reduces tail-risk on factor blow-ups; modest impact on average performance. | Needs sector mapping for the whole watchlist + integration tests. |
| R3 | **No signal persistence gate.** Bot fires on the first 5-min scan that crosses threshold. | Track `self._previous_qualifying_signals: set[str]` and require a symbol's qualifying signal to appear in two consecutive scans before entering. | **MEDIUM.** Reduces whipsaw entries on tick-level confluence spikes. Could also suppress legitimate fast entries. | Behavior change; needs A/B. |
| R4 | **Partial-exit reality vs documentation (Bug #4).** Strategy doc says 50% at 6%, 50% at 12%; broker bracket only has full 12% TP. | Option A: place an explicit `place_limit_order(qty=half_shares, ...)` for the partial leg at entry time (mirrors what the Schwab SchwabAPI prototype tried to do). Option B: rewrite the docstring to say "stop trails to BE+0.5% at partial target; no real partial close." | **MEDIUM.** Option A locks in real partial profit (good if price hits 6% then reverses past BE+0.5%). Option B is just truth-in-advertising. | Option A changes order flow significantly. |
| R5 | **No pending-fill TTL (Bug #6).** Positions stuck in `pending_fill` block their slot forever. | After 30 minutes in `pending_fill`, cancel the order, drop from `open_positions`, alert via `notifier.send_alert(..., "WARNING")`. | LOW–MEDIUM. Rare but capital-blocking when it happens. | Needs broker `cancel_order_by_id` call + integration test. |
| R6 | **Daily loss limit at -5% is loose.** User asked about -2%. | Tighten `daily_halt` threshold from -5% of starting equity to -2%, or make it a config constant (`DAILY_HALT_PCT`). | LOW. Tighter halt = more days of "halted" but smaller drawdown days. | Threshold change; user preference call. |
| R7 | **Outdated Anthropic model (Bug #5).** | Bump `claude-opus-4-6` → `claude-opus-4-7` in `trade_decider.py:252` and `daily_review.py:343`. | LOW–MEDIUM. Newer model usually produces better-structured JSON decisions; lower halt-false-positive rate. | Affects macro decisions; want a side-by-side comparison before flipping. |
| R8 | **No fill-failure alerting.** `AlpacaBroker.place_bracket_order` raises on non-2xx, caller silently drops the signal. | Wrap the call in `scan_market` so that exceptions trigger `notifier.send_alert("ENTRY REJECTED: ...", "WARNING")`. | LOW. Currently you find out about broker rejections only via the `trading_bot_v2.log`. | Small change; defer to next maintenance window. |
| R9 | **No realized-vol cap.** `MAX_ATR_PCT = 0.04` rejects ATR > 4%, but a 35%-realized-vol name can still pass if ATR is low (consolidating high-vol stock). | Add a hard reject when `_vol_21d > 0.50` (50% annualized). | LOW. Edge cases. | Marginal. |

---

## Overall Assessment

BattureBot's edge architecture is far more mature than the typical retail swing bot — it already has ATR-stops, graduated trailing, R/R minimums, macro-aware Claude filtering, score-weighted sizing, a 20% notional cap, a daily loss circuit-breaker, an earnings blackout, and a portfolio compliance scan that reconciles state against the broker every cycle. The two biggest wins available are not adding new edge — they're closing two existing leaks: (1) the cross-layer `return` bug at `scan_market` line ~1085 silently blacks out HOLD/MOONSHOT/WHEEL/FOREX/FUTURES whenever swing fills up (likely the single highest-impact fix in this report), and (2) the partial-exit code path that talks like it takes partial profit at 6% but doesn't actually place that order. The defensive `hasattr` guards added this session prevent two latent LIVE-mode `AttributeError` crashes; the slippage-bps log line on `_check_fills` is the first step toward a real execution-quality histogram. The five archived `.py` files were all QuantConnect predecessors or sandbox-environment one-offs and remove a meaningful amount of "what does this even do" noise from the repo root.

---

## Audit metadata

- Audit run: 2026-05-28
- Bot status during audit: LIVE in PAPER mode (Alpaca paper-api.alpaca.markets).
- `config.py` not modified (per instruction).
- AST parse validation: passed after every change (`swing_trading_bot_v2.py`, `broker.py`).
- Files modified this session:
  - `swing_trading_bot_v2.py` — defensive `hasattr` guards (`_update_stop_order`, `_place_hedge`); `MIN_PRICE = 5.0` constant + scan-time check; slippage-bps logging in `_check_fills`.
- Files moved this session: `agent_runner_tail.py`, `qc_master_loop.py`, `qc_runner.py`, `qc_spy_intraday.py`, `quantconnect_swing.py` → `archive/`.
