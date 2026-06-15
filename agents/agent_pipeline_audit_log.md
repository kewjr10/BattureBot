# Pipeline Audit: PIPELINE_AUDIT_2026-06-15

## 1. Full Pipeline Map

### 1.1 morning_scan.py (Pre-Market Briefing)

**Symbol Universe:** All ~1024 Stooq CSVs in `data/`, not the live watchlist. Forex symbols excluded.

**Filters before scoring:**
1. Minimum 252 bars (1 year history)
2. `precompute()` — adds EMA20/50/200, MACD, ADX, RSI, VolRatio columns
3. `_check_swing_row()` gates: ADX>25, VolRatio>=1.5, EMA stack (20>50>200 for BUY), MACD histogram positive & rising, RSI band (45-70 BUY, 30-55 SELL), SPY regime gate
4. Structural filter: score >= MIN_SCORE, R/R >= 1.5

**Output:** Text report saved to `reports/morning_scan_YYYY-MM-DD.txt`. Informational only — does NOT feed live trading.

**Interaction with live bot:** None. `swing_trading_bot_v2.py` runs independent 5-min scans on `self.watchlist` (25 symbols), not the 1024-symbol universe.

### 1.2 trade_decider.py (Claude Macro Layer)

**Mode:** `CLAUDE_INVOCATION_MODE = "disabled"` (default). Zero API calls. Technical score alone governs entries.

**Scoring:** Does NOT compute the 6-signal score. It ingests scores from `SignalScorer.score_trending()` upstream. Its role is:
- Build macro signal block from `macro_sentinel.get_signal_block()`
- Macro halt circuit-breaker (`halt_trading` flag)
- Advisory enrichment for high-conviction setups (Opus escalation at >= 9.5)

**Thresholds:**
| Gate | Value | Location |
|------|-------|----------|
| Structural filter | 7.5 | trade_decider.py:1233 |
| Opus escalation (strict) | 9.5 | trade_decider.py:537 |
| Macro halt | risk_score >= 70 | SYSTEM_PROMPT |

**Cache:** 1-hour TTL on static SYSTEM_PROMPT + separate cache block for CURRENT_CATALYSTS.

### 1.3 swing_trading_bot_v2.py — Scan Cycle

**Cadence:** Every 5 minutes via `schedule.every(5).minutes.do(bot.scan_market)`.

**scan_market → _scan_market_body flow (per cycle):**
1. `_refresh_active_hedges()` — reconcile hedge book
2. Reset daily circuit-breaker if new day
3. `_check_fills()` — poll for pending fill confirmations
4. Check `swing_at_max` (6 positions) and late-session gate (>=14:30 ET)
5. `get_account()` — equity for position sizing
6. `_spy_is_bull()` — SPY regime filter (once per scan)
7. `_load_macro_biases()` — read agent_macro_log.md
8. `macro_sentinel.get_signal_block()` + `decider.decide_batch()` — macro layer
9. Per-symbol loop: `scan_symbol()` → score → filter → sort by score
10. Entry loop: same-day block → trail re-entry filter → 10% confidence threshold → structural filter → evaluate_entry → BP gates → duplicate check → `place_bracket_order()`

### 1.4 scan_symbol() — Per-Symbol Pipeline

1. Skip if already in `open_positions`
2. Earnings blackout check
3. **NEW: Tradability check** (`broker.is_tradable()`, cached 1 hour)
4. `get_market_data()` — Stooq CSV primary, Schwab fallback, yfinance last resort
5. `RegimeDetector.detect()` — TRENDING required (ADX-based)
6. `SignalScorer.score_trending()` — 6-signal stack + 5 macro bonuses (max 13.5)
7. Macro bias gate (symmetric veto)
8. Effective threshold: `MIN_SCORE_TREND + contrarian_bump + execution_bump`
9. SPY compound filter
10. Pre-sizing concentration filter
11. `TradeCalculator.calculate()` — stop, TP, position size
12. Existing position check via `_get_existing_position_qty()`
13. Return `TradeSignal` or `None`

### 1.5 Order Construction

**Bracket order:** Market entry + GTC stop + GTC take-profit, submitted atomically via `broker.place_bracket_order()`.

**Stop formula:** `entry ± (1.5 × ATR14)`, floored at 0.5% of price (MIN_STOP_PCT).

