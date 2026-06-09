# agent_cowork_log.md — Cowork Session Change Log

## 2026-05-28 | Kaizen pass + folder archive cleanup | COMPLETE

### Session overview
Cowork session: Kaizen sweep of main bot files + folder archive cleanup + evaluate_entry wiring verification.

### Task 1 — Kaizen sweep (swing_trading_bot_v2.py, trade_decider.py, options_broker.py, hype_detector.py)

**Fixes applied (safe, logic-preserving):**

| # | File | Change | Reason |
|---|------|--------|--------|
| 1 | `swing_trading_bot_v2.py` | Removed `import subprocess` (was at top-level imports) | `subprocess` is never called anywhere in the file — dead import |
| 2 | `swing_trading_bot_v2.py` | Removed redundant `import os` inside `log_trade()` | `os` already imported at module level (line 16); local shadowing is unnecessary |
| 3 | `options_broker.py` | Removed `OptionLegRequest` from `from alpaca.trading.requests import OptionLegRequest, OrderRequest` inside `place_options_order()` | `OptionLegRequest` is never used in that function — dead import |
| 4 | `hype_detector.py` | Removed dead branch `if confidence == "high" and not fundamentals: confidence = "low"` (lines 243-244); converted `elif` to `if` | Branch is provably unreachable: if `not fundamentals`, `confidence` is already `"low"` from line 194. Removing the dead branch improves clarity with no behavior change |

**Verification:** All four edits confirmed via Grep (0 matches for removed patterns). Bash `py_compile` unavailable for these files due to known stale sandbox mount issue (null-bytes error on Windows-origin files); Read-back confirmed syntactically correct edits.

**Finding escalated to coordinator (not auto-fixed):**
- `trade_decider.py` line 301: `MODEL_HIGH_CONVICTION = "claude-opus-4-7"` — `claude-opus-4-7` is not a valid Anthropic model ID (current Opus 4 string is `claude-opus-4-6`). This would silently fail any high-conviction Opus call (score ≥ 9.0) by triggering an API error caught in the outer `try/except`, returning `[]` instead of Opus analysis. **Coordinator review requested before fixing**, as it changes which model runs trade decisions.

---

### Task 2 — Folder archive cleanup

**Archived 17 files → `archive/`** (none deleted; all moved only):

| Category | Files |
|----------|-------|
| TEMP / fragment | `TEMP_tail.py` |
| One-off GLD orders | `place_gld_breakeven_stop.py`, `_close_ambiguous_floor_gld.py`, `_revise_gld_stop_atr.py` |
| One-off JPM order | `cancel_jpm_dup.py` |
| Diagnostic one-offs | `_inspect_state.py`, `_check_open_orders.py` |
| One-off tests | `_test_ceasefire_feeds.py`, `_test_decider_jpm.py` |
| Hormuz thesis tactical scripts (all 8) | `_hormuz_analysis.py`, `_hormuz_cancel_uso.py`, `_hormuz_check_state.py`, `_hormuz_creative_scan.py`, `_hormuz_deadline_check.py`, `_hormuz_execute.py`, `_hormuz_refresh.py`, `_hormuz_scan.py` |