**Take-profit formula:** `entry × (1 + 0.05)` partial, `entry × (1 + 0.15)` full (longs); mirrored for shorts.

**Position sizing:** Score-weighted risk%:
- Score >= 8.5: 2.5% risk
- Score >= 8.0: 2.0% risk
- Score >= 7.5: 1.5% risk
- Below 7.5: 1.0% risk
- `shares = int(equity × risk_pct / risk_per_share)`

### 1.6 Position State

**In-memory:** `self.open_positions: Dict[str, Position]` — wiped on restart.

**Persistence:** `data/trade_log.jsonl` — entry/exit records with P&L.

**Startup recovery:** `_hydrate_open_positions()` reads `/v2/positions` from broker, cross-references `trade_log.jsonl` for layer classification, reconstructs stop from live resting GTC stops.

---

## 2. Edge Case Analysis

### 2.1 Duplicate Symbol in Scanner Output
**Current behavior:** CORRECT. Three-layer guard:
1. `scan_symbol()` line 3105: `if symbol in self.open_positions: return None`
2. `_get_existing_position_qty()` line 2895: broker position check
3. `_duplicate_entry_blocked()` line 2969: open orders + margin ledger check

**Verdict:** No fix needed.

### 2.2 Partial Fill + Position Management
**Current behavior:** CORRECT. `_check_fills()` polls `get_filled_orders()`, matches by `order_id`, recomputes stop from actual fill price (slippage anchor fix), logs adverse/favorable slippage in bps.

**Verdict:** No fix needed.

### 2.3 Alpaca 429 Rate Limit
**Current behavior (BEFORE fix):** BROKEN. Every API call was a single `requests.get/post` with no retry. A 429 would raise `HTTPError`, abort the caller's try/except, and either skip the symbol (scan_symbol) or crash the scan cycle (get_account at top).

**Fix applied:** Added `_alpaca_request()` with exponential backoff:
- Retries 429, 500, 502, 503, 504 up to 3 attempts
- Respects `Retry-After` header
- Backoff: 1s, 2s, 4s (exponential)
- Catches `ConnectionError` and `Timeout` separately

**Verdict:** FIXED in broker.py.

### 2.4 Bracket Order Rejection (Stop Too Close)
**Current behavior:** The broker raises `HTTPError` via `_raise_alpaca()`, which is caught by the `try/except` in the entry loop (scan_market_body catches per-symbol errors). The signal is skipped, and the next symbol is processed.

**Root cause prevention:** `TradeCalculator.calculate()` already floors stop distance at `MIN_STOP_PCT` (0.5%), and enforces `MIN_RR >= 2.0`. Alpaca's minimum stop distance is typically much smaller than 0.5%.

**Verdict:** Acceptable. Log message from `_raise_alpaca` is actionable. No silent failure.

### 2.5 Market Halt on Position Exit
**Current behavior:** If the broker rejects a sell order because the symbol is halted, the `_close_position()` bookkeeping path already separates broker order submission from internal state cleanup. The position stays in `open_positions` and will retry on the next monitor cycle.

**Verdict:** Acceptable. The position survives the halt and gets another exit attempt.

### 2.6 Equity Below $0 (Margin Call)
**Current behavior:** If `equity <= 0`, the bot falls back to $50,000 (line 3589-3590). This is a paper trading safety net. The daily loss circuit-breaker fires if daily realized P&L exceeds the threshold, halting new entries.

**Verdict:** Acceptable for paper trading. Real account would need broker-side margin call handling.

### 2.7 Delisted Symbol in Watchlist
**Current behavior (BEFORE fix):** No tradability check. The bot would attempt to scan and potentially place an order, which would fail at the broker API level.

**Fix applied:** Added `broker.is_tradable(symbol)` check in `scan_symbol()` with 1-hour cache. Checks Alpaca `/v2/assets/{symbol}` for `tradable=true` and `status=active`.

**Verdict:** FIXED in swing_trading_bot_v2.py + broker.py.

---

## 3. Performance Optimization

### 3.1 Redundant get_positions() Calls
**BEFORE:** ~7x per scan cycle:
- `_refresh_active_hedges()` → 1x
- `_get_existing_position_qty()` → 1x per symbol scanned (N calls!)
- `_reconcile_stop_fills()` → 1x
- Short-book concentration gate → 1x per short signal
- `_portfolio_compliance_scan()` → 1x
- `_score_standalone_puts()` → 1x
- `eod_concentration_check()` → 1x (if EOD)

With 25 symbols and 5 open positions, this was **~10 API calls per scan** for `get_positions()` alone.

**Fix applied:** 30-second TTL cache on `get_positions()` in `AlpacaBroker`. Cache auto-invalidated after order placement.

**Impact:** ~10 API calls → 1 API call per scan cycle (30s TTL > 5-min cycle gap means fresh data at cycle start, cached within cycle).

### 3.2 Redundant get_account() Calls
**BEFORE:** ~3x per scan cycle:
- Equity at top of scan (line 3602)
- Equity refresh (line 3615)
- BP check per entry candidate (line 3914, 4091)

**Fix applied:** 30-second TTL cache on `get_account()` in `AlpacaBroker`. Cache auto-invalidated after order placement.

**Impact:** ~3+ API calls → 1 API call per scan cycle.

### 3.3 Per-Symbol Sleep
**BEFORE:** `time.sleep(0.5)` after each symbol scan. With 25 symbols: 12.5s dead time.

**Fix applied:** Reduced to `time.sleep(0.1)`. Primary data source is local Stooq CSVs (no rate limit concern), and API calls are now cached.

**Impact:** 12.5s → 2.5s per scan cycle (10s saved).

### 3.4 Total Scan Cycle Time Estimate

| Component | Before | After |
|-----------|--------|-------|
| get_positions() | ~10 × 200ms = 2.0s | ~1 × 200ms = 0.2s |
| get_account() | ~3 × 200ms = 0.6s | ~1 × 200ms = 0.2s |
| Per-symbol sleep | 25 × 0.5s = 12.5s | 25 × 0.1s = 2.5s |
| is_tradable (NEW) | 0s | 25 × ~0 (cached) = ~0.2s first cycle |
| CSV reads + scoring | ~3s | ~3s (unchanged) |
| Macro signal block | ~2s | ~2s (unchanged) |
| **Total** | **~20s** | **~8s** |

**Net improvement: ~12 seconds per scan cycle (~60% faster).**

---

## 4. Fixes Applied

### Fix 1: API Retry with Exponential Backoff (broker.py)
- Added `_alpaca_request()` function: retries 429/5xx up to 3 attempts
- Applied to ALL AlpacaBroker API calls (12 methods)
- Catches `ConnectionError` and `Timeout` separately
- Respects `Retry-After` header from Alpaca

### Fix 2: Per-Scan Position/Account Cache (broker.py)
- `get_positions()`: 30s TTL cache, auto-invalidated after order placement
- `get_account()`: 30s TTL cache, auto-invalidated after order placement
- `invalidate_position_cache()` / `invalidate_account_cache()` exposed for callers

### Fix 3: Scan Loop Sleep Reduction (swing_trading_bot_v2.py)
- `time.sleep(0.5)` → `time.sleep(0.1)` in per-symbol scan loop
- Safe because primary data source is local CSVs, API calls are cached

### Fix 4: Tradability Check (broker.py + swing_trading_bot_v2.py)
- `AlpacaBroker.is_tradable(symbol)`: checks `/v2/assets/{symbol}` for `tradable=true` + `status=active`
- 1-hour cache (tradability rarely changes intraday)
- Called in `scan_symbol()` after earnings check, before data fetch

### Fix 5: place_order time_in_force Parameter (broker.py)
- `place_order()` now accepts `time_in_force` parameter (default "gtc")
- Supports MOO orders (`time_in_force="opg"`) for after-hours trailing stop exits

---

## 5. Items NOT Fixed (Correct As-Is)

| Item | Status | Reason |
|------|--------|--------|
| Duplicate symbol in scanner | Correct | 3-layer guard (in-memory, broker, margin ledger) |
| Partial fill handling | Correct | `_check_fills()` polls and re-anchors stops |
| Bracket rejection recovery | Acceptable | Error caught per-symbol, logged, next symbol proceeds |
| Market halt on exit | Acceptable | Position survives, retried next cycle |
| Zero equity fallback | Acceptable | $50K fallback for paper trading |
| Morning scan independence | By design | Pre-market briefing, not live feed |

---

## 6. Test Results

```
tests/test_batturebot.py: 142 passed, 1 xfailed
tests/test_forex_futures_bots.py: 44 passed
```

All tests pass after fixes.