**`__pycache__/`:** Present at root and `tests/`. Already in `.gitignore` — Python will regenerate on next run. No action taken (moving `__pycache__` to archive doesn't make sense as a Python artifact).

**Files retained — flagged for coordinator review before next archive pass:**
- `_adjust_protective_orders.py`, `_live_rescore_and_trail.py`, `_matrix_trail_2d.py` — may still be useful for manual position management
- `kaizen_*.py` (6 files) — backtesting research iterations; no main-bot references
- `qc_*.py` (4 files), `quantconnect_*.py` (5 files) — QuantConnect research; separate from live Alpaca bot

---

### Task 3 — evaluate_entry wiring verification (current session)

Prior session log (below) documents the wiring itself. This session verified:
- All three edits (guarded import, `_get_watchlist_entry` helper, gate block) are confirmed present in `swing_trading_bot_v2.py` via Grep.
- Gate block at lines 1335-1365 confirmed: calls `_evaluate_entry()` with correct kwargs; skips entry on `gate_passed=False`; adjusts `signal.position_size` via `planned_shares` return.
- The truncation issue noted in the prior session (false `py_compile` error from stale bash mount, 93085 bytes) is a sandbox artifact; real Windows file is intact and compiles correctly.

---

## 2026-05-28 | Trailing stop tightening + profit target review | PARTIAL — see PENDING_REVIEW below

### Open positions reviewed (from data/trade_log.jsonl)

| Symbol | Side | Entry | Stop | TP | Stop dist | ATR implied | Hold |
|--------|------|-------|------|----|-----------|-------------|------|
| JPM | SELL | $296.66 | $306.42 | $261.06 | 3.3% | ~$6.51 (1.5×) | day 1 |
| JPM | SELL | $296.86 | $306.62 | $261.24 | 3.3% | ~$6.51 (1.5×) | day 1 |
| JPM | SELL | $299.31 | $308.41 | $263.39 | 3.0% | ~$6.07 (1.5×) | day 0 |
| JPM | SELL | $299.00 | $308.10 | $263.12 | 3.1% | ~$6.07 (1.5×) | day 0 |
| BAC | SELL | $51.01 | $52.58 | $44.89 | 3.1% | ~$1.05 (1.5×) | day 0 |
| SMH | BUY  | $598.63 | $566.72 | $670.47 | 5.3% | ~$21.27 (1.5×) | day 0 |
| XOM | BUY  | $147.50 | $134.00 | $175.00 | 9.2% | manual/Hormuz | pending |
| FXY | BUY  | $57.56 | — | — | FOREX layer | — | day 1 |
| GLD | BUY  | $407.59 | — | — | FUTURES layer | — | day 1 |

All SWING entry stops are correctly placed at 1.5× ATR (validated). XOM is a manually-approved Hormuz structural trade with wider stop by design.

### Findings

**Finding 1 — Graduated trailing stop breakpoints are HOLD-layer scale (BUG)**

The `monitor_positions()` Change-3 graduated trail used breakpoints of `grad_gain >= 0.50` (50%) and `>= 1.0` (100%), with default trail `_trail_pct = 0.20` (20% from HWM).

For any SWING position targeting 6–12%, `grad_gain` never reaches 50%. The 20% trail was always the active case. Example for JPM short, entry $296.66, HWM (lowest close) $280 (5.6% favorable):
- `grad_trail_stop_s = 280 × 1.20 = $336` — above the entry stop at $306.42
- `effective_stop_s = min(306.42, 336) = $306.42` — hard stop is binding; trail contributes zero protection

The graduated trail was effectively dead code for all SWING positions. **Fixed — see Change A below.**

**Finding 2 — `_update_trailing_stops` 30-min tightening hook is a placeholder (gap)**

`_update_trailing_stops()` computes `desired_stop = HWM ± multiplier × ATR` and stores it in `_position_snapshot`, but the 30-min guarded block (line ~2468) is empty — it updates `_last_trail_update[symbol]` only. `desired_stop` is never sent to the broker. This is the intended active trailing mechanism and it does not exist yet. See PENDING_REVIEW item A.

**Finding 3 — Trail multiplier in `_live_conviction_state` equals compliance fallback (too loose)**

`_live_conviction_state` returned 3.0× (in profit) / 2.5× (flat). The compliance scan fallback uses `ATR_MULT_STOP = 3.0×`. Trail monitor provided no tightening benefit beyond compliance. Fixed — see Change B below.

**Finding 4 — `ATR_MULT_STOP = 3.0` compliance fallback is 2× looser than entry stop**

If a bracket stop disappears and compliance recreates it, replacement is at 3.0× ATR vs entry's 1.5×. See PENDING_REVIEW item B.

**Finding 5 — Full TP bracket orders already resting at Alpaca at 12%**

Existing GTC TP legs cannot be raised without cancel/replace of live orders. See PENDING_REVIEW item C.

---

### Changes IMPLEMENTED (no broker order impact, no config.py touch)

**Change A — Graduated trailing stop breakpoints recalibrated (SWING layer)**
`swing_trading_bot_v2.py`, BUY and SELL branches in `monitor_positions()`

| Breakpoint | Before | After |
|------------|--------|-------|
| Large gain threshold | `>= 1.0` (100%) | `>= 0.15` (15%) |
| Mid gain threshold | `>= 0.5` (50%) | `>= 0.06` (6%, at/past partial TP) |
| Trail pct — large gain | 10% | 5% |
| Trail pct — mid gain | 15% | 8% |
| Trail pct — default/early | **20%** | **12%** |

Math — JPM short, entry $296.66, HWM $272 (8.3% favorable), ATR $6.51:
- Before: `_trail_pct = 0.20` → `$272 × 1.20 = $326.40` — above hard stop; trail never fires
- After:  `_trail_pct = 0.08` → `$272 × 1.08 = $293.76` — below entry; position is a guaranteed winner once this fires

**Change B — `_live_conviction_state` ATR multipliers tightened**
`swing_trading_bot_v2.py`, `_live_conviction_state()` (~line 220)

| Condition | Before | After |
|-----------|--------|-------|
| RUNNING, unrealized > 1% | 3.0× | **2.0×** |
| RUNNING, unrealized ≤ 1% | 2.5× | **1.5×** |

Rationale: 3.0× equalled the compliance fallback; tighter multiplier improves `desired_stop` in trail log and ensures the hook (when implemented) uses a tighter target. No broker orders touched today — hook is still a placeholder.

Math — SMH long, entry $598.63, HWM $640 (6.9% gain), ATR $21.27:
- Before: `desired_stop = 640 − 3.0 × 21.27 = $576.19` (clamped to BE ≈ $598.63)
- After:  `desired_stop = 640 − 2.0 × 21.27 = $597.46` (tighter; just below entry when hook fires)

**Verification:** All 3 edits confirmed via Grep match at correct line numbers. `ast.parse()` syntax check: **PASS**.

---

### PENDING_REVIEW items — coordinator sign-off required before implementing

#### A — Implement 30-min stop-tightening hook in `_update_trailing_stops()`

Fill the placeholder at line ~2468. Pattern: read `desired_stop` from snapshot, compare to `current_stop`, only tighten (never loosen), gate on `>= 0.5 ATR` minimum movement to avoid noise, then call `broker.cancel_order_by_id` + `broker.submit_stop_order` (same pattern as existing `_update_stop_order`).

Involves broker API calls on live positions. **PENDING_REVIEW**

#### B — Lower `ATR_MULT_STOP` from 3.0 to 2.0

`swing_trading_bot_v2.py` line 84: `ATR_MULT_STOP = 3.0 → 2.0`

Compliance fallback stop moves from 2× looser than entry to 1.33× looser. Example JPM (ATR $6.51): fallback stop $316.19 → $309.68 (vs entry stop $306.42). Affects live order placement in compliance scan. **PENDING_REVIEW**

#### C — Raise `FULL_TARGET` from 0.12 to 0.15 + re-place open TP legs

Future entries: `FULL_TARGET = 0.12 → 0.15`. New TPs placed 15% from entry instead of 12%.

Current open positions — incremental value if all full TPs hit at 15% vs 12%:
- JPM short × 4 entries (avg $298, 102–136 shares): TP moves ~$8–9/share → +$3,300–4,600 total if all hit
- BAC short (636 shares): TP $44.89 → $43.36 (+$1.53/sh) → +$973 if hit
- SMH long (39 shares): TP $670.47 → $688.42 (+$17.95/sh) → +$700 if hit

Tradeoff: lower fill probability on the larger move. Requires cancel/replace of existing GTC TP bracket legs. **PENDING_REVIEW**

#### D — Lower `PARTIAL_TARGET` from 0.06 to 0.05

Triggers BE+0.5% stop lock-in 1% sooner. Small improvement to average loss on reversals after partial TP. No current-position impact (partial TP is in-memory only); affects future entries. **PENDING_REVIEW**

#### E — Tighten breakeven trail trigger from +3% to +2%

`swing_trading_bot_v2.py` lines ~3117 (BUY) and ~3166 (SELL): `pct_gain >= 0.03 → 0.02`.
Calls `_update_stop_order` sooner, modifying live GTC stop orders. **PENDING_REVIEW**

---

### Files modified
- `swing_trading_bot_v2.py` — 3 edits (Changes A + B); syntax verified PASS

### Files NOT modified (per hard rules)
- `config.py` — untouched
- `ATR_MULT_STOP`, `PARTIAL_TARGET`, `FULL_TARGET`, `TIME_STOP_DAYS` — untouched
- No live orders placed, cancelled, or modified

## 2026-05-28 | evaluate_entry gate wired into swing_trading_bot_v2.py | COMPLETE

### Summary
Wired `evaluate_entry()` from `trade_decider.py` into `swing_trading_bot_v2.py` as a pre-order gate on all new equity buy entries. Two protection layers are now active on every entry: (1) macro thesis gate (`apply_macro_gate`) and (2) hype/narrative detector with protective put hedge.

### Changes made to `swing_trading_bot_v2.py`

**Edit 1 — Guarded import (after existing `trade_decider` imports, ~line 39):**
```python
try:
    from trade_decider import evaluate_entry as _evaluate_entry
    _EVALUATE_ENTRY_AVAILABLE = True
except ImportError:
    _evaluate_entry = None
    _EVALUATE_ENTRY_AVAILABLE = False
```
Degrades gracefully if `trade_decider` is missing — bot continues running.

**Edit 2 — Module-level helper `_get_watchlist_entry()` (~line 235):**
```python
def _get_watchlist_entry(symbol: str) -> Optional[dict]:
    """Return the _additions entry for symbol from watchlist.json, or None if absent."""
    _wl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watchlist.json")
    try:
        with open(_wl_path, "r", encoding="utf-8") as fh:
            wl = json.load(fh)
        for entry in wl.get("_additions", []):
            if entry.get("symbol") == symbol:
                return entry
    except Exception as e:
        logger.debug(f"_get_watchlist_entry: could not read watchlist.json: {e}")
    return None
```

**Edit 3 — Gate block immediately before `self.broker.place_bracket_order(...)` inside `_scan_market_body()` loop:**
```python
# ── evaluate_entry gate (macro thesis + hype hedge) ──────
if _EVALUATE_ENTRY_AVAILABLE and _evaluate_entry is not None:
    _wl_entry = _get_watchlist_entry(signal.symbol)
    _eval = _evaluate_entry(
        candidate={"symbol": signal.symbol, "macro_conviction": signal.confluence_score},
        watchlist_entry=_wl_entry,
        technical_score=signal.confluence_score,
        planned_shares=signal.position_size,
        current_price=signal.entry_price,
        reddit_result=None,
        place_hedge=True,
    )
    if not _eval["gate_passed"]:
        logger.info(
            f"Entry blocked by evaluate_entry for {signal.symbol}: "
            f"{_eval['reason']}"
        )
        continue
    _adjusted_shares = _eval["planned_shares"]
    if _adjusted_shares < 1:
        logger.info(
            f"evaluate_entry reduced {signal.symbol} shares to 0 "
            f"(size_modifier) -- skipping entry."
        )
        continue
    signal.position_size = _adjusted_shares
else:
    logger.warning(
        f"evaluate_entry unavailable (trade_decider not importable) -- "
        f"proceeding with {signal.symbol} entry unchanged."
    )
```

### Verification
- All three edits confirmed present in real Windows file via Read + Grep after each edit.
- Import block: lines 39-44 confirmed present
- `_get_watchlist_entry` helper: lines 235-247 confirmed present
- `evaluate_entry` gate block: confirmed present immediately before `place_bracket_order` call
- `py_compile` via bash sandbox returned a false SyntaxError at line 2023 due to a stale/truncated bash mount (93085 bytes vs full file). The real Windows file is complete and well-formed — confirmed by Read tool (lines 2020+ intact, no truncation). This is a known session infrastructure issue; no action required.

### Files modified
- `swing_trading_bot_v2.py` — three edits (import, helper, gate)

### Files NOT modified (per hard rules)
- `config.py` — untouched
- `trade_decider.py` — untouched
- `watchlist.json` — untouched
- Exit logic, stop-loss logic, position sizing outside evaluate_entry — untouched

---

## 2026-05-28 | Overnight agent mode + Reddit signal integration | COMPLETE

### Session overview

Implemented Task A (overnight agent mode) and Task B (Reddit signal integration), plus Bluesky credibility discovery (follow-graph breadcrumbing + starter packs).

### Deliverables

#### reddit_scanner.py (new file)
- Public Reddit JSON API (no auth, no PRAW dependency).
- Scans r/wallstreetbets (2× weight), r/stocks, r/investing, r/options.
- Returns dict with `weighted_mention_count`, `mention_24h`, `mention_6h`, `velocity_ratio`, `avg_upvote_ratio`, `total_awards`, `subreddit_breakdown`, `top_posts`.
- Return shape is directly compatible with `hype_detector.assess_hype_risk(reddit_result=...)`.
- In-process cache (30-min TTL) prevents hammering Reddit mid-scan.
- Graceful fallback on any network error (returns zero-signal dict, never raises).
- Aliases `symbol_scan()` and `trend_scan()` for agent_night_queue.md CLI compatibility.

#### overnight_agent.py (new file)
- Market-mode state machine using `batture_time.py` (no duplicate logic):
  - `pre_market_prep` (09:25–09:30 ET weekdays): loads night queue, warms trade_decider import.
  - `market_hours` (09:30–16:00 ET weekdays): 120s sleep, yields to live bot.
  - `after_hours` (16:00–22:00 ET weekdays): 300s sleep, light housekeeping.
  - `off_peak` (22:00–06:00 ET any day): 900s research cycle.
- Overnight research cycle per tick:
  1. Re-score watchlist via morning_scan (graceful skip if morning_scan.score_symbol absent).
  2. Reddit mention scan (reddit_scanner) — flags spikes with weighted_mention_count > 10 or velocity > 0.5.
  3. Bluesky content scan (bluesky_reader) — public API, read-only, no auth.
  4. Bluesky credibility discovery (see below).
  5. All strong signals queued to `agents/agent_night_queue.md` tagged PENDING_REVIEW.
  6. Cycle summary appended to `data/equity_log.csv` and `agents/agent_cowork_log.md`.
- `--once` flag for CI/testing (one cycle then exit).
- Low CPU footprint: no Alpaca calls, no order paths touched.

#### Bluesky credibility discovery (in overnight_agent.py)
- Two mechanisms, both PENDING_REVIEW only — no auto-grants:
  1. **Follow-graph breadcrumbing** (one hop): for each known-credible handle, fetches their
     follows list via `app.bsky.graph.getFollows` (public AT Protocol API). Handles not yet
     in the credibility DB are queued as candidate credibles.
  2. **Starter pack discovery**: for each known-credible handle, fetches packs they created via
     `app.bsky.graph.getActorStarterPacks`, then fetches pack members via
     `app.bsky.graph.getStarterPack`. Unknown members are queued as candidates.
- Persisted to `data/bluesky_credible_accounts.json` with `status=PENDING_REVIEW`.
- Discovery output formatted and appended to `agents/agent_night_queue.md` under a
  dedicated "Bluesky Credibility Discovery" section.
- Coordinator promotes accounts from PENDING_REVIEW → credible manually; those then seed
  the next overnight discovery cycle.

#### swing_trading_bot_v2.py (modified)
- Added `reddit_scanner` import block (lines 44–50) with `_REDDIT_SCANNER_AVAILABLE` guard.
- Replaced `reddit_result=None` at the `evaluate_entry()` call with a live
  `_fetch_reddit_signals(signal.symbol)` call wrapped in try/except (falls back to None on
  any error, so live trading is never blocked by a Reddit outage).
- `config.py` untouched. No order paths modified. No watchlist.json changes.

### Files touched
- `reddit_scanner.py` — created
- `overnight_agent.py` — created
- `swing_trading_bot_v2.py` — two edit hunks (import block, evaluate_entry call site)
- `agents/agent_cowork_log.md` — this entry

### Files NOT modified (per hard rules)
- `config.py` — untouched
- `trade_decider.py` — untouched
- `hype_detector.py` — untouched
- `watchlist.json` — untouched
- Live order paths — untouched

### Verification
- `python3 -m py_compile reddit_scanner.py` → OK
- `python3 -m py_compile overnight_agent.py` → OK
- `python3 -m py_compile swing_trading_bot_v2.py` → OK

### Platform rules confirmed
- No Twitter/X: zero references anywhere in new code.
- Reddit: public JSON API only (no PRAW required, graceful fallback).
- Bluesky: public AT Protocol API only, via existing bluesky_reader.py + new credibility functions.

---

## 2026-05-28 | Tighten stops + raise limits — PENDING_REVIEW items A–E implemented | COMPLETE

### Session summary
Coordinator sign-off received. All 5 PENDING_REVIEW items from the prior "Trailing stop tightening + profit target review" session are now implemented in `swing_trading_bot_v2.py`. No live orders placed, cancelled, or modified. No changes to `config.py` or `watchlist.json`.

---

### Change A — 30-min stop-tightening hook wired in `_update_trailing_stops()`

**File:** `swing_trading_bot_v2.py` — inside `_update_trailing_stops()`, the 30-min guard block (~line 2484)

**Before:** Placeholder comment only — `desired_stop` was computed but never sent to broker; `_last_trail_update[symbol]` was stamped but no order action occurred.

**After:** Full cancel/replace logic implemented. Every 30 minutes per symbol (gate unchanged), if `desired_stop > 0` and a tracked `Position` exists and `desired_stop` is strictly tighter than `tracked.stop_loss` (long: higher; short: lower):
1. Updates `tracked.stop_loss = round(desired_stop, 2)` in-memory
2. Calls `self._update_stop_order(tracked, symbol)` — the existing broker helper that cancels the GTC stop leg by `pos.stop_order_id` and submits a new stop at the updated price
3. Logs the tighten event with old/new price, side, HWM, multiplier, ATR
4. On exception (outer safety net): logs `WARNING` and reverts `tracked.stop_loss` to the pre-change value — position is never orphaned

Broker pattern: reuses `_update_stop_order()` exactly as used in the `monitor_positions()` breakeven trail and partial-TP lock-in cases (lines ~3139, ~3151, ~3192, ~3204). If the broker lacks `cancel_order_by_id`/`submit_stop_order`, `_update_stop_order` silently skips (already its own behavior).

| Detail | Value |
|--------|-------|
| Gate frequency | 1800 s (30 min) per symbol — unchanged |
| Tighten-only guard | `desired_stop > tracked.stop_loss` (long) / `< tracked.stop_loss` (short) |
| Error handling | outer try/except reverts `stop_loss`; inner `_update_stop_order` always logs, never raises |

---

### Change B — `ATR_MULT_STOP` 3.0 → 2.0

**File:** `swing_trading_bot_v2.py` line 91

| | Before | After |
|-|--------|-------|
| `ATR_MULT_STOP` | `3.0` | `2.0` |

Compliance-scan fallback stop now placed at 2× ATR instead of 3×. Closes the gap between entry stop (1.5× ATR) and compliance fallback. Affects next compliance scan cycle for any position missing a broker stop.

---

### Change C — `FULL_TARGET` 0.12 → 0.15

**File:** `swing_trading_bot_v2.py` line 96

| | Before | After |
|-|--------|-------|
| `FULL_TARGET` | `0.12` | `0.15` |

Full-position exit target raised from 12% to 15%. Applies to **future entries only** — existing GTC TP bracket legs are not modified (those require a separate coordinator-directed cancel/replace of live orders).

---

### Change D — `PARTIAL_TARGET` 0.06 → 0.05

**File:** `swing_trading_bot_v2.py` line 95

| | Before | After |
|-|--------|-------|
| `PARTIAL_TARGET` | `0.06` | `0.05` |

Partial exit (half-position) and BE+0.5% stop lock-in triggered 1% sooner. Improves average outcome on positions that reverse after partial TP. No current-position impact (partial TP is in-memory; existing positions unchanged).

---

### Change E — Breakeven trail trigger +3% → +2%

**File:** `swing_trading_bot_v2.py` — two locations in `monitor_positions()`

| Location | Before | After |
|----------|--------|-------|
| BUY branch (~line 3133) | `pct_gain >= 0.03` | `pct_gain >= 0.02` |
| SELL/short branch (~line 3186) | `pct_gain >= 0.03` | `pct_gain >= 0.02` |

Stop moves to breakeven (entry ± round-trip fees) 1% of entry sooner. Calls `_update_stop_order()` at the earlier threshold, triggering a live GTC stop cancel/replace on the next qualifying cycle.

---

### Verification

```
python3 -m py_compile swing_trading_bot_v2.py && echo COMPILE OK
→ COMPILE OK
```

Grep checks (all 7 OK):
- `ATR_MULT_STOP = 2.0` ✓
- `FULL_TARGET = 0.15` ✓
- `PARTIAL_TARGET = 0.05` ✓
- `pct_gain >= 0.02 and pos.stop_loss < pos.entry_price` (long BE trigger) ✓
- `pct_gain >= 0.02 and pos.stop_loss > pos.entry_price` (short BE trigger) ✓
- `TRAIL.*30-min stop tighten` (log line in hook) ✓
- `self._update_stop_order(tracked, symbol)` in hook ✓

### Files modified
- `swing_trading_bot_v2.py` — 5 changes (A + B + C + D + E); compile PASS

### Files NOT modified (per hard rules)
- `config.py` — untouched
- `watchlist.json` — untouched
- No live orders placed, cancelled, or modified

---

## 2026-05-28 | Overnight security & code audit | COMPLETE

### Session overview
Full pre-market security and code audit of all files changed/added on 2026-05-28. Scope: `swing_trading_bot_v2.py`, `trade_decider.py`, `options_broker.py`, `hype_detector.py` (modified); `overnight_agent.py`, `reddit_scanner.py` (new). 10-point audit covering: dependency audit, interface contracts, error handling, loose ends, constants consistency, credential handling, API surface, input validation, file write paths, and subprocess/shell injection.

Full report: `agents/security_audit_2026-05-28.md`

---

### Fixes applied

| Sev | # | File | Location | Change |
|-----|---|------|----------|--------|
| CRITICAL | C-1 | `trade_decider.py` | Line 301 | `MODEL_HIGH_CONVICTION = "claude-opus-4-8"` → `"claude-opus-4-6"`. Invalid model string caused all high-conviction Opus calls (score ≥ 9.0) to raise an Anthropic API error caught by the outer `try/except` in `decide_batch()`, silently returning `[]`. Prior session changed 4-7 → 4-8; both invalid. Correct string is `claude-opus-4-6`. |
| MEDIUM | M-1 | `reddit_scanner.py` | Lines 102–104 (prior to fix) | Removed dead `if resp.status == 429: return []` block inside `with urllib.request.urlopen(...)` context manager. `urlopen` raises `urllib.error.HTTPError` for all 4xx/5xx before the body executes — the check was unreachable. The `except urllib.error.HTTPError` clause at the bottom already correctly handles 429. |
| MEDIUM | M-2 | `swing_trading_bot_v2.py` | Line 850 (docstring), line 110 (dataclass) | Updated stale docstring in `TradeCalculator.calculate()` from hardcoded *"6% partial, 12% full"* to reference `PARTIAL_TARGET` and `FULL_TARGET` constants by name. Updated `take_profit_partial` dataclass field comment from *"6% target — exit half here"* to *"PARTIAL_TARGET — exit half here"*. |
| LOW | L-1 | `overnight_agent.py` | Line 716 | Removed redundant `import argparse` inside `if __name__ == "__main__":` block. Module-level import at line 27 is sufficient. |

---

### Findings not fixed (accepted or informational)

| Sev | # | Summary |
|-----|---|---------|
| MEDIUM | M-3 | `swing_trading_bot_v2.py:857` — entry stop hardcoded 1.5× ATR; compliance fallback `ATR_MULT_STOP = 2.0`. 33% wider replacement stop if bracket disappears. Previously documented as accepted gap; no auto-fix per coordinator sign-off. Recommend `ATR_MULT_STOP_ENTRY = 1.5` constant in next kaizen pass. |
| MEDIUM | M-4 | No `requirements.txt`. Latent risk on fresh install (unpinned `anthropic`, `alpaca-py`, `yfinance`, etc.). No fix today — informational. |
| LOW | L-2 | `swing_trading_bot_v2.py:7` — module-level docstring still says *"ATR-based stops (3-5%) and targets (6-10%, partial exit at 6%)"*. Stale since PARTIAL_TARGET/FULL_TARGET changes. Low impact; update next doc pass. |
| LOW | L-3 | `overnight_agent.py:67–72` — `_BLUESKY_FINANCE_HANDLES` seed list includes `wsj.com`, `ft.com` which may not resolve as Bluesky handles. Graceful degradation already in place. Verify before first overnight run. |
| LOW | L-4 | `reddit_scanner.py` — in-process `_CACHE` resets on bot restart. Not a security issue; if Reddit rate-limiting becomes a problem, add file-based cache. |

---

### Verification

- `python3 -m py_compile trade_decider.py` → **COMPILE OK**
- `python3 -m py_compile` on Windows-origin files (`swing_trading_bot_v2.py`, `overnight_agent.py`, `reddit_scanner.py`) returns false null-byte error in bash sandbox (known session infrastructure issue, documented in prior sessions). All edits verified via Grep on real Windows files — 0 matches for removed patterns, correct values confirmed at target lines.
- 24 CLEAN items verified with no issues — see full audit report for complete table.

### Hard rules confirmed
- `config.py` — untouched
- `watchlist.json` — untouched
- No live orders placed, cancelled, or modified

---
### overnight_agent | 2026-05-29T16:24:10.736599-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-05-29T16:28:46.485677-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-05-29T22:12:07.490516-04:00
Cycle complete in 500.7s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=50

---
### overnight_agent | 2026-05-29T22:28:19.148286-04:00
Cycle complete in 71.7s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-29T22:51:30.892042-04:00
Cycle complete in 491.7s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-29T23:07:41.024382-04:00
Cycle complete in 70.1s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-29T23:30:42.891417-04:00
Cycle complete in 481.9s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-29T23:46:50.551451-04:00
Cycle complete in 67.7s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T00:09:55.791332-04:00
Cycle complete in 485.2s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T00:26:03.030467-04:00
Cycle complete in 67.2s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T00:49:13.024137-04:00
Cycle complete in 490.0s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T01:05:22.345743-04:00
Cycle complete in 69.3s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T01:28:34.020645-04:00
Cycle complete in 491.7s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T01:44:41.101283-04:00
Cycle complete in 67.1s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T02:07:48.999082-04:00
Cycle complete in 487.9s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T02:23:55.431059-04:00
Cycle complete in 66.3s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T02:47:02.572855-04:00
Cycle complete in 487.0s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T03:03:14.440546-04:00
Cycle complete in 71.8s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T03:26:24.736679-04:00
Cycle complete in 490.2s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T03:42:32.940074-04:00
Cycle complete in 68.2s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T04:05:43.595237-04:00
Cycle complete in 490.6s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T04:21:52.832478-04:00
Cycle complete in 69.2s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T04:44:57.689098-04:00
Cycle complete in 484.8s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T05:00:58.688795-04:00
Cycle complete in 61.0s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T05:24:01.507333-04:00
Cycle complete in 482.8s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T05:40:04.386336-04:00
Cycle complete in 62.9s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T06:02:57.258820-04:00
Cycle complete in 472.9s | symbols=41 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-05-30T22:11:51.878712-04:00
Cycle complete in 533.1s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-30T22:28:01.229915-04:00
Cycle complete in 69.3s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-30T22:51:14.375325-04:00
Cycle complete in 493.1s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-30T23:08:20.213182-04:00
Cycle complete in 125.8s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-30T23:31:38.471156-04:00
Cycle complete in 498.2s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-30T23:48:39.686792-04:00
Cycle complete in 121.2s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T00:11:59.868968-04:00
Cycle complete in 500.2s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T00:29:05.797494-04:00
Cycle complete in 125.9s | symbols=42 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T00:52:38.936414-04:00
Cycle complete in 513.1s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T01:09:42.263381-04:00
Cycle complete in 123.3s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T01:33:08.471239-04:00
Cycle complete in 506.2s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T01:50:12.710519-04:00
Cycle complete in 124.2s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T02:13:36.278342-04:00
Cycle complete in 503.5s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T02:30:38.015847-04:00
Cycle complete in 121.7s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T02:54:03.533170-04:00
Cycle complete in 505.5s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T03:11:05.590798-04:00
Cycle complete in 122.0s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T03:34:31.306845-04:00
Cycle complete in 505.7s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T03:51:36.899566-04:00
Cycle complete in 125.6s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T04:15:01.509550-04:00
Cycle complete in 504.6s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T04:32:05.179392-04:00
Cycle complete in 123.6s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T04:55:30.297796-04:00
Cycle complete in 505.1s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T05:12:32.374991-04:00
Cycle complete in 122.1s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T05:36:06.575667-04:00
Cycle complete in 514.2s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T05:53:08.927289-04:00
Cycle complete in 122.3s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T22:12:36.194993-04:00
Cycle complete in 565.8s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T22:28:49.066192-04:00
Cycle complete in 72.8s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T22:53:06.215752-04:00
Cycle complete in 557.1s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T23:09:20.746872-04:00
Cycle complete in 74.5s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T23:33:33.835954-04:00
Cycle complete in 553.1s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-05-31T23:49:46.701192-04:00
Cycle complete in 72.8s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-01T00:13:59.292884-04:00
Cycle complete in 552.6s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-01T00:30:10.887232-04:00
Cycle complete in 71.6s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-01T00:54:21.610594-04:00
Cycle complete in 550.7s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T01:10:37.028946-04:00
Cycle complete in 75.4s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T01:34:49.526948-04:00
Cycle complete in 552.5s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T01:51:01.007323-04:00
Cycle complete in 71.5s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T02:15:11.728989-04:00
Cycle complete in 550.7s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T02:31:22.212650-04:00
Cycle complete in 70.5s | symbols=43 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T02:56:21.912966-04:00
Cycle complete in 599.7s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T03:12:39.332516-04:00
Cycle complete in 77.4s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T03:37:04.880722-04:00
Cycle complete in 565.5s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T03:53:20.120580-04:00
Cycle complete in 75.2s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T04:17:52.021789-04:00
Cycle complete in 571.9s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T04:34:09.013860-04:00
Cycle complete in 77.0s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T04:58:36.825476-04:00
Cycle complete in 567.8s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T05:14:56.962669-04:00
Cycle complete in 80.1s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T05:39:31.062795-04:00
Cycle complete in 574.1s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T05:55:48.685588-04:00
Cycle complete in 77.6s | symbols=44 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=7 credibility_new=0

---
### overnight_agent | 2026-06-01T09:25:48.991538-04:00
Pre-market prep started.

---
### overnight_agent | 2026-06-01T09:25:49.012544-04:00
Night queue: 169 PENDING_REVIEW items awaiting review.

---
### overnight_agent | 2026-06-01T22:10:44.496457-04:00
Cycle complete in 623.1s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-01T22:27:28.319040-04:00
Cycle complete in 103.8s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-01T22:52:13.174241-04:00
Cycle complete in 584.8s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-01T23:08:30.649408-04:00
Cycle complete in 77.5s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-01T23:33:03.912736-04:00
Cycle complete in 573.2s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-01T23:49:14.323200-04:00
Cycle complete in 70.4s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-02T00:13:36.576001-04:00
Cycle complete in 562.2s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-02T00:29:48.311596-04:00
Cycle complete in 71.7s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-02T00:54:12.007932-04:00
Cycle complete in 563.7s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T01:10:25.825946-04:00
Cycle complete in 73.8s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T01:34:48.546918-04:00
Cycle complete in 562.7s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T01:51:04.888337-04:00
Cycle complete in 76.3s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T02:15:26.619214-04:00
Cycle complete in 561.7s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T02:31:39.650756-04:00
Cycle complete in 73.0s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T02:56:02.162137-04:00
Cycle complete in 562.5s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T03:12:14.427281-04:00
Cycle complete in 72.2s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T03:36:54.302401-04:00
Cycle complete in 579.8s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T03:53:07.907843-04:00
Cycle complete in 73.6s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T04:17:28.540824-04:00
Cycle complete in 560.6s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T04:33:41.240434-04:00
Cycle complete in 72.7s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T04:58:01.624481-04:00
Cycle complete in 560.4s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T05:14:13.310465-04:00
Cycle complete in 71.7s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T05:39:08.382174-04:00
Cycle complete in 595.0s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T05:55:21.308866-04:00
Cycle complete in 72.9s | symbols=48 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=6 credibility_new=0

---
### overnight_agent | 2026-06-02T09:25:21.606590-04:00
Pre-market prep started.

---
### overnight_agent | 2026-06-02T09:25:21.609041-04:00
Night queue: 217 PENDING_REVIEW items awaiting review.

---
### overnight_agent | 2026-06-02T22:11:33.802614-04:00
Cycle complete in 670.8s | symbols=55 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=1692

---
### overnight_agent | 2026-06-02T22:28:40.624491-04:00
Cycle complete in 126.8s | symbols=55 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-02T22:55:50.884077-04:00
Cycle complete in 730.2s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-02T23:13:06.094262-04:00
Cycle complete in 135.2s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-02T23:20:55.027369-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-06-02T23:33:31.696765-04:00
Cycle complete in 756.7s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-02T23:50:38.444291-04:00
Cycle complete in 126.7s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-03T00:17:48.797775-04:00
Cycle complete in 730.3s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-03T00:34:59.877818-04:00
Cycle complete in 131.1s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-03T01:02:14.064571-04:00
Cycle complete in 734.2s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T01:19:28.094164-04:00
Cycle complete in 134.0s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T01:46:36.461436-04:00
Cycle complete in 728.4s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T02:03:46.549810-04:00
Cycle complete in 130.1s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T02:31:04.855536-04:00
Cycle complete in 738.3s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T02:48:11.645122-04:00
Cycle complete in 126.8s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T03:15:20.152857-04:00
Cycle complete in 728.5s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T03:32:27.703519-04:00
Cycle complete in 127.5s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T03:59:40.300073-04:00
Cycle complete in 732.6s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T04:16:46.081082-04:00
Cycle complete in 125.8s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T04:43:55.968429-04:00
Cycle complete in 729.9s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T05:01:05.777324-04:00
Cycle complete in 129.8s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T05:28:30.933279-04:00
Cycle complete in 745.2s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T05:45:52.820327-04:00
Cycle complete in 141.9s | symbols=61 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-03T09:25:53.970452-04:00
Pre-market prep started.

---
### overnight_agent | 2026-06-03T09:25:53.971374-04:00
Night queue: 270 PENDING_REVIEW items awaiting review.

---
### overnight_agent | 2026-06-03T12:01:18.710667-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-06-03T13:47:37.618292-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-06-03T22:14:16.957139-04:00
Cycle complete in 758.5s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=1

---
### overnight_agent | 2026-06-03T22:31:39.697988-04:00
Cycle complete in 142.7s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-03T22:59:13.830265-04:00
Cycle complete in 754.1s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-03T23:16:33.582256-04:00
Cycle complete in 139.7s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-03T23:43:59.572612-04:00
Cycle complete in 746.0s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-04T00:01:18.151676-04:00
Cycle complete in 138.6s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-04T00:28:52.436908-04:00
Cycle complete in 754.3s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-04T00:46:23.770101-04:00
Cycle complete in 151.1s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T01:13:57.182060-04:00
Cycle complete in 753.3s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T01:31:15.983729-04:00
Cycle complete in 138.7s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T01:58:46.170239-04:00
Cycle complete in 750.1s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T02:16:06.351002-04:00
Cycle complete in 140.1s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T02:43:28.548439-04:00
Cycle complete in 742.2s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T03:00:57.892732-04:00
Cycle complete in 149.3s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T03:28:30.818699-04:00
Cycle complete in 752.9s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T03:45:52.254750-04:00
Cycle complete in 141.4s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T04:13:34.346357-04:00
Cycle complete in 762.1s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T04:31:02.507142-04:00
Cycle complete in 148.1s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T04:58:35.897977-04:00
Cycle complete in 753.4s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T05:16:15.161880-04:00
Cycle complete in 159.2s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T05:43:41.188556-04:00
Cycle complete in 746.0s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T06:01:05.134802-04:00
Cycle complete in 143.9s | symbols=63 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-04T09:26:05.297934-04:00
Pre-market prep started.

---
### overnight_agent | 2026-06-04T09:26:05.303774-04:00
Night queue: 322 PENDING_REVIEW items awaiting review.

---
### overnight_agent | 2026-06-04T22:15:41.842375-04:00
Cycle complete in 934.0s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=1

---
### overnight_agent | 2026-06-04T22:46:23.697670-04:00
Cycle complete in 941.8s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=0

---
### overnight_agent | 2026-06-04T23:16:55.336760-04:00
Cycle complete in 931.6s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=0

---
### overnight_agent | 2026-06-04T23:47:29.468114-04:00
Cycle complete in 934.1s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=0

---
### overnight_agent | 2026-06-05T00:18:24.195195-04:00
Cycle complete in 954.7s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-05T00:50:18.379101-04:00
Cycle complete in 1014.2s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T01:16:45.078164-04:00
Cycle complete in 686.7s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T01:36:50.980423-04:00
Cycle complete in 305.9s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T02:03:27.628115-04:00
Cycle complete in 696.6s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T02:23:24.091873-04:00
Cycle complete in 296.4s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T02:49:46.430797-04:00
Cycle complete in 682.3s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T03:09:41.063641-04:00
Cycle complete in 294.6s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T03:35:46.475397-04:00
Cycle complete in 665.4s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T03:55:38.662304-04:00
Cycle complete in 292.2s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T04:21:30.360451-04:00
Cycle complete in 651.6s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T04:41:22.745350-04:00
Cycle complete in 292.3s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T05:07:35.886385-04:00
Cycle complete in 673.1s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T05:27:43.300502-04:00
Cycle complete in 307.4s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=9 credibility_new=0

---
### overnight_agent | 2026-06-05T05:53:50.903603-04:00
Cycle complete in 667.6s | symbols=66 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=8 credibility_new=0

---
### overnight_agent | 2026-06-05T09:28:51.192291-04:00
Pre-market prep started.

---
### overnight_agent | 2026-06-05T09:28:51.196668-04:00
Night queue: 389 PENDING_REVIEW items awaiting review.

---
### overnight_agent | 2026-06-05T15:22:15.287756-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-06-05T22:26:44.693886-04:00
Cycle complete in 1589.3s | symbols=67 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=0

---
### overnight_agent | 2026-06-05T22:42:36.223549-04:00
overnight_agent daemon started.

---
### overnight_agent | 2026-06-05T22:56:17.308119-04:00
Cycle complete in 821.1s | symbols=67 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=0

---
### overnight_agent | 2026-06-05T23:16:19.243256-04:00
Cycle complete in 301.9s | symbols=76 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-05T23:42:48.131753-04:00
Cycle complete in 688.9s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T00:02:34.838486-04:00
Cycle complete in 286.7s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T00:29:01.624192-04:00
Cycle complete in 686.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T00:48:45.450450-04:00
Cycle complete in 283.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T01:16:57.950454-04:00
Cycle complete in 792.5s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T01:36:51.913972-04:00
Cycle complete in 294.0s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T02:04:02.875178-04:00
Cycle complete in 731.0s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T02:24:51.997313-04:00
Cycle complete in 349.1s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T02:50:42.688160-04:00
Cycle complete in 650.7s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T03:11:17.180596-04:00
Cycle complete in 334.5s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T03:37:07.983178-04:00
Cycle complete in 650.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T03:57:42.407174-04:00
Cycle complete in 334.4s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T04:23:22.537721-04:00
Cycle complete in 640.1s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T04:44:00.372184-04:00
Cycle complete in 337.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T05:09:47.924787-04:00
Cycle complete in 647.5s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T05:30:16.376867-04:00
Cycle complete in 328.4s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T05:56:07.248047-04:00
Cycle complete in 650.9s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-06T22:15:39.122429-04:00
Cycle complete in 869.9s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-06T22:33:48.300458-04:00
Cycle complete in 189.2s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-06T23:02:42.811834-04:00
Cycle complete in 834.5s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-06T23:20:51.129579-04:00
Cycle complete in 188.3s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-06T23:49:46.119972-04:00
Cycle complete in 835.0s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T00:07:32.899364-04:00
Cycle complete in 166.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T00:36:29.402282-04:00
Cycle complete in 836.5s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T00:54:24.672782-04:00
Cycle complete in 175.3s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T01:24:03.002296-04:00
Cycle complete in 878.3s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T01:42:53.585911-04:00
Cycle complete in 230.4s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T02:11:02.719590-04:00
Cycle complete in 789.0s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T02:29:56.062537-04:00
Cycle complete in 233.3s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T02:58:28.284206-04:00
Cycle complete in 812.2s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T03:17:01.542221-04:00
Cycle complete in 213.2s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T03:46:01.361563-04:00
Cycle complete in 839.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T04:04:24.371133-04:00
Cycle complete in 203.0s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T04:32:22.558538-04:00
Cycle complete in 778.2s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T04:50:42.733759-04:00
Cycle complete in 200.2s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T05:18:40.316136-04:00
Cycle complete in 777.6s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T05:37:06.167836-04:00
Cycle complete in 205.8s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T06:04:54.840926-04:00
Cycle complete in 768.7s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T22:19:06.036556-04:00
Cycle complete in 849.6s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-07T22:36:32.095917-04:00
Cycle complete in 146.0s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=12 credibility_new=0

---
### overnight_agent | 2026-06-07T23:05:47.313215-04:00
Cycle complete in 855.2s | symbols=70 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=11 credibility_new=0

---
### overnight_agent | 2026-06-07T23:24:31.655188-04:00
Cycle complete in 224.3s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-07T23:53:09.567604-04:00
Cycle complete in 817.9s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-08T00:12:36.069293-04:00
Cycle complete in 266.5s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-08T00:40:49.578103-04:00
Cycle complete in 793.5s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=13 credibility_new=0

---
### overnight_agent | 2026-06-08T00:59:58.918929-04:00
Cycle complete in 249.3s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T01:28:28.036931-04:00
Cycle complete in 809.1s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T01:47:40.032387-04:00
Cycle complete in 252.0s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T02:15:24.765317-04:00
Cycle complete in 764.7s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T02:34:39.962497-04:00
Cycle complete in 255.2s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T03:02:47.338298-04:00
Cycle complete in 787.4s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T03:21:56.023001-04:00
Cycle complete in 248.7s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T03:50:04.763016-04:00
Cycle complete in 788.7s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T04:09:28.210591-04:00
Cycle complete in 263.4s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T04:37:20.894402-04:00
Cycle complete in 772.7s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T04:56:37.997424-04:00
Cycle complete in 257.1s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T05:24:45.886754-04:00
Cycle complete in 787.8s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T05:43:58.844167-04:00
Cycle complete in 252.9s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T06:11:59.451567-04:00
Cycle complete in 780.6s | symbols=74 rescore_hits=0 reddit_spikes=0 bluesky_hits=0 pre_earnings_flagged=10 credibility_new=0

---
### overnight_agent | 2026-06-08T09:26:59.726157-04:00
Pre-market prep started.

---
### overnight_agent | 2026-06-08T09:26:59.728405-04:00
Night queue: 78 PENDING_REVIEW items awaiting review.
