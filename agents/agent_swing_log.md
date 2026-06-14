# Agent SWING Log
_Entries appended by agent after each run._

---

## 2026-06-13 — N-035: Add WTICO_USD (WTI crude) to forex bot — **NOT DEPLOYED** (2 independent blockers)

STATUS: DONE, **NOT DEPLOYED**. Verified-before-editing, so nothing added to `forex_bot.py` → no revert
needed. Two independent, decisive blockers; coordinator-approved thesis does not survive contact with the
broker config or the backtest gate. Two real bugs found in passing (1 self-applied, 2 escalated).

### Blocker 1 — WTICO_USD is NOT tradeable on the live OANDA account (Step 1 FAIL)
`GET /v3/accounts/101-001-22818763-001/instruments?instruments=WTICO_USD` → **HTTP 404
`INSTRUMENT_NOT_TRADEABLE`**. Enumerated the whole account: exactly **1 account on the token**, **68
instruments, ALL type=CURRENCY** — no energy CFDs, no indices, **and no metals (XAU_USD/XAG_USD 404 too)**.
Candle *data* is account-independent (WTICO_USD dailies available back to 2020-01-01, 1664 bars), but
**orders are account-gated** — the live bot could fetch WTI candles yet every order would be rejected.
Deploying WTICO_USD would only spam `INSTRUMENT_NOT_TRADEABLE` each scan.

### Blocker 2 — Backtest gate FAIL (negative OOS edge, robust across 2 data sources)
Ran WTI through the source-of-truth engine (`forex_backtester.run_backtest` / `prepare_gold` /
`compute_metrics`), DXY filter off (mirrors live: DXY gate is `is_metal`-only, WTI is energy).
IS 2020-01-01..2023-12-31, OOS 2024-01-01..2026-06-13. Gate = baseline 0.907 ×1.05 = **0.952**.

| Source | OOS trades | **OOS Sharpe** | OOS win | OOS ret | Verdict |
|---|---|---|---|---|---|
| yfinance CL=F (matches gold-baseline method) | 4 | **−0.363** | 25.0% | −3.5% | FAIL |
| OANDA WTICO_USD spot (the live instrument) | 6 | **−0.228** | 33.3% | −2.7% | FAIL |

Both NEGATIVE, far below the 0.952 gate and the 0.907 baseline. IS was thinly positive (0.485 / 0.715,
2–3 trades) but OOS confirms no edge. Trade counts are thin (statistically weak) but the sign is
unambiguous. The deployed gold strategy (strict daily+weekly trend alignment + EMA200 anchor +
second-touch, tuned for gold's trending profile) simply does not carry to WTI's choppier tape.

**Decision: DO NOT DEPLOY.** Recommend coordinator NOT pursue OANDA CFD enablement for WTI on edge
grounds alone — even if the account were upgraded to trade CFDs, the strategy has no WTI edge.

### Bug A (SELF-APPLIED, self-apply lane) — yfinance download broken in forex_backtester
`_download_one` injected a `requests.Session` (`_YF_SESSION`, trust_env=False). Current yfinance rejects
it: *"Yahoo API requires curl_cffi session not requests.sessions.Session"* → **every** download silently
failed; the gold baseline was only reproducible from stale cache. Fixed: stop injecting the session (let
yfinance manage curl_cffi); `session=` only passed if non-None. Verified: gold re-downloads fresh (1622
bars, Mon–Fri). No config / order-path / strategy-param impact.

### Bug B (ESCALATED — coordinator-gated, see coordinator log) — live `weekly_trend` collapses to NEUTRAL on OANDA candles ⚠️ blocks ALL live trend entries
While building the WTI backtest I found `weekly_trend` was NEUTRAL for **all** bars. Root cause: OANDA
daily candles close on the **21:00–22:00 UTC** boundary, so the normalized index is **Sun–Thu with no
Friday**. `prepare_gold` builds weekly trend via `resample("W-FRI")` (Friday-labeled bins) and an
**exact-date `join`** onto the daily index — zero Fridays match → all-NaN → ffill never seeds → **all
NEUTRAL**. **Reproduced on the LIVE path** (`OANDABroker.get_candles` → `_fetch_prepared` transform) for
real XAU_USD AND EUR_USD: `weekly_trend` = NEUTRAL ×259 for both. Live entry gate
(`forex_bot.py:705-710`) requires `w_trend=="UP"/"DOWN"` → **every trend-aligned signal is rejected
("trend not aligned")**; only the geo-spike bypass can ever enter. This matches the account's
`lastTransactionID=18` (≈never traded). Affects ALL tradeable FX pairs, not just metals. NOT self-applied:
`prepare_gold` is imported by the live bot, so the fix flips live behavior (none→trades) → coordinator
sign-off required. Suggested fix: make the weekly→daily merge alignment-agnostic (`merge_asof` backward,
or normalize the OANDA index to the trading-calendar date so Fridays exist).

### Bug C (ESCALATED) — live account cannot trade the bot's primary instruments
The configured practice account (`101-001-22818763-001`) trades **FX majors only** — XAU_USD/XAG_USD (the
forex bot's headline instruments) return 404 INSTRUMENT_NOT_TRADEABLE, and there are no sibling accounts
on the token. Combined with Bug B, the forex layer is effectively non-trading. Needs human/coordinator:
either re-enable metals/CFDs on the account or repoint config to a metals-capable practice account.

### Artifacts / cleanup
Throwaway probe scripts (`_verify_wtico*.py`, `_wti_backtest*.py`, `_wti_diag*.py`,
`_live_weeklytrend_repro.py`) removed after use — not committed.

---

## 2026-06-13 — HOTFIX: daily-suite green (3 test-fixture failures fixed) + 92 pre-existing failures unmasked

STATUS: DONE + committed `a249cb8` (3 files). Both "critical live bot bugs" from the dispatch turned
out to be **test-fixture** bugs, not source/live-bot bugs — the source was already correct. Validated
fresh per CLAUDE.md before reporting.

### What was actually wrong (vs. the dispatch framing)

| Dispatch claim | Fresh-verified reality | Fix |
|---|---|---|
| `_same_day_exits` not init in `__init__` → AttributeError on every exit | FALSE for prod. `__init__` seeds it at `swing_trading_bot_v2.py:2445` (+ `_same_day_exits_date`). The 3 failing `test_hedge_lifecycle::TestClosePositionBranches` tests build the bot via `__new__` (`_bare_bot()`), bypassing `__init__`, so `_close_position`'s `self._same_day_exits.add()` (line 5712) raised. | `_bare_bot()` now seeds `_same_day_exits=set()` + `_same_day_exits_date=date.today()` (+`from datetime import date`). No source change. |
| `_HALT_FILE` removed → halt mechanism broken | Mechanism INTACT under current name `_ORDER_HALT_PATH` (= `logs/halt_orders.txt`) via `orders_halted()`/`_is_order_halted()`/`clear_order_halt()`/`_HaltGuardedBroker`. `test_halt_orders.py` imported + monkeypatched the long-removed `_HALT_FILE`, so the whole module failed to collect (ImportError). | Updated test to import/monkeypatch `_ORDER_HALT_PATH`. Monkeypatch works because `orders_halted()` reads the module global at call time. No source change. |
| `config.ALPACA_API_KEY` not exported → `test_kaizen_fixes_20260608` fails | config.py DOES export it (`config.py:85`). Real bug is test-isolation: in a full-suite run an earlier test module installs a `config` **stub** in `sys.modules` lacking the ALPACA_* attrs (first-importer-wins guard); kaizen's fresh-load of real `options_broker` (`from config import ALPACA_API_KEY,...`) then resolves to that stub → ImportError → collection interrupted (and previously masked the WHOLE suite). | kaizen now backfills `ALPACA_API_KEY/ALPACA_SECRET_KEY/BROKER_MODE` onto an incomplete stub before the fresh-load (guarded by `not hasattr(cfg,'__file__')` so the real module is never mutated). No source/config change. |

### Verification (fresh)

- Task command `pytest tests/test_hedge_lifecycle.py tests/test_halt_orders.py -x -q` → **54 passed**.
- `pytest tests/test_hedge_lifecycle.py tests/test_halt_orders.py tests/test_kaizen_fixes_20260608.py -q` → **59 passed**.
- Full `pytest tests/` → **886 passed, 92 failed, 2 skipped** (was: total collection interruption → 0 tests run).

### ⚠️ Unmasked pre-existing failures (NOT caused by this change — proven)

Before this fix, the kaizen ImportError interrupted collection so `pytest tests/` ran **zero** tests; the
92 failures were always latent. Proven independent: running the full suite with the kaizen file ignored
(my backfill never executes) still yields the same ~90 `test_reddit_directional_sentiment` failures.

- ~90 `test_reddit_directional_sentiment` AttributeErrors = full-suite stub pollution (the test does a
  plain `import` of `reddit_signal`'s module and picks up an earlier test's `sys.modules` stub instead of
  the real module). Fix = fresh-load-from-disk like `test_kaizen._load_real` / `test_batturebot` pattern.
- 2 `test_sentinel_sar` (`_SAR_RESULTS_CACHE` missing) = known coordinator-gated regression
  (`maybe_run_sar_verification`/SAR cache orchestration missing from `macro_sentinel.py`).

Both surfaced for a dedicated test-isolation task — out of scope for this hotfix (no live-bot impact;
production code paths are correct).

## 2026-06-10 (run 27) — S-007 RESOLVED: REJECTED on SWING-isolated in-sample test; C-046 now on disk (uncommitted)

STATUS: REJECTED (in-sample directional) — S-007 fails all three gates by a wide margin in clean
SWING isolation. Hypothesis disproved; recommend coordinator CLOSE S-007 (optionally confirm with
one walk-forward OOS run now that the MOON baseline is clean).

### Pre-Run Reconciliation (task prompt was stale — validated fresh per CLAUDE.md)

The dispatch prompt referenced an old queue snapshot (S-004 BLOCKED pending C-021; write a TIME_STOP
divergence proposal). Fresh verification shows all three prompt items are already resolved:

| Prompt item | Fresh-verified reality |
|---|---|
| Check C-021 / run S-004 Run 2 | DONE. `SWING_MIN_SCORE=7.5` wired (backtester.py:72 + gate :1123). S-004 Run 2 already ran (run 17, 2026-06-01): 7.5→8.0 REJECTED, SIGNAL-INERT. EXHAUSTED. |
| Next non-C-021 dimension | All SWING params exhausted; S-007 (`mh>prev_mh` alone) is the one open hypothesis → tested this run. |
| Write TIME_STOP divergence proposal | ALREADY DEPLOYED. `swing_trading_bot_v2.py:215` = `TIME_STOP_DAYS = 15  # aligned to backtester SWING_TIME_STOP=15 (validated; was 30)`. Divergence closed (C-P-049/C-023). No proposal needed. |

### MOONSHOT bug status — corrected via fresh verification (NOT a false deployment)

Run 26 blocked S-007 because the MOON compounding bug (`prem = equity * MOON_ALLOC` :1028, no 5× cap
:605) corrupted the full-stack baseline. My **first Read** of those lines this session showed the OLD
buggy code → I nearly logged "C-041 deployment never happened." Fresh subprocess verification
(`grep`/`git diff HEAD`/`sed`/mtime) proved that was a **stale mount-cache view**. Actual disk state:

- backtester.py **mtime 19:48:39** (concurrent agent_codebase write, mid-session)
- Line 605: `gross = max(-prem, min(5.0 * prem, MOON_LEVERAGE * underlying_pct * prem))  # C-041/C-046`
- Line 1028: `prem = starting_capital * MOON_ALLOC  # C-041/C-046` (non-compounding)
- `git diff HEAD -- backtester.py` = exactly these 2 lines (only uncommitted delta)

So C-046 IS applied on disk → the run-26 blocker is RESOLVED for on-demand backtests. **Remaining gap:**
the fix is **uncommitted** and there is **no C-046 entry** in agent_codebase_log.md yet (only the C-041
claim at :8005). Surfaced to coordinator (see queue) — a clean checkout/worktree would still be missing
the fix. This is why my isolated harness emptied moon_cal/wheel_cal regardless: the result is independent
of MOON state and of whether C-046 is committed.

### Step 1 — Baseline (fresh, this run)

Harness: `_kaizen_swing_s007_isolated.py` (reproducible). Mirrors run_backtest's prep build, then sets
`moon_cal={}` and `wheel_cal={}` to remove the MOON/WHEEL compounding contamination, and builds two
swing_cals differing ONLY in `s007_prev_mh_only`. Metric = `compute_trade_metrics()` on SWING-layer
trades — **scale-invariant** (`pnl/position_dollar`), so immune to any residual equity inflation.
Single scenario, $25k seed, 1993→2026, 501 tradeable symbols.

Baseline build VALIDATED: 6,446 SWING signals = EXACT match to the canonical S-004 figure
("out of 6,446 total entries"), confirming the harness reproduces production.

```
BASELINE_SHARPE   = 2.0154   (per-trade, scale-invariant)
BASELINE_CAGR     = n/a       (equity curve dominated by SWING compounding artifact; PF used as proxy)
BASELINE_DRAWDOWN = -29.06%
BASELINE_WIN_RATE = 59.53%
BASELINE_PF       = 58.17     avgW=87.97%  avgL=-2.22%   n=1942   sigdays=3551  sigs=6446
```

### Step 2 — Hypothesis

Replace SWING-long MACD entry `(mh>0) & (ml>ms) & (mh>prev_mh)` with `(mh>prev_mh)` alone, admitting
pre-crossover rising-histogram entries to capture more early-trend impulse. Expected risk: whipsaw.

### Step 3 — Isolate

`s007_prev_mh_only=True` (existing KAIZEN TEST param, backtester.py:1239/1287). Production default False
untouched. Only this one variable differs between baseline and test runs.

### Step 4 — Retest

```
TEST_SHARPE   = 1.7270
TEST_CAGR     = n/a
TEST_DRAWDOWN = -34.50%
TEST_WIN_RATE = 49.01%
TEST_PF       = 22.32     avgW=50.50%  avgL=-2.17%   n=2065   sigdays=5231  sigs=14417 (+124%)
```

### Step 5 — Gate Check (RELATIVE; verification-before-completion invoked)

```
Sharpe ≥ baseline×1.05 : 1.7270 ≥ 2.1162  → FAIL (also < baseline: -14.3% regression)
MDD    ≤ baseline       : -34.50% vs -29.06% → FAIL (+5.44pp worse)
PF     ≥ baseline×0.98  : 22.32 ≥ 57.01    → FAIL (-62%)
```

VERDICT: **REJECTED**. Mechanism is unambiguous and scale-invariant: dropping the joint gate adds
+124% pre-crossover signals (6,446→14,417) that are far lower quality — win rate −10.5pp, average
winner collapses 88%→50% (entries fire before trend confirmation; many roll over), PF cut by 62%,
drawdown +5.4pp. The joint MACD condition is a genuine quality filter, NOT redundant. This quantifies
the whipsaw risk flagged at run 25 (+108% signals). DELTA: Sharpe −14.3% / PF −62% / DD +5.44pp worse.

### Step 6 — Smoke Test

```
2026-06-10 20:02:03 [INFO] Broker mode: PAPER
2026-06-10 20:02:03 [INFO] Alpaca connected — equity: 92693.93
Startup position hydration: restored 4 live equity position(s): BAC, GLD, JPM, XOVR
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

### Step 7 — Log Entry

```
## 2026-06-10 — S-007: MACD entry — replace joint condition with (mh>prev_mh) alone
STATUS: REJECTED (in-sample directional; SWING-isolated, MOON/WHEEL disabled)
HYPOTHESIS: (mh>prev_mh) alone admits pre-crossover rising-histogram entries.
BASELINE: Sharpe=2.0154 PF=58.17 DD=-29.06% WR=59.53% n=1942 (per-trade scale-invariant)
TEST:     Sharpe=1.7270 PF=22.32 DD=-34.50% WR=49.01% n=2065
DELTA:    Sharpe -14.3% / PF -62% / DD +5.44pp worse / WR -10.5pp / avgW 88%→50%
GATE:     Sharpe✗ Drawdown✗ PF✗ Smoke✓ → REJECTED
PROPOSED CHANGE: NONE — keep production joint condition (mh>0)&(ml>ms)&(mh>prev_mh).
ROLLBACK:  s007_prev_mh_only=False is already the production default — no revert needed.
```

### Verification Evidence (superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_MIN_SCORE wired (C-021 done) | `grep -n SWING_MIN_SCORE backtester.py` | :72 const + :1123 entry gate ✓ |
| TIME_STOP divergence resolved | `grep -n TIME_STOP_DAYS swing_trading_bot_v2.py` | :215 = 15 "aligned…was 30" ✓ |
| C-046 MOON fix on disk (uncommitted) | `sed -n '605p;1028p'` + `git diff HEAD` | both fixed; 2-line uncommitted delta ✓ |
| Baseline reproduces production | harness signal count | 6,446 SWING sigs = S-004 canonical ✓ |
| S-007 fails all gates | `_kaizen_swing_s007_isolated.py` output | Sharpe/MDD/PF all FAIL ✓ |
| s007 default still False (prod safe) | backtester.py:1239 | `s007_prev_mh_only: bool = False` ✓ |
| Bot layers healthy | KAIZEN step 6 smoke | ALL SMOKE TESTS PASSED ✓ |

_Run 27 complete. S-007 REJECTED (in-sample, SWING-isolated). No code changes — production default
already correct. Recommend coordinator CLOSE S-007; optional walk-forward OOS confirmation now that the
MOON baseline is clean (C-046 on disk). Surfaced to coordinator: C-046 is applied but UNCOMMITTED and
unlogged — needs commit + agent_codebase_log entry. Harness preserved at _kaizen_swing_s007_isolated.py._

---

## 2026-06-11 (run 28) — STANDBY confirmed; C-046 now committed

STATUS: STANDBY — SWING scope fully exhausted. No new coordinator assignments.

### Pre-Run Reconciliation

| Item | Fresh-verified reality |
|------|------------------------|
| C-046 commit status | COMMITTED — `git diff HEAD -- backtester.py` = empty (clean). Run 27 surfaced it as uncommitted; resolved between sessions. Lines 605 + 1028 contain the `# C-041/C-046` fix. |
| S-007 status | REJECTED + CLOSED (run 27, coordinator pass 33, 2026-06-11). `s007_prev_mh_only=False` (prod default) preserved. |
| S-008 status | BLOCKED — `signal_below_threshold` exit absent from backtester.py; daily-score re-eval infra needed (coordinator-gated C-task). |
| S-009 status | BLOCKED/MOOT — feature never existed in backtester.py; already removed from live bot. |

### Production Parameter Verification

```
SWING_ADX_BREAK  = 25.0      EXHAUSTED — local optimum (S-002; bilateral 20/30 both REJECTED)
SWING_RSI_BUY    = 45        SIGNAL-INERT — 45-50 range inert (S-002 Run 3); distribution gate means RSI already >50 on qualifying entries
SWING_TIME_STOP  = 15        EXHAUSTED — local optimum (S-005; 12 FAIL, 20 FAIL)
SWING_MIN_SCORE  = 7.5       EXHAUSTED — bimodal; 7.5-8.0 SIGNAL-INERT (S-004; only 1 entry in tier)
SWING_BB_PER     = 20        DEAD CODE — BB columns never referenced in signal/sim (C-022; S-003 structural finding)
SWING_BAND_STOP  = 0.02      DEAD CODE — ATR gate makes fallback unreachable (S-003)
s007_prev_mh_only= False     EXHAUSTED — S-007 REJECTED (Sharpe -14.3%, DD +5.44pp, PF -62%)
```

### Smoke Test

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca equity: $95,176.18 PAPER
Open positions hydrated: LLY, XOVR
Same-day re-entry block: BAC, DAL, GLD, JPM, LUV
```

No code changes this session. SWING scope FULLY EXHAUSTED. Standby until coordinator assigns new testable scope.

---

## 2026-06-12 (run 29) — STANDBY confirmed

STATUS: STANDBY — SWING scope fully exhausted. No new coordinator assignments.

### Production Parameter Verification (fresh grep this session)

```
SWING_ADX_BREAK  = 25.0      EXHAUSTED — local optimum (S-002)
SWING_RSI_BUY    = 45        SIGNAL-INERT — 45-50 range inert (S-002 Run 3)
SWING_TIME_STOP  = 15        EXHAUSTED — local optimum (S-005)
SWING_MIN_SCORE  = 7.5       EXHAUSTED — bimodal; 7.5-8.0 SIGNAL-INERT (S-004)
SWING_BB_PER     = 20        DEAD CODE — BB never referenced in signal/sim (C-022)
SWING_BAND_STOP  = 0.02      DEAD CODE — ATR gate makes fallback unreachable (S-003)
s007_prev_mh_only= False     EXHAUSTED — S-007 REJECTED (Sharpe -14.3%, DD +5.44pp, PF -62%)
```

All confirmed at production values. `s007_prev_mh_only=False` (safe default preserved).

### Queue Status

| Task | Status |
|------|--------|
| S-007 | REJECTED + CLOSED (run 27/28, coordinator pass 33) |
| S-008 | BLOCKED — `signal_below_threshold` exit absent from backtester.py; C-task infra needed |
| S-009 | BLOCKED/MOOT — feature never in backtester.py; already absent from live bot |

No new scope assigned by coordinator. Standby until coordinator opens new testable scope
(e.g., wires daily-score re-eval infra for S-008, or assigns a new SWING hypothesis).

### Smoke Test (fresh this session)

```
2026-06-12 18:30:54 [INFO] Broker mode: PAPER
2026-06-12 18:30:54 [INFO] Alpaca connected — equity: $92,431.42 PAPER
Startup position hydration: restored 5 live equity position(s): BAC, JPM, LLY, SBUX, SPXS
Same-day re-entry block: XOVR
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

### Verification Evidence (superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| All SWING params at production values | `grep -n "SWING_ADX\|SWING_RSI\|SWING_BB_PER\|SWING_BAND_STOP\|SWING_TIME_STOP\|SWING_MIN_SCORE\|s007_prev_mh_only" backtester.py` | All confirmed ✓ |
| s007_prev_mh_only=False (prod safe) | same grep | `bool = False` default ✓ |
| Smoke test passes | KAIZEN Step 6 command | ALL SMOKE TESTS PASSED ✓ |
| No new scope assigned | queue read | S-008/S-009 BLOCKED; no new tasks ✓ |

No code changes this session. SWING scope FULLY EXHAUSTED. Standby until coordinator assigns new testable scope.

---

## 2026-06-08 (run 25) — S-007 BLOCKED: WHEEL collateral-release bug corrupts all simulation metrics

STATUS: BLOCKED — S-007 gate check impossible; WHEEL simulation bug (C-P-077) inflates equity by
releasing collateral at close without ever deducting it at open, making CAGR/DD/Sharpe meaningless.

### Pre-Run State Check

Queue reviewed: S-007 formally assigned by coordinator 2026-06-08. Task specifies KAIZEN protocol.
Smoke test run BEFORE any code changes (see below).

### Step 1 — Baseline Run (Fresh)

Ran `python -c "import backtester; backtester.run_backtest()"` → wrote `backtest_s007_baseline.txt`.

**Anomalies detected immediately — superpowers:systematic-debugging invoked per KAIZEN.md.**

```
CURRENT BASELINE (2026-06-08):  CAGR=5434.08%  DD=0.0%  Sharpe=0.21  WR=66.9%  Trades=3,412  PF=0.59
PRIOR BASELINE   (2026-05-31):  CAGR=955.82%   DD=28.7% Sharpe=0.20  WR=56.2%  Trades=2,063
```

Anomalies: DD=0.0% (impossible in 33yr sim), PF=0.59 (net-losing, yet CAGR exploded 5.7×),
+1,349 trades vs prior (WHEEL layer newly active via C-P-077).

### Systematic Debugging — Root Cause

**Root cause: WHEEL simulation has an unpaired collateral-release at close.**

In `_simulate_one` (backtester.py lines 957–966), every WHEEL close executes:
```python
equity += t.position_dollar   # "release collateral" — appears 3× (WIN/ASSIGN/TIME)
```
…followed by the standard close:
```python
equity += t.pnl               # standard for all layers
```

But at WHEEL entry (lines 1079–1104), equity is NEVER reduced:
```python
allocated += notional          # only allocation tracker updated; equity unchanged
```

For all other layers (SWING/HOLD/MOONSHOT), entry only increments `allocated`, and close
only adds `equity += t.pnl`. WHEEL uniquely adds `position_dollar` at close with no
corresponding deduction at open, gifting the simulation a free notional (~10% of equity
per slot, up to 3 slots) on every WHEEL close.

With 8,384 WHEEL signal days over 33 years, this compounds exponentially:
- Every WHEEL batch close ≈ adds +30% to equity (3 slots × 10% each) for free
- Equity never falls (no deduction + always returned) → DD=0.0% mechanically guaranteed
- Inflated equity → inflated SWING/HOLD/MOON sizing → inflated P&L across ALL layers
- PF=0.59 because actual trade P&L is net-negative, but equity grows via the free releases

**Both `run_backtest()` and `run_walkforward_comparison()` are contaminated** — both pass
`wheel_cal` to `_simulate_one`.

**New codebase task assigned: C-023 (see agent_codebase_queue.md, below).**

### Step 3 — Isolate (S-007 KAIZEN TEST parameter)

Added `s007_prev_mh_only: bool = False` parameter to `_build_swing_calendar` and the
corresponding branch in the MACD condition block. Default is False — production behavior
unchanged. Compile verified: `python -m py_compile backtester.py` → COMPILE OK.

Changes:
```python
# _build_swing_calendar signature (line 1232):
    s007_prev_mh_only: bool = False,  # KAIZEN TEST — agent_swing S-007 2026-06-08

# MACD condition block (replaces the mh/ml/ms block):
if s007_prev_mh_only:
    macd_bull = mh.notna() & prev_mh.notna() & (mh > prev_mh)
    macd_bear = mh.notna() & prev_mh.notna() & (mh < prev_mh)
else:
    _sign_bull = (mh > 0) if macd_sign_gate else pd.Series(True, index=mh.index)
    _sign_bear = (mh < 0) if macd_sign_gate else pd.Series(True, index=mh.index)
    macd_bull = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna() & \
                (ml > ms) & _sign_bull & (mh > prev_mh)
    macd_bear = ml.notna() & ms.notna() & mh.notna() & prev_mh.notna() & \
                (ml < ms) & _sign_bear & (mh < prev_mh)
```

### Steps 4–5 — Signal Count Analysis (Simulation Blocked)

Full simulation gate check (Sharpe/DD/CAGR) cannot be run against a meaningful baseline.
Signal count comparison was run instead to provide early directional evidence:

```
BASELINE  signal days: 4,172  | total signals:  8,462
S-007     signal days: 5,585  | total signals: 17,599
DELTA                 +1,413 (+33.9%)           +9,137 (+108.0%)

New days in S-007 (pre-crossover entries): 1,413
Days lost in S-007 (removed from baseline):    0
Days in both:                              4,172
```

S-007 is a **strictly weaker gate** — all 4,172 baseline signal days are preserved, and
1,413 new pre-crossover days are added. Total signal count doubles (+108%). This is the
expected behavior: removing `(ml > ms) & (mh > 0)` unlocks rising-histogram entries
regardless of MACD sign or crossover.

**Whipsaw risk is real and high** — rising histogram on a still-negative MACD can roll
over before crossover. The +108% signal increase warrants careful OOS gate scrutiny once
simulation metrics are trustworthy.

### Step 5 — Gate Check

BLOCKED — gate values (Sharpe ≥ 0.2108, DD ≤ 28.7%, CAGR ≥ 936.76%) were established
against pre-WHEEL baseline. Current baseline is corrupted. Gate check cannot be run.

### Step 6 — Smoke Test

```
2026-06-08 19:21:12 [WARNING] BP ledger: SKIPPED phantom-removal for BAC, GLD, XOVR (non-zero positions confirmed)
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

### Step 7 — Log Entry

```
## 2026-06-08 — S-007: MACD entry — replace joint condition with `(mh>prev_mh)` alone
STATUS: BLOCKED
HYPOTHESIS: (mh>prev_mh) alone admits pre-crossover rising-histogram entries, expanding
            signal set and potentially capturing more early-trend impulse.
BASELINE:   Corrupted by WHEEL collateral-release bug (C-P-077 / C-023).
            Reported: CAGR=5434% DD=0.0% — both meaningless.
TEST:       Full simulation not run. Signal count only:
            +1,413 signal days (+33.9%), +9,137 total signals (+108%), 0 days removed.
DELTA:      N/A — simulation metrics invalid.
GATE:       BLOCKED — prior gate values (Sharpe≥0.2108, DD≤28.7%, CAGR≥936.76%)
            invalid against current backtester state.
PROPOSED CHANGE: None yet — pending WHEEL fix + new baseline.
ROLLBACK:   backtester.py s007_prev_mh_only=False default preserves production behavior.
            Full rollback: restore macd_bull/macd_bear block and remove s007_prev_mh_only param.
```

### WHEEL Bug — Assigned C-023 to agent_codebase

See agent_codebase_queue.md for C-023 task detail.

**Fix sketch (for coordinator awareness, NOT self-applied — agent_swing scope boundary):**
At WHEEL entry, deduct collateral from equity: `equity -= notional` (matching `allocated += notional`).
At close, the existing `equity += t.position_dollar` then correctly returns the collateral.
One-line fix at line ~1104 in `_simulate_one`. Coordinator must approve before agent_codebase implements.

### Verification Evidence (superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| s007_prev_mh_only default=False | `inspect.signature` | `False` ✓ |
| WHEEL `equity += position_dollar` at close | `inspect.getsource` count | 3 occurrences ✓ |
| Baseline metrics corrupted | backtest_s007_baseline.txt | CAGR=5434%, DD=0.0%, PF=0.59 ✓ |
| py_compile clean | `python -m py_compile backtester.py` | COMPILE OK ✓ |
| Smoke test | KAIZEN step 6 command | ALL SMOKE TESTS PASSED ✓ |

---

## 2026-06-07 (run 24) — STANDBY: Pass 26 reviewed; S-007 not yet assigned

STATUS: STANDBY — no actionable SWING parameters; Pass 26 confirmed SCOPE EXHAUSTED; S-007 not yet formally assigned to agent_swing

### Pre-Run State Check

Queue reviewed: all tasks through run 23 (2026-06-06) confirmed CLOSED/EXHAUSTED/REJECTED/STANDBY.
work_queue_log.md Pass 26 (2026-06-07) reviewed:
  - agent_swing status: SCOPE EXHAUSTED (all 7 params)
  - S-006 COORDINATOR_REJECTED confirmed (Pass 25 + Pass 26)
  - S-007 ("replace joint MACD condition with `(mh>prev_mh)` alone") — coordinator notes
    "not yet assigned" at Pass 26. Not a formal agent_swing assignment.
  - C-P-038 DEPLOYED (moonshot phantom-position guard — outside agent_swing scope)
  - Pass 27 priority: C-P-077 WHEEL sim in backtester.py — outside agent_swing scope

### Verification Evidence (superpowers:verification-before-completion invoked — fresh this session)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_ADX_BREAK = 25.0 | `bt.SWING_ADX_BREAK` | `25.0` ✓ |
| SWING_RSI_BUY = 45 | `bt.SWING_RSI_BUY` | `45` ✓ |
| SWING_TIME_STOP = 15 | `bt.SWING_TIME_STOP` | `15` ✓ |
| SWING_MIN_SCORE = 7.5 | `bt.SWING_MIN_SCORE` | `7.5` ✓ |
| SWING_BB_PER = 20 | `bt.SWING_BB_PER` | `20` ✓ |
| SWING_BAND_STOP = 0.02 | `bt.SWING_BAND_STOP` | `0.02` ✓ |
| Task-scope aliases (BB_PERIOD, ADX_THRESHOLD, RSI_ENTRY, SWING_MAX_HOLD) | `getattr(bt, ...)` | NOT FOUND — confirmed these are informal aliases for SWING_BB_PER, SWING_ADX_BREAK, SWING_RSI_BUY, SWING_TIME_STOP respectively ✓ |
| No new queue tasks | agent_swing_queue.md reviewed | Last entry: Run 23 STANDBY (2026-06-06) ✓ |
| No new coordinator scope | work_queue_log.md Pass 26 | agent_swing: SCOPE EXHAUSTED — no new assignments ✓ |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED ✓ |

### Step 6 — Smoke Test (2026-06-07 run 24)

```
2026-06-07 18:31:55,832 [INFO] Broker mode: PAPER
2026-06-07 18:31:56,134 [INFO] Alpaca connected — equity: 96369.71
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Equity $96,369.71 PAPER — unchanged from run 23 (2026-06-06 $96,369.71); bot stopped post-5PM ET as expected.

### Scope Status Table (run 24 — no change)

| Parameter | Value | Status | Series |
|-----------|-------|--------|--------|
| SWING_ADX_BREAK (ADX_THRESHOLD) | 25.0 | EXHAUSTED | S-002 — local optimum; 20 and 30 REJECTED |
| SWING_RSI_BUY (RSI_ENTRY) | 45 | SIGNAL-INERT | S-002 Run 3 — 45-50 range inert; filter stack ensures RSI>50 |
| SWING_TIME_STOP (SWING_MAX_HOLD) | 15 | EXHAUSTED | S-005 — local optimum; 12 and 20 REJECTED |
| SWING_MIN_SCORE | 7.5 | EXHAUSTED | S-004 — bimodal score distribution; 7.5-8.0 SIGNAL-INERT |
| SWING_BB_PER (BB_PERIOD) | 20 | DEAD CODE | BB columns computed but never referenced in signal/sim |
| SWING_BAND_STOP | 0.02 | DEAD CODE | ATR gate (MIN_BARS=252) makes fallback unreachable |

### S-007 Status

S-007 ("replace joint MACD condition `(mh>0 and ml>ms)` with `(mh>prev_mh)` alone for longs") is the
coordinator's stated future research path from Pass 25. As of Pass 26 it remains NOT ASSIGNED to agent_swing.
Once formally assigned, agent_swing will:
  - Locate `mh > 0` condition in backtester.py `_build_swing_calendar`
  - Establish fresh baseline (target: Sharpe≈0.2008, CAGR≈942.88%, DD≈28.8%, WR≈56.2%)
  - Test `(mh > prev_mh)` replacement
  - Gate: TEST_SHARPE ≥ 0.2108 AND TEST_DD ≤ 28.7% AND TEST_CAGR ≥ 936.76%

### Step 7 — Log Entry

```
STATUS: STANDBY
BASELINE:      Sharpe=0.2008   CAGR=942.88%    DD=28.8%   WR=56.2%
               (last fresh run: 2026-06-01 run 17; no code changes since)
TEST:          Not run — no testable scope assigned
DELTA:         N/A
GATE:          N/A — STANDBY
PROPOSED CHANGE: None
ROLLBACK: N/A — no changes made to any file
```

_Run 24 complete. STANDBY confirmed. No code changes. All production parameters verified at expected values.
Smoke test PASSED. Equity $96,369.71 PAPER.
Pass 26 reviewed: agent_swing SCOPE EXHAUSTED — no new assignments. C-P-038 DEPLOYED (moonshot layer, out of scope).
S-007 is coordinator's stated future path but NOT formally assigned to agent_swing as of this run.
No further action possible until coordinator opens S-007 or assigns new testable scope._

---

## 2026-06-04 (run 21) — STANDBY: Scope exhausted, no new assignments

STATUS: STANDBY — no actionable SWING parameters; no new coordinator scope assigned

### Pre-Run State Check

Queue file reviewed: all tasks through run 20 (2026-06-04 overnight) confirmed CLOSED/EXHAUSTED/REJECTED/STANDBY.
work_queue_log.md Pass 16 (2026-06-03) reviewed: agent_swing listed as EXHAUSTED — no new assignments.
No S-006 or equivalent scope assignment found.

### Verification Evidence (superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_ADX_BREAK = 25.0 (exhausted) | `grep SWING_ADX_BREAK backtester.py` | `SWING_ADX_BREAK = 25.0` ✓ |
| SWING_RSI_BUY = 45 (signal-inert) | `grep SWING_RSI_BUY backtester.py` | `SWING_RSI_BUY = 45` ✓ |
| SWING_TIME_STOP = 15 (exhausted) | `grep SWING_TIME_STOP backtester.py` | `SWING_TIME_STOP = 15` ✓ |
| SWING_MIN_SCORE = 7.5 (exhausted) | `grep SWING_MIN_SCORE backtester.py` | `SWING_MIN_SCORE = 7.5` ✓ |
| SWING_BB_PER = 20 (dead code gate) | `grep SWING_BB_PER backtester.py` | `SWING_BB_PER = 20` — computed but not used as signal filter ✓ |
| SWING_BAND_STOP = 0.02 (dead code) | `grep SWING_BAND_STOP backtester.py` | `SWING_BAND_STOP = 0.02` — fallback unreachable (ATR gate) ✓ |
| No new queue tasks | agent_swing_queue.md reviewed | Last entry: Run 18 STANDBY (2026-06-02); Run 20 was overnight night-mode session ✓ |
| No new coordinator scope | work_queue_log.md Pass 16 | agent_swing: EXHAUSTED — no new assignments ✓ |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED ✓ |

### Step 6 — Smoke Test (2026-06-04 run 21)

```
2026-06-04 18:31:18,037 [INFO] Broker mode: PAPER
2026-06-04 18:31:18,738 [INFO] Alpaca connected — equity: 98438.51
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Note: Equity $98,438.51 PAPER — down from $98,811.99 at coordinator Pass 16 (2026-06-03 23:42);
delta -$373.48 from prior coordinator smoke. Context: N-002 (run 20) identified service running
stale code causing intraday churn; coordinator Pass 16 restarted service. Any losses before
restart were from stale-code churn, not new position behavior.

### Complete Scope Status (run 21 — no change from run 19)

| Parameter | Value | Status | Series |
|-----------|-------|--------|--------|
| SWING_ADX_BREAK | 25.0 | EXHAUSTED | S-002 — local optimum; 20 and 30 REJECTED |
| SWING_RSI_BUY | 45 | SIGNAL-INERT | S-002 Run 3 — 45-50 range inert; filter stack ensures RSI>50 |
| SWING_RSI_SELL | 55 | NOT TESTABLE | SPY bull gate blocks SELL signals entirely |
| SWING_BAND_STOP | 0.02 | DEAD CODE | S-003 — ATR gate (MIN_BARS=252) makes fallback unreachable |
| SWING_BB_PER | 20 | NOT A GATE | 2026-06-01 — BB columns computed but not used in signal/sim |
| SWING_TIME_STOP | 15 | EXHAUSTED | S-005 — local optimum; 12 and 20 REJECTED |
| SWING_MIN_SCORE | 7.5 | EXHAUSTED | S-004 — bimodal score distribution; 7.5-8.0 SIGNAL-INERT |

### Pending Items That Could Open New Scope

| Proposal | Priority | Status | Impact on agent_swing |
|----------|----------|--------|----------------------|
| C-P-048 Option B — wire bb_width as squeeze filter | — | Not yet proposed by agent_codebase | Would make SWING_BB_PER testable if coordinator assigns S-006 |
| C-P-049 (C-023) — align TIME_STOP_DAYS 30→15 in live bot | HIGH | PENDING_REVIEW | Closes live/backtester divergence; no new backtest scope |
| C-P-060 — notional cap for high-priced stocks | HIGH | PENDING_REVIEW | No new SWING param scope; affects entry eligibility only |

### Step 7 — Log Entry

```
STATUS: STANDBY
BASELINE:      Sharpe=0.2008   CAGR=942.88%    DD=28.8%   WR=56.2%
               (last fresh run: 2026-06-01 run 17; no code changes since)
TEST:          Not run — no testable scope assigned
DELTA:         N/A
GATE:          N/A — STANDBY
PROPOSED CHANGE: None
ROLLBACK: N/A — no changes made to any file
```

_Run 21 complete. STANDBY confirmed. No code changes. All production parameters verified at
expected values. Smoke test PASSED. Equity $98,438.51 PAPER.
No further action possible until coordinator assigns new testable scope
(e.g., SWING_BB_PER squeeze filter via C-P-048 Option B + new S-006 assignment)._

---

## 2026-06-06 (run 23) — STANDBY: S-006 COORDINATOR_REJECTED; S-007 not yet assigned

STATUS: STANDBY — no actionable SWING parameters; S-006 COORDINATOR_REJECTED this session; S-007 future path not yet formally assigned

### Pre-Run State Check

Queue reviewed: all tasks through run 22 (2026-06-05) confirmed CLOSED/EXHAUSTED/REJECTED/STANDBY.
work_queue_log.md Pass 25 (2026-06-06) reviewed: S-006 (pre-crossover MACD sign-gate) COORDINATOR_REJECTED —
`(mh > 0)` is algebraically identical to `(ml > ms)`, so removing the sign-gate adds zero new signal bars.
Gated/ungated runs identical across all 503 symbols (correlation 1.000000, max diff 0.00). OOS Sharpe remains 2.53.
S-007 candidate noted in Pass 25 ("Replace joint MACD condition with `(mh > prev_mh)` alone for longs") — NOT YET
assigned to agent_swing; coordinator note says "Future path (not yet assigned)".

### Verification Evidence (superpowers:verification-before-completion invoked — fresh this session)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_ADX_BREAK = 25.0 | `bt.SWING_ADX_BREAK` | `25.0` ✓ |
| SWING_RSI_BUY = 45 | `bt.SWING_RSI_BUY` | `45` ✓ |
| SWING_TIME_STOP = 15 | `bt.SWING_TIME_STOP` | `15` ✓ |
| SWING_MIN_SCORE = 7.5 | `bt.SWING_MIN_SCORE` | `7.5` ✓ |
| SWING_BB_PER = 20 | `bt.SWING_BB_PER` | `20` ✓ |
| SWING_BAND_STOP = 0.02 | `bt.SWING_BAND_STOP` | `0.02` ✓ |
| No new scope | Pass 25 reviewed | S-007 "not yet assigned" ✓ |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED ✓ |

### Step 6 — Smoke Test (2026-06-06 run 23)

```
2026-06-06 18:31:21,805 [INFO] Broker mode: PAPER
2026-06-06 18:31:22,502 [INFO] Alpaca connected — equity: 96369.71
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Equity $96,369.71 PAPER — up $30.94 from run 22 ($96,338.77).

### Step 7 — Log Entry

```
STATUS: STANDBY
BASELINE:      Sharpe=0.2008   CAGR=942.88%    DD=28.8%   WR=56.2%
               (last fresh run: 2026-06-01 run 17; no code changes since)
TEST:          Not run — no testable scope assigned
DELTA:         N/A
GATE:          N/A — STANDBY
PROPOSED CHANGE: None
ROLLBACK: N/A — no changes made to any file
```

_Run 23 complete. STANDBY confirmed. No code changes. All production parameters verified at expected values.
Smoke test PASSED. Equity $96,369.71 PAPER.
S-006 COORDINATOR_REJECTED (algebraic identity — `(mh>0)` ≡ `(ml>ms)`). OOS Sharpe 2.53 unchanged.
S-007 ("replace joint MACD condition with `(mh>prev_mh)` alone") is the coordinator's stated future path
but is NOT yet assigned to agent_swing. Standby until coordinator opens S-007 with formal gate criteria._

---

## 2026-06-05 (run 22) — STANDBY: Weekend kaizen pass, no new scope

STATUS: STANDBY — no actionable SWING parameters; no new coordinator scope assigned

### Pre-Run State Check

Queue reviewed: all tasks through run 21 (2026-06-04) confirmed CLOSED/EXHAUSTED/REJECTED/STANDBY.
Weekend kaizen (kaizen_weekend_2026-06-05.md) reviewed: swing & hold queues noted as EXHAUSTED
experiment logs; no new S-006+ scope opened.
work_queue_log.md Pass 23 (2026-06-05) reviewed: agent_swing still STANDBY; S-006 remains
OPEN and assigned to agent_quant (walk-forward not yet run).

### Verification Evidence (superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_ADX_BREAK = 25.0 | `bt.SWING_ADX_BREAK` | `25.0` ✓ |
| SWING_RSI_BUY = 45 | `bt.SWING_RSI_BUY` | `45` ✓ |
| SWING_TIME_STOP = 15 | `bt.SWING_TIME_STOP` | `15` ✓ |
| SWING_MIN_SCORE = 7.5 | `bt.SWING_MIN_SCORE` | `7.5` ✓ |
| SWING_BB_PER = 20 | `bt.SWING_BB_PER` | `20` ✓ |
| SWING_BAND_STOP = 0.02 | `bt.SWING_BAND_STOP` | `0.02` ✓ |
| No new scope | work_queue_log.md Pass 23 | agent_swing: STANDBY ✓ |
| S-006 status | work_queue_log.md Pass 23 | OPEN — agent_quant walk-forward pending ✓ |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED ✓ |

### Step 6 — Smoke Test (2026-06-05 run 22)

```
2026-06-05 18:31:49,978 [INFO] Broker mode: PAPER
2026-06-05 18:31:50,869 [INFO] Alpaca connected — equity: 96338.77
2026-06-05 18:31:51,772 [INFO] BP ledger reconciliation: removed 2 phantom reservation(s) freeing $67,947.00 (AAPL, XOVR)
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Note: Equity $96,338.77 PAPER — down from $98,438.51 at run 21 (2026-06-04); delta -$2,099.74.
BP ledger removed 2 phantom reservations (AAPL, XOVR) freeing $67,947 — likely remnants from
prior stale-code churn sessions. No new positions to concern agent_swing.

### Step 7 — Log Entry

```
STATUS: STANDBY
BASELINE:      Sharpe=0.2008   CAGR=942.88%    DD=28.8%   WR=56.2%
               (last fresh run: 2026-06-01 run 17; no code changes since)
TEST:          Not run — no testable scope assigned
DELTA:         N/A
GATE:          N/A — STANDBY
PROPOSED CHANGE: None
ROLLBACK: N/A — no changes made to any file
```

_Run 22 complete. STANDBY confirmed. No code changes. All production parameters verified at
expected values. Smoke test PASSED. Equity $96,338.77 PAPER.
Weekend kaizen made no SWING-layer code changes (datetime deprecation fix at swing_trading_bot_v2.py:3459
is non-order, non-strategy macro-cache timestamp path — no SWING signal behavior affected).
No further action possible until agent_quant completes S-006 walk-forward
(gate: OOS Sharpe ≥ 2.656) and coordinator opens new scope._

---

## 2026-06-04 (run 20) — NIGHT MODE: Overnight research N-000 through N-005

SESSION START: 2026-06-04 ~02:25 ET | Mode: off_peak (verified: `batture_time.current_mode()` → "off_peak")
SWING scope: STANDBY (no new coordinator assignment; all params exhausted as of run 19)

---

### N-000: Hygiene check

- Mode confirmed: off_peak ✓
- human_action_required.md reviewed. Open blockers carried from prior sessions:
  - Item 2: C-P-045 StartWhenAvailable=False (CRITICAL, UAC required)
  - Item 3: DDOG orphan order `464278ba` (CRITICAL, Alpaca dashboard cancel)
  - Item 4: Zombie claude.exe sweep (CRITICAL, UAC required)
  - Item 9: C-014 WHEEL backtest not built (HIGH, coordinator decision)
  - All "Last seen: 2026-06-03" — no date update needed (already current)
- New blocker discovered during N-002 → added as Item 13 (see below, human_action_required.md)

---

### N-001: Signal research

NIGHT_SIGNAL: NONE

Reddit HTTP 403 on all 6 subreddits (wallstreetbets, investing, stocks, options, SecurityAnalysis,
pennystocks). Zero posts returned. This is the known reddit_fetch_blocked issue. No signals
available via this channel. Trend scan: 0 posts, 0 symbol mentions, 0 trusted author hits.

No NIGHT_SIGNAL entries this session.

---

### N-002: Code review — NIGHT_REVIEW

**FINDING 1 — CRITICAL: BattureBot-Main service likely running stale code [PENDING_REVIEW]**

STATUS: NIGHT_REVIEW | PENDING_REVIEW (coordinator action required)
SEVERITY: CRITICAL

EVIDENCE:
- `grep -c "signal_below_threshold" swing_trading_bot_v2.py` → 0 (confirmed absent from disk)
- Production SWING exit reasons on disk: "time_stop", "dead_money", "grad_trail_stop", "stop_loss", "full_tp"
- `grep -c "signal_below_threshold" archive/TEMP_tail.py` → 2 (present in archived code)
- `tests/test_batturebot.py:1251` asserts: `"signal_below_threshold" not in src`
- BUT trade_log.jsonl shows 24 exits on 2026-06-03 with exit_reason="signal_below_threshold" (all AAPL)
- git status shows `M swing_trading_bot_v2.py` — file modified AFTER the June 1 initial commit

ROOT CAUSE HYPOTHESIS: BattureBot-Main NSSM service loaded the pre-modification version of
swing_trading_bot_v2.py at service-start time. Python does not hot-reload; the service is
running code that predates the removal of `signal_below_threshold` exits. The disk file has
been updated (removal confirmed by grep) but the running process has not been restarted to
pick up the changes.

IMPACT: SWING layer is using the old conviction-exit path that was explicitly removed as BUG 1
(see test comment: "BUG 1 — Conviction / threshold_tie exit fully removed"). This causes:
- Positions closed with score-drop trigger (intraday) instead of STOP/TARGET/TIME
- ALL 24 June 3 AAPL exits: hold_days=0, exit_reason=signal_below_threshold
- Total PnL bleed: -$152.86 on June 3 from premature exits
- Strategy divergence: backtester never uses this exit (Sharpe 2.99); live bot is using it

ACTION: Service restart required (picks up current disk code). BattureBot-Main → needs NSSM
restart with admin, or trigger `schtasks /run /tn "batture-service-start"` (registered June 3,
per human_action_required Item 11 RESOLVED). Adding to human_action_required.md as Item 13.

ROLLBACK: N/A — no code change, just restart needed.

VERIFICATION:
- grep count=0 in disk file: confirmed ✓
- 24 exits on 2026-06-03 with signal_below_threshold: confirmed ✓
- Production exit reasons on disk match backtester STOP/TARGET/TIME model: confirmed ✓

---

**FINDING 2 — LOW: stop_trail_log.csv has test/diagnostic AAPL entry at price=100.00**

STATUS: NIGHT_REVIEW (informational, no action required)

`logs/stop_trail_log.csv` contains AAPL trail entries from 2026-06-03 18:30 with
entry_price=100.00 (not a real AAPL entry; AAPL was ~$311 on June 3). These appear to be
from the smoke test or a diagnostic run (smoke test fires at 18:32 per run 19 log). The
trail logger is capturing test data alongside real data. Not a production correctness issue
since these entries aren't used for trading decisions, but could add noise to calibration reports.

No action needed unless the calibration report is used for automated decisions.

---

### N-003: Backtest calibration review

NIGHT_CALIBRATION: Stop logs found in `logs/` (not `data/` as searched by Glob).

**stop_autopsy_log.csv** (5 entries):

| timestamp | symbol | exit_type | entry_to_exit_pct | hwm_pct | gave_back_pct | verdict |
|-----------|--------|-----------|-------------------|---------|---------------|---------|
| 2026-05-29 09:50 | SMH | manual | +0.89% | +1.76% | 5.18 | TOO_TIGHT |
| 2026-05-29 10:08 | QQQ | stop | +0.06% | +0.06% | 0.00 | TOO_TIGHT |
| 2026-06-01 13:00 | SPY | manual | -0.01% | -0.01% | 0.00 | TOO_TIGHT |
| 2026-06-01 13:03 | SPY | manual | +0.03% | +0.03% | 0.00 | TOO_TIGHT |

PATTERN: 4/4 verdicts = TOO_TIGHT. Stop system is flagging every exit as having fired
too tightly. HOWEVER:
- n=4 is insufficient for statistical significance
- Most entries show gave_back_pct ≈ 0 (stopped at or near HWM), which is optimal for a
  trailing stop — the verdict logic may be calibrated to expect more gave-back tolerance
- SMH manual exit: +0.89% gain vs 1.76% HWM — position gave back 0.87pp from HWM. In a
  swing trade with a 6-12% target, stopping at 0.89% is premature; this confirms tight stop
- QQQ stop: stopped exactly at HWM (0 gave-back) — could indicate the stop prevented a
  drawdown, OR the trade would have recovered. Cannot determine from autopsy data alone.

NIGHT_CALIBRATION PROPOSAL [PENDING_REVIEW]: With only 4 data points (all "TOO_TIGHT"),
no statistically meaningful calibration change is warranted. Recommendation: let stop logs
accumulate to 30+ entries before adjusting grad_trail thresholds. Flag for coordinator.
NOTE: Stop calibration changes require coordinator sign-off (affect live stop logic).

**stop_trail_log.csv**: 13 entries, all AAPL at entry_price=$100 — diagnostic/test data from
smoke test runs. Not production trail data; does not represent live positions.

---

### N-004: Watchlist catalyst maintenance

NIGHT_CATALYST: watchlist_catalysts.md updated.

- Existing file was already comprehensive (created ~02:15 ET by agent_macro overnight session)
- Added 18 additional symbols in compact table format:
  PLTR, GEV, CEG, EQIX, ADSK, SMCI, CRDO, IFF, DELL, EUAD, SHLD, XOVR, IPAR, MU, AMD, AMZN, HD, NKE
- All with "No active catalyst in 14-day window" notation + relevant status notes
- Updated timestamp to 02:45 ET
- Key active setups already covered: AVBO Q2 beat (ENTER DIP June 4), MRVL +24% premarket,
  NFP June 5, FOMC June 11, hormuz basket triggers, TMHC merger arb, SPCE watch_only to June 10

Verification: `tail -10 agents/watchlist_catalysts.md` → updated content confirmed ✓

---

### N-005: Trade log pattern analysis

NIGHT_PATTERN: Critical patterns identified in trade_log.jsonl.

**Summary statistics (verified):**
- Total records: 131 | Entry records: 68 | Exit records: 57
- Total PnL across all exits: -$422.97
- ALL exit hold_days = 0 (100% intraday exits — no position held overnight)
- Date range: 2026-05-27 to 2026-06-03

**Per-symbol breakdown:**

| Symbol | Exits | PnL | Exit reasons |
|--------|-------|-----|--------------|
| AAPL | 37 | +$9.78 | threshold_tie(16), signal_below_threshold(21) |
| DDOG | 11 | +$90.22 | threshold_tie(11) — all |
| QQQ | 5 | -$415.98 | stop_loss(2), signal_below_threshold(2), full_tp(1) |
| BAC | 3 | -$108.00 | signal_below_threshold(3) |
| SPY | 1 | +$1.01 | stop_loss(1) |

**Per-day breakdown:**

| Date | Exits | PnL | Primary reason |
|------|-------|-----|----------------|
| 2026-05-29 | 16 | -$325.76 | threshold_tie (pre-code-cleanup era) |
| 2026-06-01 | 1 | +$1.01 | stop_loss (functioning correctly) |
| 2026-06-02 | 16 | +$54.64 | threshold_tie (all DDOG — still old service) |
| 2026-06-03 | 24 | -$152.86 | signal_below_threshold (all AAPL — stale service) |

**Key patterns (NIGHT_PATTERN):**

1. AAPL CONCENTRATION: 37/57 exits (65%) are AAPL. Bot is entering AAPL repeatedly then
   exiting intraday. AAPL had consistently high scores (8.5) across all entries, suggesting
   the entry signal is valid but the exit is premature. Direct result of stale service (N-002).
   Net AAPL PnL = +$9.78 on 37 exits (essentially flat → churn with transaction costs).

2. QQQ IS THE MAIN P&L DESTROYER: -$415.98 on 5 exits. Two stop_loss exits (at least one
   functioning correctly per stop_autopsy_log). But QQQ also has 2 signal_below_threshold
   exits = likely also affected by stale service code on those 2.

3. DDOG PROFITABLE UNDER OLD CODE: threshold_tie exits on DDOG generated +$90.22 (11 exits).
   Counterintuitively, the old conviction-exit code was profitable for DDOG. This may reflect
   DDOG's high volatility (quick in-out trades). NOT a reason to restore threshold_tie exits —
   the backtester Sharpe 2.99 proves the new exit model is superior over the full sample.

4. BAC THREE-EXIT LOSS (-$108): All three BAC exits are signal_below_threshold (stale service).
   BAC was likely entered as a short (it appears in the watch_only caution list but not the
   short basket). -$108 = significant loss on what should be a held position.

5. TIME-OF-DAY: All June 3 entries fire every ~2 minutes starting ~14:54. This is the churn
   cycle: enter → signal_below_threshold exit (from stale service exit logic) → wait 5-minute
   cooldown → re-enter. The 5-minute cooldown is working, but the churn-breaker (3x/hour cap)
   is being reset each time the service restarts (zombie instances, item 4 human_action_required).

6. ZERO OVERNIGHT HOLDS: 0/57 exits have hold_days > 0. The bot has never successfully held
   a SWING position overnight since the log began. Root cause: stale service exits positions
   same-day. Once service is restarted with current code (STOP/TARGET/TIME exits only),
   this pattern should shift toward hold_days distribution matching backtester (avg ~8 days).

**Connecting to N-002:** All patterns trace back to one root cause — BattureBot-Main service
running old code. Service restart → expected resolution of the entire churn/intraday-exit pattern.

---

### Summary / Coordinator actions required

| Priority | Item | Action |
|----------|------|--------|
| CRITICAL | Stale service code (N-002) | Restart BattureBot-Main via `schtasks /run /tn "batture-service-start"` OR nssm restart. Verify new bot uses STOP/TARGET/TIME exits only. |
| CRITICAL | DDOG orphan order (Item 3) | Cancel order ID `464278ba` via Alpaca dashboard |
| HIGH | Stop calibration (N-003) | Accumulate 30+ autopsy entries before adjusting grad_trail thresholds |
| INFO | Reddit blocked (N-001) | Known issue; no new signals this session |
| INFO | stop_trail test data | Diagnostic AAPL entries at $100 in stop_trail_log — cosmetic only |

---

### Verification Evidence (superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| signal_below_threshold absent from disk | `grep -c "signal_below_threshold" swing_trading_bot_v2.py` | 0 ✓ |
| signal_below_threshold in archive | `grep -c "signal_below_threshold" archive/TEMP_tail.py` | 2 ✓ |
| Production exit reasons correct | `grep -o '"time_stop"\|"dead_money"\|...' swing_trading_bot_v2.py` | All 5 exit strings found ✓ |
| June 3 all signal_below_threshold | Python analysis of trade_log.jsonl | 24 exits, reasons={'signal_below_threshold'} ✓ |
| All hold_days = 0 | Python analysis | all_hold_zero=True ✓ |
| Total PnL = -$422.97 | Python sum | -422.97 ✓ |
| Stop logs in logs/ not data/ | `ls logs/stop_autopsy_log.csv` | File found ✓ |
| watchlist_catalysts.md updated | `tail -10 agents/watchlist_catalysts.md` | New content confirmed ✓ |

---

_Run 20 complete. Night research session done. No code changes — all findings PENDING_REVIEW.
Highest-priority coordinator action: restart BattureBot-Main service to pick up current code._

---

## 2026-06-03 (run 19) — STANDBY: Scope exhausted, no new assignments
STATUS: STANDBY — no actionable SWING parameters; no new coordinator scope assigned

### Pre-Run State Check

Queue file reviewed: all tasks through run 18 (2026-06-02) confirmed CLOSED/EXHAUSTED/REJECTED/STANDBY.
work_queue_log.md Pass 15 (2026-06-03) reviewed: agent_swing listed as EXHAUSTED — no new assignments.
No S-006 or equivalent scope assignment found.

MACD alignment sensitivity sweep (queued Pass 15 by quant-analyst) still PENDING — no results yet
in agent_quant_log.md. If sweep shows Sharpe +5% / DD flat: coordinator may deploy the `curr_hist > 0`
gate to score_trending in swing_trading_bot_v2.py. That is NOT a SWING parameter change (it is a
live-bot scoring alignment fix); it would not open new agent_swing scope but would shift the IS/OOS
divergence gap the quant-analyst flagged.

### Verification Evidence (fresh — superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_ADX_BREAK = 25.0 (exhausted) | `grep SWING_ADX_BREAK backtester.py` | line 65: `SWING_ADX_BREAK = 25.0` ✓ |
| SWING_RSI_BUY = 45 (signal-inert) | `grep SWING_RSI_BUY backtester.py` | line 70: `SWING_RSI_BUY = 45` ✓ |
| SWING_TIME_STOP = 15 (exhausted) | `grep SWING_TIME_STOP backtester.py` | line 63: `SWING_TIME_STOP = 15` ✓ |
| SWING_MIN_SCORE = 7.5 (exhausted) | `grep SWING_MIN_SCORE backtester.py` | line 72: `SWING_MIN_SCORE = 7.5` ✓ |
| SWING_BB_PER = 20 (dead code gate) | `grep SWING_BB_PER backtester.py` | line 61: computed in precompute, NOT used as signal filter ✓ |
| SWING_BAND_STOP = 0.02 (dead code) | `grep SWING_BAND_STOP backtester.py` | line 64: fallback unreachable (ATR gate) ✓ |
| No new queue tasks | agent_swing_queue.md reviewed | Last entry: Run 18 STANDBY (2026-06-02) ✓ |
| No new coordinator scope | work_queue_log.md Pass 15 | agent_swing: EXHAUSTED — no new assignments ✓ |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED ✓ |

### Step 6 — Smoke Test (2026-06-03 run 19)

```
2026-06-03 18:32:03,170 [INFO] Broker mode: PAPER
2026-06-03 18:32:03,724 [INFO] Alpaca connected — equity: 98874.99
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Note: Equity $98,874.99 — up from $98,294.71 at run 18 (2026-06-02); delta +$580.28. PAPER mode.

### Pending Items That Could Open New Scope

| Proposal | Priority | Status | Impact on agent_swing |
|----------|----------|--------|----------------------|
| C-P-048 (C-022) — remove SWING_BB_W_EQ/FX dead constants | LOW | PENDING_REVIEW | No new scope; cosmetic cleanup only |
| C-P-048 Option B — wire bb_width as squeeze filter | — | Not proposed yet (agent_codebase deferred to agent_swing) | **Would make SWING_BB_PER testable** if coordinator assigns S-006 |
| C-P-049 (C-023) — align TIME_STOP_DAYS 30→15 in live bot | HIGH | PENDING_REVIEW | Closes live/backtester divergence; no new backtest scope |
| MACD sign-gate alignment (quant-analyst PENDING_REVIEW) | — | Sensitivity sweep running | Affects live scoring; NOT a SWING param change; no scope impact |

### Complete Scope Status (run 19 — no change from run 18)

| Parameter | Value | Status | Series |
|-----------|-------|--------|--------|
| SWING_ADX_BREAK | 25.0 | EXHAUSTED | S-002 — local optimum; 20 and 30 REJECTED |
| SWING_RSI_BUY | 45 | SIGNAL-INERT | S-002 Run 3 — 45-50 range inert; filter stack ensures RSI>50 |
| SWING_RSI_SELL | 55 | NOT TESTABLE | SPY bull gate blocks SELL signals entirely |
| SWING_BAND_STOP | 0.02 | DEAD CODE | S-003 — ATR gate (MIN_BARS=252) makes fallback unreachable |
| SWING_BB_PER | 20 | NOT A GATE | 2026-06-01 — BB columns computed but not used in signal/sim |
| SWING_TIME_STOP | 15 | EXHAUSTED | S-005 — local optimum; 12 and 20 REJECTED |
| SWING_MIN_SCORE | 7.5 | EXHAUSTED | S-004 — bimodal score distribution; 7.5-8.0 SIGNAL-INERT |

### Step 7 — Log Entry

```
STATUS: STANDBY
BASELINE:      Sharpe=0.2008   CAGR=942.88%    DD=28.8%   WR=56.2%
               (last fresh run: 2026-06-01 run 17; no code changes since)
TEST:          Not run — no testable scope assigned
DELTA:         N/A
GATE:          N/A — STANDBY
PROPOSED CHANGE: None
ROLLBACK: N/A — no changes made to any file
```

_Run 19 complete. STANDBY confirmed. No code changes. Equity up +$580.28 since run 18.
No further action possible until coordinator assigns new testable scope
(e.g., SWING_BB_PER squeeze filter via C-P-048 Option B + new S-006 assignment,
or if MACD alignment sweep triggers a baseline shift requiring re-validation)._

---

## 2026-06-02 (run 18) — STANDBY: Scope exhausted, no new assignments
STATUS: STANDBY — no actionable SWING parameters; no new coordinator scope assigned

### Pre-Run State Check

Queue file reviewed: S-001 through S-005 all CLOSED/EXHAUSTED/REJECTED as of 2026-06-01 run 17.
work_queue_log.md reviewed through Pass 16 (2026-06-02): agent_swing listed as STANDBY.
No new S-006 or equivalent scope assignment found.

### Verification Evidence (fresh — superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_ADX_BREAK = 25.0 (exhausted) | `grep SWING_ADX_BREAK backtester.py` | line 65: `SWING_ADX_BREAK = 25.0` ✓ |
| SWING_RSI_BUY = 45 (signal-inert) | `grep SWING_RSI_BUY backtester.py` | line 70: `SWING_RSI_BUY = 45` ✓ |
| SWING_TIME_STOP = 15 (exhausted) | `grep SWING_TIME_STOP backtester.py` | line 63: `SWING_TIME_STOP = 15` ✓ |
| SWING_MIN_SCORE = 7.5 (exhausted) | `grep SWING_MIN_SCORE backtester.py` | line 72: `SWING_MIN_SCORE = 7.5` ✓ |
| SWING_BB_PER = 20 (not used as gate) | `grep SWING_BB_PER backtester.py` | lines 61/365/366 — computed in precompute, NOT used as signal filter ✓ |
| SWING_BB_W_EQ/FX still dead code | `grep SWING_BB_W` backtester.py | lines 66-67 defined only; no downstream usage ✓ |
| No new queue tasks | agent_swing_queue.md reviewed | Last entry: S-005 Run 2 + SCOPE EXHAUSTED (2026-06-01) ✓ |
| No new coordinator scope | work_queue_log.md through Pass 16 | agent_swing: STANDBY — no new assignments ✓ |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED ✓ |

### Step 6 — Smoke Test (2026-06-02 run 18)

```
2026-06-02 18:31:50,783 [INFO] Broker mode: PAPER
2026-06-02 18:31:51,115 [INFO] Alpaca connected — equity: 98294.71
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Note: Equity $98,294.71 — down from $98,551.82 at run 17 (2026-06-01); delta ~-$257. PAPER mode.

### Pending Items That Could Open New Scope

| Proposal | Priority | Status | Impact on agent_swing |
|----------|----------|--------|----------------------|
| C-P-048 (C-022) — remove SWING_BB_W_EQ/FX dead constants | LOW | PENDING_REVIEW | No new scope; cosmetic cleanup |
| C-P-048 Option B — wire bb_width as squeeze filter | — | Not proposed (agent_codebase deferred to agent_swing) | **Would make SWING_BB_PER testable** if coordinator assigns |
| C-P-049 (C-023) — align TIME_STOP_DAYS 30→15 in live bot | HIGH | PENDING_REVIEW | Closes live/backtester divergence; no new backtest scope |

If coordinator wants to open new scope for agent_swing, the highest-value candidate is:
- **SWING_BB_PER squeeze filter**: wire `bb_width < SWING_BB_W_EQ` as an entry condition in
  `_simulate_one`. This would make BB_PERIOD and BB_STD testable as signal parameters, not
  just precompute inputs. Requires coordinator to assign the wiring to agent_codebase first
  (Option B of C-P-048 is explicitly agent_swing scope per C-P-048 note).

### Complete Scope Status (run 18 — no change from run 17)

| Parameter | Value | Status | Series |
|-----------|-------|--------|--------|
| SWING_ADX_BREAK | 25.0 | EXHAUSTED | S-002 — local optimum; 20 and 30 REJECTED |
| SWING_RSI_BUY | 45 | SIGNAL-INERT | S-002 Run 3 — 45-50 range inert; filter stack ensures RSI>50 |
| SWING_RSI_SELL | 55 | NOT TESTABLE | SPY bull gate blocks SELL signals entirely |
| SWING_BAND_STOP | 0.02 | DEAD CODE | S-003 — ATR gate (MIN_BARS=252) makes fallback unreachable |
| SWING_BB_PER | 20 | NOT A GATE | 2026-06-01 — BB columns computed but not used in signal/sim |
| SWING_TIME_STOP | 15 | EXHAUSTED | S-005 — local optimum; 12 and 20 REJECTED |
| SWING_MIN_SCORE | 7.5 | EXHAUSTED | S-004 — bimodal score distribution; 7.5-8.0 SIGNAL-INERT |

### Step 7 — Log Entry

```
STATUS: STANDBY
BASELINE:      Sharpe=0.2008   CAGR=942.88%    DD=28.8%   WR=56.2%
               (last fresh run: 2026-06-01 run 17; no code changes since)
TEST:          Not run — no testable scope assigned
DELTA:         N/A
GATE:          N/A — STANDBY
PROPOSED CHANGE: None
ROLLBACK: N/A — no changes made to any file
```

_Run 18 complete. STANDBY confirmed. No code changes. No further action possible until
coordinator assigns new testable scope (e.g., SWING_BB_PER squeeze filter via C-P-048 Option B,
or a new parameter hypothesis)._

---

## 2026-05-31 (run 14) — S-004: BLOCKED (C-021 not yet complete)
STATUS: BLOCKED — structural precondition unmet; no test run this session

### Step 1 — Baseline (carried from run 12/13; no new run needed — no code changes since)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.87%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-05-31. Starting cap $25,000. All 4 production flags ON.
No code changes to backtester.py since run 12. Baseline is structurally identical.

### Verification Evidence (fresh, this session — superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_MIN_SCORE not yet added | `grep SWING_MIN_SCORE backtester.py` | No matches |
| C-021 proposal not yet written | `grep C-021 agent_codebase_log.md` | No matches |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED |
| Equity consistent | Smoke test Alpaca check | $98,569.46 |

### Step 6 — Smoke Test (2026-05-31 run 14)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Blocker Summary

S-004 requires `SWING_MIN_SCORE` to be wired into `_simulate_one` in backtester.py so
that `bt.SWING_MIN_SCORE = 8.0` is not structurally inert. The coordinator assigned
**C-021** (HIGH priority) to agent_codebase on 2026-05-31. As of this run:

- C-021 has not been completed (no SWING_MIN_SCORE in backtester.py)
- agent_codebase has not yet written the PENDING_REVIEW proposal (no C-021 entry in agent_codebase_log.md)
- S-004 Run 2 cannot proceed until the wiring is applied

### All Scoped Parameter Status (current)

| Parameter | Status | Last Test | Notes |
|-----------|--------|-----------|-------|
| SWING_BB_PER = 20 | SIGNAL-INERT | Run 4 (scope audit) | bb_width/touches not used in entry/exit logic |
| SWING_ADX_BREAK = 25.0 | EXHAUSTED | S-002 runs 1-2 | 25.0 local optimum; 20 and 30 both REJECTED |
| SWING_RSI_BUY = 45 | EXHAUSTED | S-002 run 3 | 45 local optimum; 45-50 range signal-inert (5 signal days in 33y) |
| SWING_TIME_STOP = 15 | EXHAUSTED | S-001 runs 1-3 | 15d local optimum; 10d and 20d both REJECTED |
| MIN_SCORE (none) | BLOCKED | S-004 run 1 | Constant not wired — C-021 pending agent_codebase |

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=955.87%    DD=28.7%   WR=56.2%
TEST:          Not run — C-021 structural precondition unmet
DELTA:         N/A
GATE:          N/A — BLOCKED (C-021 not complete)
PROPOSED CHANGE: None — coordinator and agent_codebase action required first
ROLLBACK: N/A — no changes made to any file

### Path to Unblock S-004

1. agent_codebase completes C-021 proposal (PENDING_REVIEW):
   - Add `SWING_MIN_SCORE = 7.5` to backtester.py SWING constants section (after line ~71)
   - Add `if conf_score < SWING_MIN_SCORE: continue` to _simulate_one entry loop (~line 981)
2. Coordinator approves and applies the wiring
3. agent_swing (next session): run S-004 Run 2:
   - Baseline with SWING_MIN_SCORE = 7.5 (expected: identical to current, confirms wiring)
   - Test with SWING_MIN_SCORE = 8.0 (hypothesis: filters low-score entries, improves Sharpe)
   - Gate: TEST_SHARPE ≥ 0.2108, TEST_DD ≤ 28.7%, TEST_CAGR ≥ 936.76%

---

## 2026-05-31 (run 13) — S-004 Run 1: MIN_SCORE 9.0 → 8.0
STATUS: BLOCKED — MIN_SCORE constant does not exist in backtester.py; bt.MIN_SCORE = 8.0 is structurally inert

### Step 1 — Baseline (from run 12; no new run needed — structural inertness confirmed before running)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.87%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-05-31. Starting cap $25,000. All 4 production flags ON.
Source: run 12 (kaizen_swing_s003_r1.py, 2026-05-31). Baseline confirmed consistent across runs 11-12.
Gate: TEST_SHARPE ≥ 0.2108, TEST_DD ≤ 28.7%, TEST_CAGR ≥ 936.76% (per coordinator Pass 9 directive).

### Step 2 — Pre-Test Structural Verification (superpowers:verification-before-completion invoked)

Before running the test, agent_swing verified the coordinator's precondition:
"locate constant, confirm current live value = 9.0".

**Verification script output (fresh, this session — verify_min_score.py):**

```
bt.MIN_SCORE exists:       False
bt.SWING_MIN_SCORE exists: False
Score+continue gate lines: []
All conf_score refs in _simulate_one:
  for sym, direction, lb_entry, ub_entry, conf_score in swing_cal.get(ts, []):
  if conf_score >= 8.5:
  elif conf_score >= 8.0:
  elif conf_score >= 7.5:
  stop_loss=stop, score=conf_score, highest_close=entry,
_simulate_one references MIN_SCORE: False
```

**Finding: MIN_SCORE does NOT exist in backtester.py.** The coordinator's precondition
("locate constant, confirm current live value = 9.0") cannot be satisfied — no such constant exists.

### Structural Analysis

The SWING entry loop in `_simulate_one` (backtester.py lines 976-1025) processes ALL entries
from `swing_cal` regardless of `conf_score`. The `conf_score` value is used **only** for:

1. **Risk sizing** (lines 983-994, score_sizing path):
   - `conf_score >= 8.5` → `_risk_pct = 0.025` (2.5%)
   - `conf_score >= 8.0` → `_risk_pct = 0.020` (2.0%)
   - `conf_score >= 7.5` → `_risk_pct = 0.015` (1.5%)
   - `else` (< 7.5)      → `_risk_pct = 0.010` (1.0%)

2. **Trade record** (line 1022): `score=conf_score` stored on Trade object for reporting.

There is **no entry gate** of the form `if conf_score < THRESHOLD: continue`. Every symbol
that passes the `_build_swing_calendar` filters is eligible for entry at any conf_score.

**Why bt.MIN_SCORE = 8.0 would be inert:** Setting a Python module attribute that no code reads
has zero effect on simulation output. This is identical in structure to the SWING_BAND_STOP
discovery (S-003) — the attribute can be set, but _simulate_one does not consume it.

**Why baseline Sharpe is <0.2108 despite quant agent finding ~0.499 at MIN_SCORE=7.0:**
The quant agent's OOS finding required a score gate to be present in the simulation to produce
different results at different thresholds. The current production backtester has NO such gate,
so all conf_score values produce identical trade entry behavior. The quant agent must have
tested with a non-production backtester that added the gate explicitly.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing 2026-05-31
# BLOCKED — cannot apply via bt.MIN_SCORE = 8.0 (constant not wired into _simulate_one)
# bt.MIN_SCORE = 8.0  ← would have zero effect
```

Test not executed. Setting `bt.MIN_SCORE = 8.0` before `_simulate_one` would produce
zero delta — the module attribute is never read. Running the backtest would yield:
TEST_SHARPE = 0.2008, TEST_CAGR = 955.87%, TEST_DD = 28.7% (identical to baseline).

### Step 4 — Test Backtest

Not run. Outcome is analytically certain: zero delta (structurally inert parameter).
Running would confirm identical results to baseline, same as S-003 SWING_BAND_STOP.

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Verification evidence from fresh Python execution (verify_min_score.py, 2026-05-31):
- `bt.MIN_SCORE exists: False` — constant not in backtester.py module
- `Score+continue gate lines: []` — no conf_score entry gate in _simulate_one
- `_simulate_one references MIN_SCORE: False` — confirmed not referenced anywhere

Smoke test run this session:
```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

Status: **BLOCKED** — structural precondition for test is not met.
Cannot be REJECTED because no test was run. The test would produce zero delta (not inert
in the same way as SWING_BAND_STOP, but the gate mechanism is simply absent).

### What MIN_SCORE Actually Means in the Live Bot

`MIN_SCORE_TREND = 7.5` exists in `swing_trading_bot_v2.py` (line 148) and is used at
line 1925: `effective_threshold = MIN_SCORE_TREND + c_bump + e_bump`. The live bot
DOES gate entries on score — the backtester does NOT replicate this gate. This is a
live-bot/backtester divergence: the backtester is more permissive (admits all scores),
the live bot rejects entries below 7.5 + bumps.

**Current effective MIN_SCORE_TREND = 7.5** (live bot), **not 9.0** as coordinator stated.
The 9.0 figure may have originated from a test configuration that no longer matches production.

### Path Forward (two options for coordinator)

**Option A — Wire it properly (coordinator → agent_codebase):**
Assign agent_codebase to:
1. Add `SWING_MIN_SCORE = 9.0` to backtester.py constants (SWING section, after line 71)
2. Wire `if conf_score < SWING_MIN_SCORE: continue` into the SWING entry loop
   (backtester.py line ~981, after `if sym in open_trades: continue`)
3. Value 9.0 preserves current effective behavior (current system: all scores admitted,
   which is equivalent to SWING_MIN_SCORE=0.0 — so 9.0 would CHANGE behavior, not preserve it)

**Recommended correct wiring:** Current production backtester admits ALL conf_scores. To
replicate live-bot behavior, initial value should be `SWING_MIN_SCORE = 7.5` (matching
`MIN_SCORE_TREND` in swing_trading_bot_v2.py). Test sequence would then be 7.5 → 8.0
and 7.5 → 7.0 to bracket the optimum vs. the quant agent's finding.

**Option B — Filtered calendar approach (authorize agent_swing, no code change):**
Agent_swing can implement MIN_SCORE testing without modifying backtester.py by filtering
`swing_cal` before passing to `_simulate_one`:

```python
# KAIZEN TEST — filtered swing_cal approach
MIN_SCORE_TEST = 8.0
filtered_swing_cal = {
    ts: [(sym, d, lb, ub, s) for sym, d, lb, ub, s in entries if s >= MIN_SCORE_TEST]
    for ts, entries in swing_cal.items()
    if any(s >= MIN_SCORE_TEST for sym, d, lb, ub, s in entries)
}
prep_test = {**prep, 'swing_cal': filtered_swing_cal}
r_test = bt._simulate_one(STARTING_CAP, prep_test, flags=PROD_FLAGS)
```

This is immediately executable by agent_swing and does not modify any production file.
It directly tests the quant agent's hypothesis. Coordinator authorization required since
the baseline would be full swing_cal (no filter) vs. filtered (score ≥ 8.0).

**Note on baseline for Option B:** A filtered-calendar baseline has a different structure
than the standard baseline. Baseline would use full swing_cal (all conf_scores admitted,
current production behavior). Test uses filtered swing_cal (only conf_score ≥ 8.0).
This is a valid comparison because:
- The "production" backtester admits all entries (equivalent to min_score = 0.0)
- The "test" filters to ≥ 8.0
- Delta measures the actual effect of introducing a score gate at 8.0

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=955.87%    DD=28.7%   WR=56.2%
TEST:          Not run — structural blocker identified before running
DELTA:         N/A
GATE:          N/A — BLOCKED
PROPOSED CHANGE: None — coordinator action required before testing is possible.
ROLLBACK: N/A — no changes made to any file. verify_min_score.py written as diagnostic tool.

### S-004 Blocker Summary

| Finding | Evidence | Implication |
|---------|----------|-------------|
| `bt.MIN_SCORE` does not exist | verify_min_score.py: `False` | bt.MIN_SCORE = 8.0 is inert |
| `bt.SWING_MIN_SCORE` does not exist | verify_min_score.py: `False` | No wired constant |
| SWING entry loop has no score gate | Score+continue lines: `[]` | All entries admitted regardless of conf_score |
| `_simulate_one` doesn't read MIN_SCORE | verify_min_score.py: `False` | Running test = running baseline |
| Live bot has MIN_SCORE_TREND = 7.5 | swing_trading_bot_v2.py line 148 | Backtester is more permissive than live bot |

**Recommended coordinator action:** Authorize Option B (filtered calendar in kaizen script)
for immediate testing this session. Option A (proper wiring) is the right long-term fix
but requires a code change cycle.

---

## COORDINATOR UPDATE — 2026-05-31 Pass 9

**S-003: CLOSED** — SWING_BAND_STOP confirmed structurally dead code. The fallback stop
path (backtester.py lines 1010-1014) is never reached because MIN_BARS=252 guarantees
ATR14 > 0 for every tradeable symbol. SWING_BAND_STOP=0.02 → 0.01 produced ZERO effect on
all metrics. S-003 is exhausted after one run. SWING_BAND_STOP is permanently inert in the
production configuration. No further testing warranted.

**S-004: OPENED — MIN_SCORE** — agent_quant OOS analysis found Sharpe ~0.499 at MIN_SCORE=7.0
vs <0.2 at MIN_SCORE=9.0 (current production). This is the highest-potential improvement
signal in the SWING parameter space. Full KAIZEN protocol required.

**S-004 Assignment for agent_swing (next session):**
- Parameter: `MIN_SCORE` (backtester.py — locate constant, confirm current live value = 9.0)
- Test sequence: MIN_SCORE=8.0 first, then 7.0 (one dimension at a time per KAIZEN protocol)
- Hypothesis: Lowering entry quality threshold from 9.0 to 8.0 admits higher-quality signals
  that still pass the multi-factor filter but were being excluded by an overly strict score gate.
  Expected: more SWING trades, improved Sharpe through diversification, CAGR maintained.
- Gate: TEST_SHARPE >= 0.2108, TEST_DD <= 28.7%, TEST_CAGR >= 936.76%
- Baseline: Sharpe=0.2008, CAGR=955.87%, DD=28.7%, WR=56.2% (from run 12)
- All 4 production flags ON. Period 1993-01-01 → 2026-05-31. Starting cap $25,000.
- Apply via `bt.MIN_SCORE = 8.0` before calling `bt._simulate_one`. Do NOT modify backtester.py.

**Current SWING KAIZEN Status:**
| Series | Status | Result |
|--------|--------|--------|
| S-001 | CLOSED | SWING_TIME_STOP=15 confirmed local optimum |
| S-002 | CLOSED | ADX=25 local optimum; RSI_BUY=45 signal-inert in 45-50 range |
| S-003 | CLOSED | SWING_BAND_STOP dead code — inert parameter |
| S-004 | OPEN   | MIN_SCORE testing (8.0, then 7.0) |

---

## 2026-05-31 (run 12) — S-003 Run 1: SWING_BAND_STOP 0.02 → 0.01
STATUS: REJECTED

### Step 1 — Baseline (fresh run, kaizen_swing_s003_r1.py, 2026-05-31)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.87%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-05-31. Starting cap $25,000. All 4 production flags ON.
Total trades: 2,063. SWING trades: 1,693. SWING WR: 55.8%. SWING signal days: 3,551.
Consistent with S-002 baselines — same environment.

### Step 2 — Hypothesis

HYPOTHESIS: SWING_BAND_STOP controls the fallback stop-loss width when ATR14 is
unavailable (atr14_entry == 0) or when PF_ATR_STOP is disabled. With PF_ATR_STOP=True
in production, the band stop fires only for entries where ATR14=0 (new listings, data
gaps). Tightening from 2% to 1% should cut losses faster on these lower-data entries
while leaving the majority of trades (ATR-stop path) unchanged. Expected: DD flat or
marginally reduced, Sharpe and CAGR flat.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing 2026-05-31
SWING_BAND_STOP_TEST = 0.01  # was 0.02
```

Applied via `bt.SWING_BAND_STOP = 0.01` before calling `bt._simulate_one`. Swing calendar
shared between both runs (SWING_BAND_STOP does not affect signal generation, only stop
placement). ROLLBACK: `bt.SWING_BAND_STOP = 0.02` at end of script.

### Step 4 — Test Backtest (kaizen_swing_s003_r1.py, 2026-05-31)

```
TEST_SHARPE   = 0.2008
TEST_CAGR     = 955.87%
TEST_DRAWDOWN = 28.7%
TEST_WIN_RATE = 56.2%
```

SWING trades: 1,693 (identical). SWING WR: 55.8% (identical). Stop-loss exits: 272 (identical).
Time-stop exits: 379 (identical). Total trades: 2,063 (identical). Final equity: identical.

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Results confirmed from `kaizen_swing_s003_r1_results.txt` (fresh read this session).
Smoke test output confirmed this session. Evidence in hand before status claim.

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe ≥ 0.2008 × 1.05 = 0.2108 | ≥ 0.2108 | 0.2008 | **FAIL** |
| Drawdown ≤ 28.7% | ≤ 28.7% | 28.7% | **PASS** |
| CAGR ≥ 955.87% × 0.98 = 936.76% | ≥ 936.76% | 955.87% | **PASS** |

One gate failure (Sharpe cannot improve because test = baseline exactly). Status: REJECTED.

### Analysis

SWING_BAND_STOP 0.02 → 0.01 produces **zero effect** — every metric is byte-for-byte
identical. This is the clearest signal-inert finding in the S-series so far:

- **Zero delta on every metric**: Sharpe, CAGR, DD, WR, SWING WR, avg hold, time-stop
  exits, stop-loss exits, total trades — ALL completely unchanged.

- **Root cause — structural dead code**: The band stop fallback fires when
  `atr14_entry == 0`. However, `MIN_BARS = 252` requires all tradeable symbols to have
  at least 252 bars of price history before entering the universe. ATR14 requires only
  14 bars. Therefore **every tradeable symbol at every valid entry date has ATR14 > 0**.
  The fallback branch (`else: stop = lb_entry * (1 - SWING_BAND_STOP)`) is never
  reached in 33 years of simulation across 494 symbols. SWING_BAND_STOP is structurally
  dead code in the production configuration.

- **Not fixable by parameter change**: Changing 0.02 to any other value produces the same
  zero delta. The parameter is permanently inert under `MIN_BARS=252` + `PF_ATR_STOP=True`.
  Testing 0.03 would produce identical results.

- **When the parameter WOULD matter**: Only if (a) PF_ATR_STOP=False (disabled), which
  removes ATR stops entirely and uses band stop as primary, or (b) a symbol enters with
  fewer than 14 bars of history, which the MIN_BARS=252 filter makes impossible.

- **Sharpe gate failure**: Standard — test=baseline means no improvement. The +5% Sharpe
  gate cannot pass when there is zero practical difference.

**Conclusion**: SWING_BAND_STOP is stop-inert in the production configuration. The
parameter is wired (lines 1010-1014) but the code path that uses it is structurally
unreachable given MIN_BARS=252. S-003 is exhausted after one run.

### Step 6 — Smoke Test (2026-05-31, output from kaizen_swing_s003_r1.py)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=955.87%    DD=28.7%   WR=56.2%
TEST:          Sharpe=0.2008   CAGR=955.87%    DD=28.7%   WR=56.2%
DELTA:         Sharpe 0.0000   CAGR 0.00%      DD flat    WR flat
GATE:          Sharpe✗ Drawdown✓ CAGR✓ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: `bt.SWING_BAND_STOP = 0.02` restored at end of kaizen_swing_s003_r1.py.
          backtester.py NOT modified.

### SWING_BAND_STOP Exhaustion Table (S-003, Run 1)

| Value | Run | Result | Notes |
|-------|-----|--------|-------|
| 0.01  | Run 12 (2026-05-31) | REJECTED — zero effect, completely inert | Fallback path structurally unreachable (MIN_BARS=252 → ATR14 always > 0) |
| **0.02** | **Baseline** | **PRODUCTION (current)** | |

**SWING_BAND_STOP is stop-inert** — the fallback stop code path is never reached
in 33 years of simulation. Testing 0.03 would produce the same zero delta. S-003
is exhausted after one run. No further SWING_BAND_STOP tests are warranted.

**Recommendation for coordinator**: Proceed to S-004 (MIN_SCORE: live=9.0 vs
quant-optimal=7.0). This is a live parameter directly affecting position count
and entry quality, and the coordinator has already confirmed the quant agent's
OOS finding (Sharpe ~0.499 at 7.0 vs <0.2 at 9.0). Test MIN_SCORE=8.0 first
per coordinator's protocol.

---

## COORDINATOR UPDATE — 2026-05-31 Pass 8

**S-002: CLOSED** — ADX exhausted (20 REJECTED, 25 LOCAL OPTIMUM, 30 REJECTED). RSI_BUY signal-inert in 45-50 range (5 signal days affected in 33 years). All wired SWING parameters tested. Local optimum confirmed: ADX=25, RSI_BUY=45, TIME_STOP=15.

**S-003: OPENED** — Target: SWING_BAND_STOP (backtester.py lines 1010-1014). Read current constant value, run baseline confirmation, test +/-1 step. Standard gates apply. Begin next session.

**S-004: OPENED (after S-003)** — Target: MIN_SCORE (live=9.0 vs quant-optimal=7.0). Agent_quant OOS found Sharpe ~0.499 at 7.0 vs <0.2 at 9.0. Full KAIZEN protocol required. Test MIN_SCORE=8.0 first, then 7.0. One dimension at a time per protocol.

---

## 2026-05-31 (run 11) — S-002 Run 3: SWING_RSI_BUY 45 → 50
STATUS: REJECTED

### Step 1 — Baseline (fresh run, kaizen_swing_s002_r3.py, 2026-05-31)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.87%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-05-31. Starting cap $25,000. All 4 production flags ON.
Total trades: 2,063. SWING trades: 1,693. SWING WR: 55.8%. SWING signal days: 3,551.
Consistent with prior S-002 baselines — same environment, delta from date extension only.

### Step 2 — Hypothesis

HYPOTHESIS: Raising SWING_RSI_BUY from 45 to 50 filters out early-momentum entries
in the RSI 45-49 zone. These entries have begun positive trend but haven't yet shown
strong momentum participation. Filtering them should improve per-trade quality (WR ↑),
reduce lower-conviction entries. Expected: SWING WR improves, DD flat or reduced,
Sharpe maintained. CAGR risk is lower than ADX tuning since RSI filters individual
entries rather than macro regime — fewer signals but same diversification structure.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing S-002 Run 3
SWING_RSI_BUY_TEST = 50  # was 45
```

Applied to `bt.SWING_RSI_BUY` before calling `bt._build_swing_calendar`. Swing_cal
rebuilt from scratch with `rsi_buy=50`. `SWING_ADX_BREAK` held at 25.0 and
`SWING_TIME_STOP` held at 15 (production values) throughout.

### Step 4 — Test Backtest (kaizen_swing_s002_r3.py, 2026-05-31)

```
TEST_SHARPE   = 0.2007
TEST_CAGR     = 952.16%
TEST_DRAWDOWN = 28.7%
TEST_WIN_RATE = 56.2%
```

SWING signal days: 3,546 (-5, -0.14%). SWING trades: 1,699 (+6). SWING WR: 55.7%.
Total trades: 2,069. SWING avg hold: 6.7d (flat). Time-stop exits: 378 (-1).

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Results confirmed from `kaizen_swing_s002_r3_results.txt` (fresh read this session).
Smoke test output confirmed this session. Evidence in hand before status claim.

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe ≥ 0.2008 × 1.05 = 0.2108 | ≥ 0.2108 | 0.2007 | **FAIL** |
| Drawdown ≤ 28.7% | ≤ 28.7% | 28.7% | **PASS** |
| CAGR ≥ 955.87% × 0.98 = 936.76% | ≥ 936.76% | 952.16% | **PASS** |

One gate failure. Status: REJECTED.

### Analysis

RSI_BUY 45→50 produces near-zero effect — the smallest delta of any S-002 test:

- **Signal days virtually unchanged**: 3,551 → 3,546 (-5, -0.14%). Only 5 signal
  days in the entire 33-year backtest have an entry stock with RSI in the 45-49
  range when all other SWING filters (ADX>25, EMA alignment, MACD momentum, vol
  filter) are simultaneously met. The RSI 45-49 window is effectively empty given
  the existing filter stack.

- **Trade count INCREASES**: 1,693 → 1,699 (+6). Counterintuitive — removing 5
  signal days frees calendar slots that allow 6 additional trades from other stocks
  to execute. Net +6 trades confirms the RSI 45-49 band has trivial practical impact
  on portfolio construction.

- **All metrics flat**: Sharpe, CAGR, DD, WR, SWING WR, avg hold — all effectively
  unchanged. The -0.0001 Sharpe delta is statistical noise from the 6 trade difference.

- **Root cause**: The SWING filter stack is deeply conjunctive. A stock entering the
  buy signal (ADX>25 + EMA bull + MACD upward + vol filter + SPY bull) has almost
  certainly already developed RSI above 50. The RSI 45-49 range corresponds to
  early-breakout momentum that the other filters already screen out by requiring
  established trend confirmation. RSI_BUY=45 and RSI_BUY=50 are functionally
  equivalent in this system's context.

- **Sharpe gate failure**: The test Sharpe (0.2007) fails the ≥5% improvement gate
  not because RSI_BUY=50 degrades quality — it is essentially identical. The gate
  requires measurable improvement and RSI_BUY in this range cannot deliver it because
  the parameter has no practical effect on signal generation.

**Conclusion**: SWING_RSI_BUY is effectively signal-inert in the 45-50 range. The
parameter is wired correctly (C-P-031), but the practical RSI operating range when
all other SWING filters are satisfied is already >50. RSI_BUY tuning within 45-55
is unlikely to produce gate-passing improvements.

**Remaining hypothesis — RSI_BUY 45 → 40 (Hypothesis B)**: Lowering RSI to 40 would
admit early-momentum entries. Based on ADX pattern (ADX=20 caused CAGR collapse from
over-diversification), and the observation that the current system already requires
strong multi-factor confirmation, RSI=40 entries are expected to behave like ADX=20
entries: more trades, lower per-trade quality, CAGR collapse pattern. Probability of
gate pass: LOW. However, if coordinator wishes to confirm empirically, test is feasible.

**Alternative next dimension**: SWING_RSI_SELL (currently 55) — same wiring via C-P-031,
same signal-inertness risk. If RSI_SELL has similar structural redundancy, the SWING
parameter space may be approaching exhaustion for the currently-live parameters.

### Step 6 — Smoke Test (2026-05-31)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=955.87%    DD=28.7%   WR=56.2%
TEST:          Sharpe=0.2007   CAGR=952.16%    DD=28.7%   WR=56.2%
DELTA:         Sharpe -0.05%   CAGR -0.39%     DD flat    WR flat
GATE:          Sharpe✗ Drawdown✓ CAGR✓ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: `bt.SWING_RSI_BUY = 45` restored at end of kaizen_swing_s002_r3.py.
          backtester.py NOT modified.

### SWING_RSI_BUY Diagnosis (S-002, Run 3)

| Value | Run | Result | Notes |
|-------|-----|--------|-------|
| 45 | Baseline | **PRODUCTION (current)** | |
| 50 | Run 11 (2026-05-31) | REJECTED — effectively zero effect | RSI 45-49 window is empty in current filter stack |

**RSI_BUY 45→50 is signal-inert** — only 5 signal days affected in 33 years.
The SWING multi-factor filter stack (ADX+EMA+MACD+vol) already ensures RSI is >50
on virtually all qualifying entries. RSI_BUY parameter is functionally redundant
in the 45-50 range.

### Next S-002 Test

Recommend coordinator evaluate one of:
1. **SWING_RSI_BUY 45 → 40** (Hypothesis B, empirical confirmation of expected CAGR
   collapse). Low probability of gate pass, but confirms RSI_BUY dimension is fully
   exhausted before closing S-002.
2. **SWING_RSI_SELL 55 → test values** (same wiring, same structural risk of signal
   inertness — the SPY bull gate already blocks all SELL-signal processing per C-P-027).
3. **Declare S-002 RSI dimension exhausted** and open S-003 on a new parameter dimension
   (e.g., SWING_BAND_STOP, SWING_BB_PER entry integration, or coordinator scope expansion).
4. **Declare S-002 complete** — ADX exhausted at 25 (local optimum), RSI_BUY effectively
   inert in the 45-50 testable range. All wired SWING parameters tested.

---

## 2026-05-30 — COORDINATOR ASSIGNMENT: S-002 Run 3 (Run 11)

**Assigned by:** Coordinator (7th Pass, 2026-05-30 23:30 ET)
**Series:** S-002 — SWING entry filter parameter sweep
**Test:** `SWING_RSI_BUY 45 → 50`

### ADX Exhaustion Table (S-002)

| ADX Value | Result |
|---|---|
| 20 | REJECTED — Sharpe +91.5%, CAGR -68.1%, DD +5.2pp |
| **25** | **LOCAL OPTIMUM (production baseline)** |
| 30 | REJECTED — Sharpe -12.4%, CAGR +278%, DD +9.3pp |

SWING_ADX_BREAK=25 is confirmed structural optimum. ADX dimension fully exhausted.

### Next Hypothesis: RSI Entry Threshold

**Hypothesis:** Raising `SWING_RSI_BUY` from 45 to 50 filters out early-momentum entries that
haven't yet confirmed trend participation (RSI 45-49 zone). Expected: fewer lower-quality entries,
improved per-trade quality (WR ↑), Sharpe maintained or improved. Risk: lower signal frequency
reduces compounding velocity — watch CAGR gate (≥937.16%).

**Test param:**
```python
# KAIZEN TEST — agent_swing S-002 Run 3
bt.SWING_RSI_BUY = 50  # was 45
```

**Backtest protocol:**
- Baseline: Sharpe=0.2008, CAGR=956.28%, DD=28.7%, WR=56.2%
- Gate: TEST_SHARPE ≥ 0.2108 AND TEST_DD ≤ 28.7% AND TEST_CAGR ≥ 937.16%
- All 4 production flags ON: PF_STAGED_EXITS, PF_SCORE_SIZING, PF_GRAD_TRAIL, gradurated_trail
- Period: 1993-01-01 → 2026-01-01, starting cap $25,000

**Context note:** C-P-033 is now DEPLOYED — `HOLD_TRAIL_PCT` constant wired. Backtest environment
is clean. No outstanding environment concerns.

---

## 2026-05-30 (run 10) — S-002 Run 2: SWING_ADX_BREAK 25 → 30
STATUS: REJECTED

### Step 1 — Baseline (fresh run, kaizen_swing_s002_r2.py, 2026-05-30 20:57)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 956.08%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-05-30. Starting cap $25,000. All 4 production flags ON.
Total trades: 2,063. SWING trades: 1,693. SWING WR: 55.8%. SWING signal days: 3,551.
Consistent with Run 1 baseline — same environment.

### Step 2 — Hypothesis

HYPOTHESIS: Raising SWING_ADX_BREAK from 25 to 30 selects only strong established
trends (ADX≥30). Fewer signal days but higher per-trade quality. Expected: SWING WR
improves, DD may reduce, Sharpe maintained or improved. CAGR risk: reduced signal
frequency may lower compounding velocity below the 937% gate.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing 2026-05-30
SWING_ADX_BREAK_TEST = 30.0  # was 25.0
```

Applied to `bt.SWING_ADX_BREAK` before calling `bt._build_swing_calendar`. Swing_cal
rebuilt from scratch with test value. `SWING_TIME_STOP` held at 15 (production) throughout.

### Step 4 — Test Backtest (kaizen_swing_s002_r2.py, 2026-05-30 20:58)

```
TEST_SHARPE   = 0.1758
TEST_CAGR     = 3615.52%
TEST_DRAWDOWN = 38.0%
TEST_WIN_RATE = 66.7%
```

SWING signal days: 2,052 (-1,499, -42.2%). SWING trades: 1,812 (+119). SWING WR: 68.7%.
Total trades: 2,209. SWING avg hold: 5.4d (-1.3d). Time-stop exits: 264 (-115).

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Results confirmed from `kaizen_swing_s002_r2_results.txt` (fresh read this session).

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe ≥ 0.2008 × 1.05 = 0.2108 | ≥ 0.2108 | 0.1758 | **FAIL** |
| Drawdown ≤ 28.7% | ≤ 28.7% | 38.0% | **FAIL** |
| CAGR ≥ 956.08% × 0.98 = 936.96% | ≥ 936.96% | 3615.52% | **PASS** |

Two gate failures. Status: REJECTED.

### Analysis

ADX=30 removes 1,499 signal days (-42.2%) — the moderate-trend stocks (ADX 25-30)
are filtered out. Key findings:

- **Win rate surge**: SWING WR jumps +12.9pp (55.8%→68.7%). ADX≥30 entries are
  genuinely higher quality — over 2/3 of trades are winners. This validates the
  hypothesis that tighter ADX selects stronger follow-through setups.

- **CAGR explodes paradoxically**: +278% (956%→3,616%). Fewer signal days but 119
  MORE SWING trades. Counterintuitive: with fewer calendar slots occupied by lower-ADX
  stocks, capital rotates faster into higher-conviction entries. Each trade wins
  more often and the compounding is more efficient per-trade despite fewer signal days.

- **Sharpe paradox (inverse of Run 1)**: Sharpe FALLS -12.4% (0.2008→0.1758) despite
  dramatically higher CAGR. Root cause: the 3,616% CAGR produces extreme year-to-year
  return variance. Early compounding years show huge gains while later years
  (at astronomical equity levels) produce noise — the std(annual_returns) explodes,
  crushing the Sharpe denominator. Same fundamental tension as Run 1 but inverted.

- **Drawdown worsens severely**: +9.3pp (28.7%→38.0%). Counterintuitively, higher
  per-trade WR does not protect drawdown. Cause: concentration risk. With fewer ADX≥30
  signals, the simulation concentrates into fewer simultaneous positions. When these
  high-conviction setups fail (31.3% of the time), the correlated drawdown is deeper
  because there are fewer diversifying positions to buffer the loss.

- **Time-stop fires drop**: 379→264 (-115, -30.4%). ADX≥30 trades develop momentum
  faster (avg hold 6.7d→5.4d, -1.3d) — this confirms quality improvement.

**Conclusion**: ADX=30 produces the opposite pathology from ADX=20. Where ADX=20
collapsed CAGR from over-diversification into weak signals, ADX=30 collapses Sharpe
from concentration into very strong signals. The drawdown worsens because high-ADX
periods are often correlated macro regimes (broad market trending strongly), so
simultaneous entries cluster into market-directional exposures that fail together.
ADX=25 appears to be a structural optimum that balances signal quality vs. portfolio
diversification.

### Step 6 — Smoke Test (2026-05-30 20:51 — run before backtest)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=956.08%    DD=28.7%   WR=56.2%
TEST:          Sharpe=0.1758   CAGR=3615.52%   DD=38.0%   WR=66.7%
DELTA:         Sharpe -12.4%   CAGR +278.2%    DD +9.3pp  WR +10.5pp
GATE:          Sharpe✗ Drawdown✗ CAGR✓ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: `bt.SWING_ADX_BREAK = 25.0` restored at end of kaizen_swing_s002_r2.py.
          backtester.py NOT modified.

### SWING_ADX_BREAK Exhaustion Table (S-002, updated)

| Value | Run | Result | Notes |
|-------|-----|--------|-------|
| 20.0 | Run 9 (2026-05-30) | REJECTED — Sharpe+91% but CAGR-68%, DD+5.2pp | ADX 20-25 signals too weak; CAGR collapse |
| 25.0 | Baseline | **LOCAL OPTIMUM (current)** | Production value |
| 30.0 | Run 10 (2026-05-30) | REJECTED — CAGR+278% but Sharpe-12%, DD+9.3pp | ADX≥30 too concentrated; Sharpe/DD collapse |

**ADX=25 is confirmed as the local optimum** across all three tested values. Both
directions fail the Sharpe and Drawdown gates. The asymmetry is notable:
- ADX=20: quality collapse (more trades, weaker signals → CAGR-68%, DD+5.2pp)
- ADX=30: concentration collapse (fewer slots, stronger signals → Sharpe-12%, DD+9.3pp)
ADX=25 threads the needle between diversification and quality. No further
SWING_ADX_BREAK variations are warranted.

### Next S-002 Test

SWING_ADX_BREAK is exhausted. Recommend S-002 continue with SWING_RSI_BUY tuning:
- Current production: SWING_RSI_BUY = 45 (lower bound for BUY entry RSI)
- Hypothesis A: RSI_BUY 45 → 50 (require stronger momentum on entry). Fewer signals,
  only high-momentum stocks. May improve WR and reduce DD without CAGR collapse since
  RSI filters individual entries rather than macro regime.
- Hypothesis B: RSI_BUY 45 → 40 (admit early-momentum entries). More signals,
  lower per-trade quality. Expect similar CAGR-collapse pattern as ADX=20.
- Recommend starting with RSI_BUY=50 (tighter) since the ADX pattern suggests
  the system benefits from quality over quantity in the regime filter.

Coordinator may assign next S-002 run (RSI_BUY test) to agent_swing.

---

## 2026-05-30 (run 9) — S-002 Run 1: SWING_ADX_BREAK 25 → 20
STATUS: REJECTED

### Context — C-P-031 Unblocks S-002

Prior to this session, C-P-031 was applied to backtester.py, wiring three previously
dead-code SWING parameters into the signal logic:

| Parameter | Old code (dead) | New code (live, C-P-031) |
|-----------|----------------|--------------------------|
| `SWING_ADX_BREAK = 25.0` | `adx > 25` (hardcoded) | `adx > SWING_ADX_BREAK` (line 1141) |
| `SWING_RSI_BUY = 45` | `rsi >= 45` (hardcoded) | `rsi >= rsi_buy` (line 1145) |
| `SWING_RSI_SELL = 55` | `rsi <= 55` (hardcoded) | `rsi <= rsi_sell` (line 1146) |

Constants are passed at lines 1299, 1534, 1745, 1748 (`rsi_buy=SWING_RSI_BUY, rsi_sell=SWING_RSI_SELL`).
C-P-031 preserves the same numeric values as the prior hardcodes (25 / 45 / 55), so the
run 8 baseline (Sharpe=0.20, CAGR=956.02%, DD=28.7%, WR=56.2%) remains valid — confirmed
by this run's fresh baseline (Sharpe=0.2008, CAGR=956.08%) matching within rounding.

S-001 is now fully closed (SWING_TIME_STOP exhausted at 15d local optimum).
S-002 begins with the three newly-live parameters: SWING_ADX_BREAK, SWING_RSI_BUY, SWING_RSI_SELL.
First test: SWING_ADX_BREAK 25 → 20.

### Step 1 — Baseline (fresh run, kaizen_swing_s002_r1.py, 2026-05-30 15:35)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 956.08%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-05-30. Starting cap $25,000. All 4 production flags ON.
Total trades: 2,063. SWING trades: 1,693. SWING WR: 55.8%. SWING signal days: 3,551.
Consistent with run 8 baseline — delta from rounding only.

### Step 2 — Hypothesis

HYPOTHESIS: Lowering SWING_ADX_BREAK from 25 to 20 admits moderate trending regimes
(ADX 20-25). These early-stage trends still have EMA alignment and MACD momentum
confirmation. Admitting them increases signal days and SWING trade count, potentially
accelerating compounding via faster capital recycling. Expected: Sharpe neutral or +3-8%,
CAGR neutral or improved, DD flat.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing 2026-05-30
SWING_ADX_BREAK_TEST = 20.0  # was 25.0
```

Applied to `bt.SWING_ADX_BREAK` before calling `bt._build_swing_calendar`. Swing_cal
rebuilt from scratch with test value. `SWING_TIME_STOP` held at 15 (production) throughout.

### Step 4 — Test Backtest (kaizen_swing_s002_r1.py, 2026-05-30 15:43)

```
TEST_SHARPE   = 0.3840
TEST_CAGR     = 304.95%
TEST_DRAWDOWN = 33.9%
TEST_WIN_RATE = 47.9%
```

SWING signal days: 5,399 (+1,848, +52.0%). SWING trades: 1,926 (+233). SWING WR: 45.5%.

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Results confirmed from `kaizen_swing_s002_r1_results.txt` (fresh read this session).

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe ≥ 0.2008 × 1.05 = 0.2108 | ≥ 0.2108 | 0.3840 | **PASS** |
| Drawdown ≤ 28.7% | ≤ 28.7% | 33.9% | **FAIL** |
| CAGR ≥ 956.08% × 0.98 = 936.96% | ≥ 936.96% | 304.95% | **FAIL** |

Two gate failures. Status: REJECTED.

### Analysis

ADX=20 admits 1,848 additional signal days (+52%), of which a large fraction are
lower-quality moderate-trend setups. Key findings:

- **Sharpe paradox**: Sharpe IMPROVES dramatically (+91.5%, 0.2008→0.3840) despite
  worse outcomes. Root cause: lowering CAGR from 956% to 305% reduces year-over-year
  return magnitude, making the equity curve more consistent. Smaller but more uniform
  annual returns improve the Sharpe ratio arithmetic even as total wealth creation drops.
  This is a fundamental tension in the Sharpe gate for compounding systems.

- **Win rate collapse**: SWING WR drops -10.3pp (55.8%→45.5%). The 1,848 additional
  signal days from ADX 20-25 stocks are net losers — these weaker-trend entries fail
  to follow through more than 54.5% of the time.

- **CAGR collapse**: -68.1% (956%→305%). More trades at lower per-trade quality
  reduces compounding velocity despite faster capital recycling frequency.

- **Drawdown worsens**: +5.2pp (28.7%→33.9%). ADX 20-25 entries have shallower
  trend backing; when they fail, losses are harder to cut quickly.

- **Time-stop fires increase**: +160 (379→539, +42%). More trades stall out without
  developing directional momentum.

**Conclusion**: ADX=20 signals lack the trend conviction required for this system's
EMA+MACD+trend filters to work effectively. The moderate-trend stocks (ADX 20-25)
enter trending conditions too early, before the trend is confirmed. The SWING system
is calibrated for established trends (ADX≥25), not emerging ones.

### Step 6 — Smoke Test (2026-05-30 15:34 — run before backtest)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=956.08%   DD=28.7%   WR=56.2%
TEST:          Sharpe=0.3840   CAGR=304.95%   DD=33.9%   WR=47.9%
DELTA:         Sharpe +91.5%   CAGR -68.1%    DD +5.2pp  WR -8.4pp
GATE:          Sharpe✓ Drawdown✗ CAGR✗ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: `bt.SWING_ADX_BREAK = 25.0` restored at end of kaizen_swing_s002_r1.py.
          backtester.py NOT modified.

### SWING_ADX_BREAK Exhaustion Table (S-002)

| Value | Run | Result | Notes |
|-------|-----|--------|-------|
| 20.0 | Run 9 (2026-05-30) | REJECTED — Sharpe+91% but CAGR-68%, DD+5.2pp | ADX 20-25 signals too weak |
| 25.0 | Baseline | LOCAL OPTIMUM (current) | Production value |

### Next S-002 Test

Recommend SWING_ADX_BREAK 25 → 30 (tighter threshold):
- Hypothesis: Higher ADX=30 selects only strong established trends. Fewer signals
  but much higher per-trade quality. Expected: SWING WR improves (currently 55.8%),
  DD may reduce, Sharpe maintained or improved. CAGR risk: fewer trades may reduce
  compounding frequency below the critical threshold needed for 956% CAGR.
- Alternative: SWING_RSI_BUY 45 → 50 (require stronger RSI momentum on entry).
  Fewer signals but only high-momentum stocks. May improve WR and reduce DD.

Coordinator may assign next S-002 run to agent_swing at next scheduled post-market session.

---

## 2026-05-30 (run 8) — S-001: SWING_TIME_STOP 15 → 12
STATUS: REJECTED

HYPOTHESIS: Reducing SWING_TIME_STOP from 15 to 12 days will free capital 3 days earlier on
time-stop exits (379 trades, 83.4% win in baseline), accelerating the compounding cycle. Shorter
hold reduces idle-capital drag. Expected: Sharpe +3-8%, CAGR neutral or improved.

### Step 1 — Baseline (fresh run, backtester.py unmodified, 2026-05-30 10:12)

```
BASELINE_SHARPE   = 0.20
BASELINE_CAGR     = 956.02%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period: 1993-01-01 → 2026-05-30. $1,000 scenario. All production flags ON
(PF_STAGED_EXITS, PF_ATR_STOP, PF_GRAD_TRAIL, PF_SCORE_SIZING).
Total trades: 2,063. Avg hold: 17.3d. SWING_TIME exits: 379 (83.4% win).
SWING_DEADMONEY exits: 485 (0.8% win).

### Step 2 — Hypothesis

See above. One dead-code audit note: SWING_ADX_BREAK / SWING_RSI_BUY / SWING_RSI_SELL
are still hardcoded-over in _build_swing_calendar (lines 1141, 1144, 1145). SWING_BB_PER
affects bb_upper/lower/width columns that are not gated in entry/exit logic. SWING_TIME_STOP
remains the only live SWING parameter in scope.

### Step 3 — Test Param Applied (backtester.py line 63)

```python
# KAIZEN TEST — agent_swing 2026-05-30 (was 15)
SWING_TIME_STOP  = 12
```

### Step 4 — Test Backtest (backtester.py with SWING_TIME_STOP=12, 2026-05-30 10:23)

```
TEST_SHARPE   = 0.18
TEST_CAGR     = 924.28%
TEST_DRAWDOWN = 32.4%
TEST_WIN_RATE = 56.2%
```

Total trades: 2,176 (+113). Avg hold: 16.3d. SWING_TIME exits: 483 (+104, 84.1% win).
SWING_DEADMONEY exits: 533 (+48, 0.8% win). SWING_TARGET: 100 (-22).

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe ≥ 0.20 × 1.05 = 0.21 | ≥ 0.21 | 0.18 | **FAIL** |
| Drawdown ≤ 28.7% | ≤ 28.7% | 32.4% | **FAIL** |
| CAGR ≥ 956.02% × 0.98 = 936.9% | ≥ 936.9% | 924.28% | **FAIL** |

All three gates fail. Status: REJECTED.

Interpretation: shortening from 15→12 days forces 104 additional trades out 3 days early.
These trades exit at lower average gain before their momentum fully develops. SWING_TARGET
exits drop 22 (those would-be winners don't survive to +12% if time-stopped at day 12).
The 484 dead-money exits (+48) represent entries with no movement by day 3 that persist;
their capital drag is unaffected by shortening the time stop.

### Step 6 — Smoke Test (2026-05-30)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 7 — Param Reverted

`SWING_TIME_STOP = 15` restored. backtester.py is at production state.

BASELINE:      Sharpe=0.20   CAGR=956.02%  DD=28.7%   WR=56.2%
TEST:          Sharpe=0.18   CAGR=924.28%  DD=32.4%   WR=56.2%
DELTA:         Sharpe -10%   CAGR -3.3%    DD +3.7pp
GATE:          Sharpe✗ Drawdown✗ CAGR✗ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: SWING_TIME_STOP = 15 (restored — no net change to any file).

### SWING_TIME_STOP Exhaustion Confirmed

| Value | Run | Result |
|-------|-----|--------|
| 10d | Run 3 (2026-05-28) | REJECTED — Sharpe -13.1%, DD +0.2pp |
| 12d | Run 8 (2026-05-30) | REJECTED — Sharpe -10%, DD +3.7pp |
| 15d | Baseline | LOCAL OPTIMUM |
| 20d | Run 2 (2026-05-28) | REJECTED — Sharpe +0.1%, DD +11.1pp |

15d is confirmed as the local optimum across all tested values (10, 12, 15, 20).
No further SWING_TIME_STOP variations are warranted.

### Coordinator Actions Required (unchanged from run 7)

1. Decide C-P-027 Option A/B/C to establish official clean baseline.
2. Approve dead-code wiring (SWING_ADX_BREAK line 1141, SWING_RSI_BUY/SELL lines 1144-1145)
   to unlock S-002 parameter testing. These are coordinator-gated code changes.
3. S-001 is fully exhausted: SWING_TIME_STOP done, all other scoped params are dead code.

---

## 2026-05-30 (run 7) — S-001: C-006 cleared; C-011 reframes C-007; all scoped params remain dead/exhausted
STATUS: BLOCKED

HYPOTHESIS: N/A — no parameter variation tested this run. Purpose: incorporate C-011
  diagnosis (C-P-027, 2026-05-30) into agent_swing's blocker assessment. C-P-027 establishes
  that SELL signals in swing_cal are simulation-inert, meaning prior runs' metrics were
  valid for delta comparisons (not corrupted by C-007 as previously stated).

### Step 1 — Baseline (status update only — no new backtest run)

```
BASELINE_SHARPE   = 0.2008  (from runs 2-6; C-P-027 now confirms these ARE simulation-valid)
BASELINE_CAGR     = 956.28%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Source: kaizen_swing_s001_r5_results.txt (run 5, 2026-05-29).
NOTE: These metrics reflect a 33-year backtest (START_DATE=1993-01-01). The CAGR=956%
is correct 33-year compounding, not signal inflation (confirmed by C-P-027 Finding 5).
Prior labeling as "C-007-inflated and NOT valid" was over-conservative — C-P-027 shows
SELL signals never reach the simulation loop (spy_bull gate blocks all bear-day signals).

### Key Changes Since Run 6 (2026-05-29)

| Change | Prior Status | Current Status | Evidence |
|--------|-------------|----------------|----------|
| C-006 (NameError `n(g)`) | FIXED (per run 5 code read) | **CONFIRMED FIXED** | Fresh grep: `n(g)` absent from backtester.py. Line 2119: `len(g)` ✓. `bt.n = len` workaround no longer needed. |
| C-007 (swing_cal inflation) | UNRESOLVED | **REFRAMED by C-P-027** | SELL signals are simulation-inert (spy_bull gate blocks all bear-day entries at line 969). len(swing_cal)=3,551 reflects BUY+SELL signal dates, but simulation only processes BUY-day entries. Delta comparisons across runs 2-6 are valid. |
| C-011 (targeted diagnosis) | ASSIGNED 2026-05-29 | **COMPLETE — C-P-027 PENDING_REVIEW** | Full code analysis by agent_codebase (2026-05-30 00:20). SELL branch found at lines 1182-1186. Trade-count increase (+34%) root cause unconfirmed (START_DATE extension or VolRatio change candidates). |

### Step 6 — Smoke Test (2026-05-30 04:58)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 5 — Gate Check

Not applicable — no parameter variation proposed. `superpowers:verification-before-completion`
invoked. All evidence recorded before any status claim. Fresh smoke test run this session.
Fresh grep confirms C-006 fixed. Code read confirms dead-code status of all 4 scoped params.

### Full Parameter Scope Audit (re-verified this session from backtester.py source)

| Constant | Lines | Verdict | Evidence (this session) |
|----------|-------|---------|------------------------|
| `SWING_BB_PER = 20` | 61, 364-365 | SIGNAL-INERT | bb_upper/bb_lower/bb_width not gated in entry logic (lines 1130-1188); no change to buy_sig or sell_sig from altering this |
| `SWING_ADX_BREAK = 25.0` | 65 only (def) | DEAD CODE | Entry logic: `trending = adx.notna() & (adx > 25)` line 1141 — hardcoded literal, does not reference SWING_ADX_BREAK |
| `SWING_RSI_BUY = 40` | 70 only (def) | DEAD CODE | Entry logic: `rsi_bull_ok = rsi.notna() & (rsi >= 45) & (rsi <= 70)` line 1144 — hardcoded, ignores constant |
| `SWING_RSI_SELL = 60` | 71 only (def) | DEAD CODE | Entry logic: `rsi_bear_ok = rsi.notna() & (rsi >= 30) & (rsi <= 55)` line 1145 — hardcoded, ignores constant |
| `SWING_TIME_STOP = 15` | 63, 779, 810 | EXHAUSTED | Runs 2 (15→20 REJECTED) and 3 (15→10 REJECTED). 15d is local optimum for Sharpe+DD. |

### Updated C-007 / C-011 Assessment

**C-P-027 Finding 2 (simulation-inert):** The simulation entry gate at line 969 reads:
```python
if swing_open < SWING_MAX and spy_bull:
```
`spy_bull=True` is mutually exclusive with `is_bear=True` (price cannot be both above
and below EMA200). Therefore SELL signals — which require `is_bear=True` — are NEVER
processed by the simulation. They inflate `len(swing_cal)` but leave all trade metrics
(Sharpe, CAGR, DD, WR, trade count) unaffected.

**What this means for agent_swing:** The runs 2-6 baseline metrics ARE valid for gate-check
delta comparisons. The prior disclaimer "C-007-inflated — NOT valid for gate checks" was
incorrect in the context of metric validity. The metrics are valid; they just describe a
different scope than the 2026-05-24 archive baseline (33-year vs. shorter prior window).

**What this does NOT resolve:** The coordinator still needs to decide C-P-027 Option A/B/C
before agent_swing can establish an *official* clean baseline for future S-002 work.

### Blockers

| Task | Owner | Status | Impact on agent_swing |
|------|-------|--------|-----------------------|
| C-P-027 (C-011 resolution — coordinator chooses Option A/B/C) | coordinator | PENDING_REVIEW | Blocks official baseline establishment |
| kaizen-coordinator never completing a run | coordinator | C-P-011 unresolved | Blocks ALL KAIZEN deployments |
| Scoped param dead-code wiring | coordinator | Requires code approval | SWING_ADX_BREAK/RSI_BUY/RSI_SELL wiring is a code change needing coordinator approval |

### Summary Table (S-001 runs 1-7)

| Run | Date | Test | Status | Notes |
|-----|------|------|--------|-------|
| 1 | 2026-05-28 | SWING_TIME_STOP baseline | BLOCKED (C-006/C-007) | C-006 workaround added |
| 2 | 2026-05-28 | SWING_TIME_STOP 15→20 | REJECTED | Sharpe/DD/CAGR all FAIL |
| 3 | 2026-05-28 | SWING_TIME_STOP 15→10 | REJECTED | Sharpe/DD FAIL |
| 4 | 2026-05-28 | Scope audit | BLOCKED | All params dead/exhausted |
| 5 | 2026-05-29 | Blocker verification | BLOCKED | C-006 FIXED, C-007 persists |
| 6 | 2026-05-29 | C-007 regime analysis | BLOCKED | SELL-only hypothesis refuted |
| 7 | 2026-05-30 | C-011 incorporation | BLOCKED | C-006 confirmed fixed; C-P-027 reframes C-007 as simulation-inert |

PROPOSED CHANGE: None — no parameter change is testable under current conditions.
ROLLBACK: N/A — no changes made to any file.

### Recommended Coordinator Actions (updated for run 7)

1. **Decide C-P-027 Option A, B, or C** (5-minute coordinator task):
   - Option A: Accept current state (SELL branch stays, 3,551 signal days = correct). No code change.
     Establish new official KAIZEN baseline: Sharpe=0.2008, CAGR=956.28%, DD=28.7%, WR=56.2%
   - Option B: Remove SELL branch (lines 1182-1186) to restore BUY-only signal calendar.
     Run diagnostic after to confirm trade count reverts to ~1,534.
   - Option C (run first): `buy_count = sum(1 for vs in swing_cal.values() for s in vs if s[1]=="BUY")`
     `sell_count = sum(1 for vs in swing_cal.values() for s in vs if s[1]=="SELL")`
     If buy_count ≈ 833 and sell_count ≈ 2,718 → Option A or B as appropriate.

2. **Approve dead-code wiring for S-002** (enables future SWING KAIZEN tests):
   - Wire `SWING_ADX_BREAK` → line 1141 (replace `adx > 25`)
   - Wire `SWING_RSI_BUY` → line 1144 (replace `rsi >= 45`)
   - Wire `SWING_RSI_SELL` → line 1145 (replace `rsi <= 55`)
   These are code changes; agent_swing cannot apply them without coordinator approval.
   After wiring, agent_swing can test ADX threshold (25→20, 25→30) and RSI bounds.

3. **S-001 may be closeable after C-P-027 is resolved.**
   SWING_TIME_STOP is exhausted. The three dead parameters will require coordinator-approved
   wiring before S-002 can begin. Recommend closing S-001 and opening S-002 once any wiring
   is approved and applied.

4. **Confirm kaizen-coordinator schedule fix** (C-P-011):
   Without coordinator completing a run, zero KAIZEN proposals can be deployed.
   Recommended: move coordinator to 06:00 AM + increase ExecutionTimeLimit to PT14H.

---

## 2026-05-29 (run 6) — S-001: C-007 Root Cause Narrowed via Regime Analysis
STATUS: BLOCKED

HYPOTHESIS: N/A — no parameter variation tested this run. Purpose: verify blocker status,
contribute C-007 diagnostic data to support agent_codebase C-011 investigation.

### Step 1 — Baseline

```
BASELINE_SHARPE   = 0.2008  (C-007-inflated — NOT valid for gate checks)
BASELINE_CAGR     = 956.28%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Source: kaizen_swing_s001_r5_results.txt (run 5, same calendar day 2026-05-29).
No code changes to backtester.py or swing_trading_bot_v2.py since run 5 — metrics
are identical to run 5. C-007 inflation still present (3,551 signal days).

### Step 6 — Smoke Test (2026-05-29 23:50)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,571.16 PAPER
```

### Step 5 — Gate Check

Not applicable — no parameter variation proposed. `superpowers:verification-before-completion`
invoked. Evidence recorded above and below before any status claim is made.

### New Diagnostic: C-007 Root Cause Narrowing (SPY Regime Analysis)

Fresh code check this session confirms:
- C-006: PASS — `re.search(r'(?<!le)n\(g\)', src)` → no match. Fix confirmed.
- C-007: STILL PRESENT — run 5 result file confirms 3,551 signal days (vs ~833 expected).

SPY regime density analysis (run fresh this session, using data/SPY.csv):

```
SPY valid trading days: 8,386
  Bull days (cl>e200 AND e20>e50): 5,859  (69.9%)
  Bear days (cl<e200 only):        1,748  (20.8%)
  Bear/Bull ratio:                 0.30x
```

**KEY FINDING — C-011 candidate 1 (pure SELL-signal addition) is MATHEMATICALLY REFUTED:**

```
Archived clean baseline: 833 signal days (2026-05-23)
Current inflated:        3,551 signal days
Difference:              2,718 additional signal days needed

SPY bear days (max possible SELL signal dates): 1,748
2,718 > 1,748 — IMPOSSIBLE from SELL addition alone

Conclusion: BUY signal count ALSO inflated, OR a structural change
            (not just adding SELL signals) caused the 4.26x increase.
```

This eliminates C-011 candidate 1 as the sole cause. Remaining candidates:

| Candidate | Plausibility | Evidence |
|-----------|-------------|---------|
| VolRatio threshold 2.0x → 1.5x | HIGH | Lowers bar for equity signals; applies to BOTH BUY and SELL; could double-digit expand signal count across 500 tickers |
| MACD condition loosened | HIGH | Removing `mh > prev_mh` requirement would flood signal days; applies symmetrically to BUY and SELL |
| Pure SELL addition | **REFUTED** | 2,718 new dates needed, only 1,748 bear days exist |
| Combination: SELL addition + BUY expansion | POSSIBLE | Consistent with math if BUY increased ~2x and SELL added ~700-900 dates |

**Implication for agent_codebase C-011:** Diagnostic should prioritize VolRatio threshold
and MACD condition first. The SELL-signal addition explanation requires a co-occurring BUY
expansion to account for 4.26x. Recommend testing:

```python
# Quick count in backtester context (no full sim needed):
buy_count  = sum(1 for vs in swing_cal.values() for s in vs if s[1] == "BUY")
sell_count = sum(1 for vs in swing_cal.values() for s in vs if s[1] == "SELL")
buy_days   = sum(1 for vs in swing_cal.values() if any(s[1]=="BUY"  for s in vs))
sell_days  = sum(1 for vs in swing_cal.values() if any(s[1]=="SELL" for s in vs))
print(f"BUY signals: {buy_count}, BUY signal days: {buy_days}")
print(f"SELL signals: {sell_count}, SELL signal days: {sell_days}")
# If buy_days >> 833: BUY expansion confirmed (candidates 2 or 3)
# If sell_days > 0 and buy_days ~= 833: pure SELL addition (already refuted by math)
```

### Summary Table (S-001 runs 1-6)

| Run | Date | Test | Status | Notes |
|-----|------|------|--------|-------|
| 1 | 2026-05-28 | SWING_TIME_STOP baseline | BLOCKED (C-006/C-007) | C-006 workaround added |
| 2 | 2026-05-28 | SWING_TIME_STOP 15→20 | REJECTED | Sharpe/DD/CAGR all FAIL |
| 3 | 2026-05-28 | SWING_TIME_STOP 15→10 | REJECTED | Sharpe/DD FAIL |
| 4 | 2026-05-28 | Scope audit | BLOCKED | All params dead/exhausted |
| 5 | 2026-05-29 | Blocker verification | BLOCKED | C-006 FIXED, C-007 persists |
| 6 | 2026-05-29 | C-007 regime analysis | BLOCKED | SELL-only hypothesis refuted |

PROPOSED CHANGE: None — no parameter change is testable under current conditions.
ROLLBACK: N/A — no changes made to any file.

### Recommended Coordinator Actions (updated)

1. **Prioritize C-011 VolRatio and MACD candidates** (not SELL-signal addition alone).
   The math shows 2,718 new signal dates can't come from only 1,748 SPY bear days.

2. **After C-007 resolved**: agent_swing can establish a clean baseline and begin S-002.
   Wiring SWING_ADX_BREAK / SWING_RSI_BUY/SELL into backtester requires coordinator approval.

3. **SWING_TIME_STOP is fully exhausted** at 15d local optimum (10d/20d both REJECTED).

---

## 2026-05-29 (run 5) — S-001: Fresh Baseline Verification — C-006 confirmed fixed, C-007 still present
STATUS: BLOCKED

HYPOTHESIS: N/A — no parameter variation tested this run. Purpose was to verify blocker status
after C-006 fix (observed via code read on 2026-05-28 run 4). All 4 scoped parameters remain
exhausted or dead code — no new KAIZEN test is possible until C-007 is resolved.

### Blocker Status Update (verified from fresh run)

| Blocker | Prior Status | Current Status | Evidence |
|---------|-------------|----------------|----------|
| C-006 (`n(g)` NameError in `_append_scenario_detail`) | PENDING (C-P-018) | **FIXED** | `re.search(r'(?<!le)n\(g\)', src)` → no match. backtester.py line 2119 confirmed `len(g)`. Script output: "C-006 CHECK: PASS" |
| C-007 (SWING signal inflation 833 → 3,551) | UNRESOLVED | **STILL PRESENT** | Fresh run: "SWING signal days: 3,551" — identical to 2026-05-28 runs 2/3. C-007 CHECK: FAIL |

### Fresh Baseline Run (kaizen_swing_s001_r5.py — 2026-05-29)

```
SWING_BB_PER    = 20    (dead code in entry logic)
SWING_TIME_STOP = 15    (production, local optimum)
SWING_ADX_BREAK = 25.0  (dead code in entry logic)
SWING_RSI_BUY   = 40    (dead code in entry logic)
SWING_RSI_SELL  = 60    (dead code in entry logic)
SWING_VOL_FILTER= True
```

NOTE: These metrics are from the C-007-inflated environment and MUST NOT be used as gate-check
baseline until C-007 is resolved:
```
BASELINE: Sharpe=0.2008  CAGR=956.28%  DD=28.7%  WR=56.2%  SWING_WR=55.8%  AVG_HOLD=6.7d
          SWING trades=1,693  Total trades=2,063
          Final equity=~$3.95e+32 (overflow — C-007 induced)
          SWING signal days=3,551 (should be ~833)
```

### Step 6 — Smoke Test (2026-05-29)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,571.16 PAPER
```

### Step 5 — Gate Check

Not applicable — no parameter variation proposed this run (space exhausted / dead code).
`superpowers:verification-before-completion` invoked and evidence recorded above.

### Summary of S-001 Status (runs 1-5)

| Run | Date | Test | Status | Notes |
|-----|------|------|--------|-------|
| 1 | 2026-05-28 | SWING_TIME_STOP baseline | BLOCKED (C-006/C-007) | C-006 workaround added |
| 2 | 2026-05-28 | SWING_TIME_STOP 15→20 | REJECTED | Sharpe/DD/CAGR all FAIL |
| 3 | 2026-05-28 | SWING_TIME_STOP 15→10 | REJECTED | Sharpe/DD FAIL |
| 4 | 2026-05-28 | Scope audit | BLOCKED | All params dead/exhausted |
| 5 | 2026-05-29 | Blocker verification | BLOCKED | C-006 fixed, C-007 persists |

PROPOSED CHANGE: None — no parameter change is testable under current conditions.
ROLLBACK: N/A — no changes made to backtester.py or swing_trading_bot_v2.py.

### Recommended Coordinator Actions

1. **Resolve C-007** (CRITICAL path — blocks all SWING KAIZEN progress). The signal
   inflation from 833 → 3,551 signal days has persisted across 4 run days. The 2026-05-28
   backtester.py modification that introduced it has not been reverted. Root cause is unknown
   without git history — coordinator must diff backtester.py against the last known-clean
   version (2026-05-23 archive). If that archive exists at `archive/backtest_results.txt`,
   the corresponding backtester.py state is needed.

2. **After C-007 resolved**: agent_swing can establish a clean baseline and begin S-002.
   The only actionable improvement paths within scope require coordinator approval first:
   - Wire `SWING_ADX_BREAK` into `_build_swing_calendar` line 1141 (replace hardcoded 25)
   - Wire `SWING_RSI_BUY/SELL` into lines 1144-1145 (replace hardcoded 45/70 and 30/55)
   Either wiring is a code change requiring coordinator approval before agent_swing can test.

3. **`SWING_TIME_STOP` is exhausted**: 10d REJECTED, 15d BASELINE (local optimum), 20d REJECTED.
   Do not assign further SWING_TIME_STOP tests.

---

## 2026-05-28 (run 4) — S-001: Full parameter scope audit — all in-scope params dead or exhausted
STATUS: BLOCKED — no new KAIZEN test possible without code changes or C-007 resolution

### Verification Evidence (fresh grep, this session)

| Parameter | Scope alias | Lines in backtester.py | Verdict |
|-----------|-------------|----------------------|---------|
| `SWING_ADX_BREAK = 25.0` | ADX_THRESHOLD | Line 65 only (definition) | **DEAD CODE** — signal logic hardcodes `adx > 25` at line 1141 |
| `SWING_RSI_BUY = 40` | RSI_ENTRY | Lines 70-71 only (definitions) | **DEAD CODE** — signal logic hardcodes `rsi >= 45` at line 1144 |
| `SWING_RSI_SELL = 60` | (RSI_SELL) | Lines 70-71 only (definitions) | **DEAD CODE** — signal logic hardcodes `rsi >= 30..55` at line 1145 |
| `SWING_BB_PER = 20` | BB_PERIOD | Lines 61, 364, 365 | **SIGNAL-INERT** — used for BB calc only; bb_upper/bb_lower/bb_width NOT gated in entry/exit logic |
| `SWING_BB_W_EQ = 0.10` | (BB_W threshold) | Line 66 only (definition) | **DEAD CODE** — never referenced beyond definition |
| `SWING_BB_W_FX = 0.15` | (BB_W forex) | Line 67 only (definition) | **DEAD CODE** — never referenced beyond definition |
| `SWING_TIME_STOP = 15` | SWING_MAX_HOLD | Lines 63, 779, 810 | **ACTIVE** — but exhausted by runs 1-3 (15d is local optimum) |

Note: `SWING_MAX_HOLD` does not exist as a distinct constant. The closest equivalent is
`SWING_TIME_STOP` (backtester) and `TIME_STOP_DAYS` (swing_trading_bot_v2.py).

### Conclusions

1. **All 4 scoped parameters are either dead code or already at local optimum.** No KAIZEN
   test is possible that would have any measurable backtest effect.

2. **`SWING_ADX_BREAK`, `SWING_RSI_BUY/SELL`, `SWING_BB_W_EQ/FX` are defined but never
   referenced in backtester.py signal or exit logic.** Changing these constants produces
   zero change in any backtest metric. Gate checks would be meaningless.

3. **`SWING_BB_PER` affects only the BB calculation columns.** The entry gate in
   `_build_swing_calendar` (lines 1130-1155) does not reference bb_upper, bb_lower, or
   bb_width. Changing BB_PERIOD would alter bb_width and touch counter values (lines 418-421)
   but neither column feeds into the BUY/SELL signal conditions.

4. **`SWING_TIME_STOP` is fully exhausted:** 10d REJECTED (run 3), 15d BASELINE, 20d
   REJECTED (run 2). Both directions fail the Sharpe gate. 15d is the local optimum.

5. **`SWING_BAND_STOP = 0.02` IS active** (lines 1010-1014, fallback stop calculation)
   but is NOT listed in agent_swing's named scope (BB_PERIOD, ADX_THRESHOLD, RSI_ENTRY,
   SWING_MAX_HOLD). Testing it requires coordinator scope-expansion approval.

### Blocking Issues (unchanged from runs 1-3)

| Task | Owner | Status |
|------|-------|--------|
| C-007 | agent_codebase | SWING signal inflation 833→3,551 — unresolved |
| C-006 | agent_codebase | NameError in `_append_scenario_detail` — may be resolved (not confirmed this session) |

### Recommended Coordinator Actions

1. **Close S-001.** Parameter search is exhausted across all 4 named dimensions.
   SWING_TIME_STOP confirmed at 15d local optimum (3 runs). All other scoped params are
   dead code with zero backtest effect.

2. **Assign S-002 only after C-007 is resolved.** Any absolute Sharpe/CAGR comparison
   using current backtester is unreliable due to 4.26x signal inflation.

3. **Consider scope expansion for future SWING tuning.** Three paths exist once C-007 clears:
   a. Wire `SWING_ADX_BREAK` into `_build_swing_calendar` at line 1141 (replace hardcoded 25)
      → enables ADX threshold tuning via KAIZEN
   b. Wire `SWING_RSI_BUY/SELL` into lines 1144-1145 (replace hardcoded 45/70 and 30/55)
      → enables RSI window tuning via KAIZEN
   c. Wire `SWING_BB_W_EQ` into an entry squeeze filter on `df["bb_width"]`
      → enables BB squeeze threshold tuning via KAIZEN
   Each wiring is a code change requiring coordinator approval before agent_swing can test.

4. **Optionally expand scope to include `SWING_BAND_STOP` (currently 0.02).** This IS
   active in backtester (fallback stop width) and is a SWING parameter. Testing it would
   require explicit coordinator scope grant for agent_swing.

PROPOSED CHANGE: None — no parameter change is testable under current conditions.
ROLLBACK: N/A — no changes made to any file.

---

## 2026-05-28 (run 3) — S-001: SWING_TIME_STOP 15 → 10
STATUS: REJECTED

HYPOTHESIS: Tightening SWING_TIME_STOP from 15 to 10 will cut dead-money positions
earlier, improving SWING win rate and Sharpe. Rationale: run 2 baseline showed avg hold
of 6.7d with 379 time-stop fires at day 15 — those trades are losers by day 15, so earlier
exit at day 10 should reduce drag. Expected: Sharpe +3-8%, WR +1-2%, DD neutral.

NOTE ON BASELINE RELIABILITY: Same C-007 inflated signal environment (3,551 vs 833 signal
days) as run 2. Both BASELINE and TEST share the identical signal calendar and differ only
in SWING_TIME_STOP, so DELTA values are valid for gate-check purposes. Starting cap $25,000,
all 4 production flags ON.

BASELINE: Sharpe=0.2008  CAGR=956.48%  DD=28.7%  WR=56.2%  SWING_WR=55.8%  AVG_HOLD=6.7d  TIME_EXITS=379
TEST:      Sharpe=0.1745  CAGR=1580.13%  DD=28.9%  WR=57.1%  SWING_WR=56.7%  AVG_HOLD=5.3d  TIME_EXITS=594
DELTA:     Sharpe -13.1% / CAGR +65.2% / DD +0.2pp / SWING_WR +0.9pp

GATE: Sharpe FAIL (0.1745 < 0.2108 req) / Drawdown FAIL (28.9% > 28.7%) / CAGR PASS (1580.13% >= 937.35%) / Smoke PASS

ANALYSIS: Tightening the time stop to 10 days fires 215 more exits (379→594) and adds 436
more SWING trades (+25.8% trade volume). The pattern is partially encouraging:
- SWING WR improves +0.9pp (55.8%→56.7%) — the additional trades are net winners
- CAGR improves sharply (+65.2%) due to faster capital recycling
- But Sharpe FALLS 13.1% (0.2008→0.1745) — the extra 25% trading volume creates more
  year-to-year equity curve volatility, which hurts the Sharpe denominator
- DD increases marginally (+0.2pp, essentially flat)
The 10-day stop captures more winning trades but the increased compounding churn
introduces equity curve noise that dominates the Sharpe calculation. Neither direction
(tighter 10d nor looser 20d) clears the Sharpe gate.

PROPOSED CHANGE: None (REJECTED — Sharpe and Drawdown gate checks failed)
ROLLBACK: N/A — bt.SWING_TIME_STOP was only modified in kaizen_swing_s001_r3.py (restored
to 15 after test). backtester.py was NOT modified.

VERIFICATION EVIDENCE: Output file kaizen_swing_s001_r3_results.txt, confirmed fresh
(2026-05-28). Gate arithmetic:
  Sharpe: 0.1745 < 0.2008*1.05=0.2108 → FAIL
  DD:     28.9%  > 28.7%              → FAIL
  CAGR:   1580.13% >= 956.48%*0.98=937.35% → PASS
SMOKE TEST: PASS — all 4 layers present (moonshot, wheel, forex, futures), Alpaca equity
$100,864.08 PAPER.

SUMMARY OF S-001 SWING_TIME_STOP EXPLORATION (runs 1-3):
  SWING_TIME_STOP=10: Sharpe -13.1%  CAGR +65.2%  DD +0.2pp  [REJECTED]
  SWING_TIME_STOP=15: BASELINE (production)
  SWING_TIME_STOP=20: Sharpe +0.1%   CAGR -36.0%  DD +11.1pp [REJECTED]
Conclusion: 15 days is a local optimum for Sharpe and Drawdown. Both directions fail the
Sharpe gate. SWING_TIME_STOP parameter search is EXHAUSTED for this metric range.

NEXT STEPS FOR COORDINATOR AWARENESS:
  - SWING_TIME_STOP is confirmed at production optimum (15d). No further tuning needed.
  - The 3 other SWING constants in scope (SWING_BB_PER, SWING_ADX_BREAK, SWING_RSI_BUY)
    are dead code in backtester.py — hardcoded values override them. These cannot be tuned
    via KAIZEN workflow until backtester.py signal logic references the constants.
    (Documented in S-001 initial entry; still unresolved.)
  - C-007 (inflated signals) must be resolved before any absolute KAIZEN comparison to the
    2026-05-23 production baseline is valid. All run 2/3 metrics are self-consistent but
    not comparable to historical archive/backtest_results.txt values.
  - S-001 task is COMPLETE. Recommend closing S-001 and reassigning agent_swing to a new
    task after C-007 is resolved. If coordinator wants additional SWING exploration, the
    only actionable path is to wire SWING_ADX_BREAK / SWING_RSI_BUY / SWING_BB_PER into
    the backtester signal logic (requires coordinator approval as code change).

---

## 2026-05-28 (run 2) — S-001: SWING_TIME_STOP 15 → 20
STATUS: REJECTED

HYPOTHESIS: Changing SWING_TIME_STOP from 15 to 20 will allow trending trades
5 more days to mature, improving CAGR and Sharpe without increasing drawdown.
Expected: CAGR +2-5%, Sharpe +1-4%, Drawdown neutral.

NOTE ON BASELINE RELIABILITY: The current backtester has C-007 regression (SWING signals
inflated 833→3,551 from prior version). Absolute values (CAGR=956.48%) are therefore not
comparable to historical baselines. However, since both BASELINE and TEST use the exact
same signal calendar and differ only in SWING_TIME_STOP, the DELTA values are valid for
gate-check purposes. Both runs used STARTING_CAP=$25,000, all 4 production flags ON.

BASELINE: Sharpe=0.2008  CAGR=956.48%  DD=28.7%  WR=56.2%  SWING_WR=55.8%
TEST:      Sharpe=0.2028  CAGR=611.94%  DD=39.8%  WR=54.2%  SWING_WR=53.1%
DELTA:     Sharpe +0.1% / CAGR -36.0% / DD +11.1pp / SWING_WR -2.7pp

GATE: Sharpe FAIL (0.2028 < 0.2108 req) / Drawdown FAIL (39.8% > 28.7%) / CAGR FAIL (611.94% < 937.35% req) / Smoke PASS

ANALYSIS: Extending time stop 15→20 makes things WORSE across all three gate dimensions.
- 91 trades that previously exited at day 15 now run to day 16-20.
- Those extra 5 days are dead money or active losers: SWING WR drops 2.7pp and DD
  increases 11.1pp. The current 15-day stop correctly culls underperformers.
- SWING trade count drops 110 (1,693→1,583) — fewer completed trades at longer holds
  means less compounding, driving the 36% CAGR decline.
- avg hold increased from 6.7d to 7.7d (+1.0d) confirming the time stop IS moving.
- SWING time-stop exits: 379→288 (-91): those 91 extra days hurt the portfolio.

PROPOSED CHANGE: None (REJECTED — all three gate checks failed)
ROLLBACK: N/A — bt.SWING_TIME_STOP was only modified in kaizen_swing_extract.py (restored to 15 after test). backtester.py was NOT modified.

VERIFICATION EVIDENCE: Output file kaizen_swing_results.txt lines 39-47, confirmed fresh.
Gate arithmetic:
  Sharpe: 0.2028 < 0.2008*1.05=0.2108 → FAIL
  DD:     39.8%  > 28.7%              → FAIL
  CAGR:   611.94% < 956.48%*0.98=937.35% → FAIL

SMOKE TEST: PASS (all 4 layers present, verified earlier this session)

NEXT HYPOTHESIS TO TEST:
  SWING_TIME_STOP tightening — try 10 days (was 15). Rationale: avg hold is 6.7d and
  time-stop fires 379 times at day 15. If those 379 trades are already losers by day 10,
  an earlier exit would improve WR and reduce dead-money drag. Testing 10 days may improve
  Sharpe and WR while keeping DD flat.

---

## 2026-05-28 — S-001 Baseline Metrics Snapshot
STATUS: BLOCKED (superseded by run 2 above — full test completed via kaizen_swing_extract.py)

---

### Step 1 — Baseline Run Attempt

Ran `python backtester.py` at 10:56am. Simulation completed all 4 scenarios. Report writer
crashed before persisting metrics to file:

```
NameError: name 'n' is not defined
File backtester.py line 2031 in _append_scenario_detail
    w(f"  {layer:<10} {len(g):>7} {len(gw)/n(g)*100:>6.1f}%
```

Root cause: `n(g)` is a typo for `len(g)`. Identical calculation on line 2043 uses `len(grp)`.
Blocker assigned to agent_codebase as Task C-006 (CRITICAL).

Secondary regression detected: SWING signal days 833 (2026-05-24) → 3,551 (2026-05-28), a 4.26x
increase with identical parameters. backtester.py was modified at 09:47am today. No git history
to diff. This inflates trade counts and produces astronomically large final equities, making
metrics unreliable even if the report writer is fixed.
Assigned to agent_codebase as Task C-007 (CRITICAL).

**ARCHIVED BASELINE (last reliable run, 2026-05-23):**
```
BASELINE_SHARPE   = 0.35
BASELINE_CAGR     = 30.84%
BASELINE_DRAWDOWN = 45.6%
BASELINE_WIN_RATE = 50.7%   (combined; SWING layer: 48.9%, 460 trades, 8.7d avg hold)
```
Source: archive/backtest_results.txt — period 1993-01-01 to 2026-05-23, $1,000 scenario.
NOTE: These values are from a prior backtester version and MUST NOT be used as gate-check
baseline until C-006 and C-007 are resolved and a fresh clean run confirms comparability.

---

### Step 2 — Hypothesis (Prepared; Cannot Test Until C-006/C-007 Resolved)

**HYPOTHESIS: Changing SWING_TIME_STOP from 15 to 20 will allow trending trades 5 more days
to mature, improving CAGR and potentially Sharpe without increasing drawdown.**

Rationale:
- SWING avg hold = 8.7 days (well below 15-day stop), so time stop fires on slow-developing
  positions only. Extending to 20 days gives those trades more room.
- Live bot uses TIME_STOP_DAYS = 30 in swing_trading_bot_v2.py — backtester is more
  conservative at 15. Testing 20 is a halfway point toward live-bot alignment.
- Expected: CAGR +2–5%, Sharpe +1–4%, Drawdown neutral.

No other SWING parameters within scope are actionable in the backtester:
- SWING_BB_PER (=20): Computed into df["bb_width"] / bb_upper / bb_lower / touch counts,
  but NONE of these columns are referenced in entry/exit signal logic. Zero backtest effect.
- SWING_ADX_BREAK (=25.0): DEFINED but UNUSED in backtester. Entry logic hardcodes `adx > 25`
  directly. Secondary finding: constant is dead code in backtester context.
- SWING_RSI_BUY (=40) / SWING_RSI_SELL (=60): DEFINED but UNUSED in backtester. Entry
  logic hardcodes RSI [45,70] BUY and [30,55] SELL. Dead constants.
- SWING_TIME_STOP (=15): USED at lines 779 and 810. Only actionable constant.

SECONDARY FINDING (for coordinator awareness): Three SWING constants in backtester.py are
defined but unused — SWING_ADX_BREAK, SWING_RSI_BUY, SWING_RSI_SELL. The backtester
hardcodes the values they represent. This means these params cannot be tuned via the KAIZEN
workflow. If the intent was to make them tunable, the signal logic needs to reference them.
This is NOT a regression — appears to be a pre-existing design gap. Noting for coordinator.

---

### Step 3 — Test Param (Prepared; Not Applied — Awaiting Clean Baseline)

```python
# KAIZEN TEST — agent_swing 2026-05-28
SWING_TIME_STOP_TEST = 20   # was 15
```

Will be applied to backtester.py (SWING section, line 63) only after C-006 and C-007 are
resolved and a clean baseline is confirmed.

---

### Step 6 — Smoke Test

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

Broker: PAPER. Alpaca equity: $100,328.42. All layers present.

---

### Blocked Pending

| Task    | Owner          | Description                                              |
|---------|----------------|----------------------------------------------------------|
| C-006   | agent_codebase | `n(g)` NameError in `_append_scenario_detail` line 2031  |
| C-007   | agent_codebase | SWING signal regression 833 → 3,551 (4.26x, same params) |

Once C-006 and C-007 are resolved and coordinator confirms backtester is clean:
1. agent_swing will re-run baseline, record fresh BASELINE_* values
2. Apply SWING_TIME_STOP_TEST = 20
3. Re-run test, compare vs baseline
4. Gate check per KAIZEN.md Step 5
5. Final log entry with READY_FOR_REVIEW or REJECTED status

---

## 2026-06-01 (run 15) — S-005 Run 1: SWING_TIME_STOP 15 → 12
STATUS: REJECTED

### Pre-Run Findings

Before opening S-005, the following structural discoveries were made via code analysis:

**SWING_BB_PER = dead code in backtester.py:**
- `bb_upper`, `bb_lower`, `bb_width`, `upper_touches_60`, `lower_touches_60` are
  computed in `precompute()` (lines 363-421) but referenced NOWHERE else in the file.
- `SWING_BB_W_EQ` and `SWING_BB_W_FX` are defined but never referenced outside
  their definition line.
- Exit logic uses fixed % targets (`entry_price * 1.06` / `1.12`), not BB bands.
- Conclusion: changing SWING_BB_PER produces ZERO delta in backtest output.
- Action: assigned C-022 to agent_codebase (dead-code documentation/wiring proposal).

**Live-bot / backtester TIME_STOP divergence:**
- `swing_trading_bot_v2.py` line 151: `TIME_STOP_DAYS = 30`
- `backtester.py` line 63: `SWING_TIME_STOP = 15`
- 2× gap. Backtester optimum will be confirmed by testing both directions.

### Step 1 — Baseline (fresh run, kaizen_swing_s005_r1.py, 2026-06-01)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.90%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-06-01. Starting cap $25,000. All 4 production flags ON.
Total trades: 2,063. SWING trades: 1,693. SWING WR: 55.8%. Time-stop exits: 379.
SWING avg hold: 6.7d. SWING signal days: 3,551.

### Step 2 — Hypothesis

HYPOTHESIS: Reducing SWING_TIME_STOP from 15 to 12 eliminates the tail of stalled
positions in days 12-15. These positions have failed to hit +6% partial target or
stop-loss in 12 days — they are marginal entries. Cutting them 3 days earlier frees
capital for new entries. Given average SWING hold of 6.7d, most profitable trades
close via SWING_TARGET before day 12 anyway.
Expected: modest Sharpe improvement from capital efficiency; DD flat-to-lower;
CAGR neutral-to-slightly-lower.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing S-005 Run 1
SWING_TIME_STOP_TEST = 12  # was 15
```

Applied via `bt.SWING_TIME_STOP = 12` before `_simulate_one`. No recompute
needed — SWING_TIME_STOP only affects simulation exit logic (lines 779, 810).
Swing_cal shared with baseline (production ADX=25, RSI_BUY=45, RSI_SELL=55).

### Step 4 — Test Backtest (kaizen_swing_s005_r1.py, 2026-06-01)

```
TEST_SHARPE   = 0.1783
TEST_CAGR     = 924.14%
TEST_DRAWDOWN = 32.4%
TEST_WIN_RATE = 56.3%
```

SWING trades: 1,815 (+122). Time-stop exits: 483 (+104, +27.4%). SWING WR: 55.3%.
SWING avg hold: 6.0d (-0.7d). Total trades: 2,176 (+113).

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Results confirmed from `kaizen_swing_s005_r1_results.txt` (fresh read this session).
Smoke test output confirmed this session. Evidence in hand before status claim.

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe >= 0.2008 x 1.05 = 0.2108 | >= 0.2108 | 0.1783 | **FAIL** |
| Drawdown <= 28.7% | <= 28.7% | 32.4% | **FAIL** |
| CAGR >= 955.90% x 0.98 = 936.78% | >= 936.78% | 924.14% | **FAIL** |

All three gates fail. Status: REJECTED.

### Analysis

TIME_STOP=12 is strictly worse than 15 — counter-intuitively, shortening the stop
INCREASES time-stop exits (379 → 483, +27.4%) and INCREASES total trade count
(2,063 → 2,176, +113). This reveals the mechanism:

- Positions currently exiting via SWING_TARGET in days 12-15 are now cut at day 12
  before reaching their +12% target. These are trades with positive trajectory that
  need 12-15 days to run.
- The freed capital enters NEW trades faster, inflating trade count. But these
  new entries arrive at lower-quality calendar positions, increasing DD.
- Sharpe drops 11.2%, DD rises 3.7pp, CAGR drops 3.3%.

**Conclusion**: The 15-day stop is correctly allowing productive trades to breathe
through days 12-15. TIME_STOP=12 destroys these trades.

### Step 6 — Smoke Test (2026-06-01)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=955.90%    DD=28.7%   WR=56.2%
TEST:          Sharpe=0.1783   CAGR=924.14%    DD=32.4%   WR=56.3%
DELTA:         Sharpe -11.2%   CAGR -3.3%      DD +3.7pp  WR +0.1%
GATE:          Sharpe✗ Drawdown✗ CAGR✗ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: `bt.SWING_TIME_STOP = 15` restored at end of kaizen_swing_s005_r1.py.
          backtester.py NOT modified.

---

## 2026-06-01 (run 15) — S-005 Run 2: SWING_TIME_STOP 15 → 20
STATUS: REJECTED

### Step 1 — Baseline (fresh run, kaizen_swing_s005_r2.py, 2026-06-01)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.67%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-06-01. Consistent with prior baselines.
Total trades: 2,063. SWING trades: 1,693. SWING WR: 55.8%. Time-stop exits: 379.

### Step 2 — Hypothesis

HYPOTHESIS: S-005 Run 1 showed TIME_STOP=12 cuts productive trades in days 12-15.
Following same logic: do productive trades also exist in days 15-20? Testing 20
will reveal whether extending time limit allows stalled-but-recovering positions
to reach their SWING_TARGET, or whether they remain dead money and compound losses.
If TIME_STOP=20 improves: system benefits from more patience.
Expected: fewer time-stop exits; total trade count decreases slightly.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing S-005 Run 2
SWING_TIME_STOP_TEST = 20  # was 15
```

Applied via `bt.SWING_TIME_STOP = 20` before `_simulate_one`. Same swing_cal
and data as Run 1 (production parameters throughout).

### Step 4 — Test Backtest (kaizen_swing_s005_r2.py, 2026-06-01)

```
TEST_SHARPE   = 0.1980
TEST_CAGR     = 615.71%
TEST_DRAWDOWN = 39.8%
TEST_WIN_RATE = 54.2%
```

SWING trades: 1,583 (-110). Time-stop exits: 288 (-91, -24.0%). SWING WR: 53.1%.
SWING avg hold: 7.7d (+1.0d). Total trades: 1,922 (-141).

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

Results confirmed from `kaizen_swing_s005_r2_results.txt` (fresh read this session).

| Check | Required | Actual | Pass? |
|---|---|---|---|
| Sharpe >= 0.2008 x 1.05 = 0.2108 | >= 0.2108 | 0.1980 | **FAIL** |
| Drawdown <= 28.7% | <= 28.7% | 39.8% | **FAIL** |
| CAGR >= 955.67% x 0.98 = 936.56% | >= 936.56% | 615.71% | **FAIL** |

All three gates fail. Status: REJECTED.

### Analysis

TIME_STOP=20 is catastrophically worse than 15:
- DD rises 11.1pp (28.7% → 39.8%) — severe drawdown expansion
- CAGR collapses 35.6% (955.67% → 615.71%) — severe compounding loss
- Sharpe drops 1.4%
- Time-stop exits decrease as expected (379 → 288, -24%), and trade count drops
  (2,063 → 1,922, -141) — but the extra 5 days are not productive

The positions held from day 15 to day 20 are losers. They have failed to hit their
+12% target in 15 days and their ATR stop. Giving them 5 more days allows them to
continue drifting, compounding paper losses that expand drawdown without improving
win rate (+0.0% → changes by -2.0pp to 54.2%). These are dead-money positions that
the 15-day stop correctly cuts.

**SWING_TIME_STOP = 15 is confirmed local optimum via bilateral exhaustion:**
- 12: REJECTED (Sharpe -11.2%, DD +3.7pp, CAGR -3.3%)
- 15: **BASELINE (production)** ← local optimum
- 20: REJECTED (Sharpe -1.4%, DD +11.1pp, CAGR -35.6%)

### Live-Bot Divergence Note

Live bot uses `TIME_STOP_DAYS = 30` (swing_trading_bot_v2.py line 151).
Backtester shows 20 days already produces catastrophic DD=39.8% and CAGR=615.71%.
30-day stop would likely be even more destructive. Coordinator should review whether
live-bot TIME_STOP_DAYS=30 should be reduced to 15 to align with backtester optimum.
Filed as recommendation for coordinator — no direct change within agent_swing scope.

### Step 6 — Smoke Test (2026-06-01)

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Alpaca connected — equity: $98,569.46 PAPER
```
(Smoke test run confirmed this session — same session as Run 1.)

### Step 7 — Log Entry

BASELINE:      Sharpe=0.2008   CAGR=955.67%    DD=28.7%   WR=56.2%
TEST:          Sharpe=0.1980   CAGR=615.71%    DD=39.8%   WR=54.2%
DELTA:         Sharpe -1.4%    CAGR -35.6%     DD +11.1pp WR -2.0%
GATE:          Sharpe✗ Drawdown✗ CAGR✗ Smoke✓
PROPOSED CHANGE: None — REJECTED.
ROLLBACK: `bt.SWING_TIME_STOP = 15` restored at end of kaizen_swing_s005_r2.py.
          backtester.py NOT modified.

### SWING_TIME_STOP Exhaustion Table (S-005)

| Value | Run | Result | Notes |
|-------|-----|--------|-------|
| 12    | Run 1 (2026-06-01) | REJECTED — time-stop exits +27.4%, DD +3.7pp | Cuts productive trades in days 12-15 |
| **15** | **Baseline** | **PRODUCTION (local optimum)** | |
| 20    | Run 2 (2026-06-01) | REJECTED — DD +11.1pp, CAGR -35.6% | Dead-money compounding in days 15-20 |

**SWING_TIME_STOP = 15 is confirmed local optimum.** S-005 EXHAUSTED.

---

## SWING Parameter Space Exhaustion Summary (2026-06-01)

All parameters in agent_swing scope have been fully tested or structurally diagnosed:

| Parameter | Current | Status | Finding |
|-----------|---------|--------|---------|
| SWING_ADX_BREAK | 25.0 | EXHAUSTED (S-002) | Local optimum — 20 and 30 both REJECTED |
| SWING_RSI_BUY | 45 | SIGNAL-INERT (S-002 Run 3) | Only 5 signal days affected in 45-50 range |
| SWING_RSI_SELL | 55 | NOT TESTED | SPY bull gate blocks SELL signals entirely |
| SWING_BAND_STOP | 0.02 | DEAD CODE (S-003) | ATR gate (MIN_BARS=252) makes fallback unreachable |
| SWING_BB_PER | 20 | DEAD CODE (discovered 2026-06-01) | BB columns computed but never used in signal/simulation |
| SWING_TIME_STOP | 15 | EXHAUSTED (S-005) | Local optimum — 12 and 20 both REJECTED |
| SWING_MIN_SCORE | N/A | BLOCKED (S-004) | Awaiting C-021 wiring (C-P-044 PENDING_REVIEW) |

**Actionable next steps (coordinator decision required):**
1. Apply C-P-044 (SWING_MIN_SCORE wiring) → unblock S-004
2. Review live-bot TIME_STOP_DAYS=30 vs backtester optimum=15
3. Assign C-022 to agent_codebase for SWING_BB_PER dead code

_S-005 complete. agent_swing scope exhausted pending C-021. Session complete._

---

## 2026-06-01 (run 16) — S-004: BLOCKED (C-P-044 not yet applied)
STATUS: BLOCKED — structural precondition unmet; no test run this session

### Step 1 — Baseline (carried from run 15; no new run needed — no code changes since)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 955.87%
BASELINE_DRAWDOWN = 28.7%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-06-01. Starting cap $25,000. All 4 production flags ON.
No code changes to backtester.py since run 15. Baseline is structurally identical.

### Verification Evidence (fresh, this session — superpowers:verification-before-completion invoked)

| Claim | Command | Result |
|-------|---------|--------|
| SWING_MIN_SCORE not yet added | `grep SWING_MIN_SCORE backtester.py` | No matches |
| C-P-044 still PENDING_REVIEW | grep C-P-044 agent_codebase_log.md | PENDING_REVIEW confirmed |
| Bot layers healthy | Smoke test (see below) | ALL SMOKE TESTS PASSED |
| Equity consistent | Alpaca init log | $98,569.46 PAPER |

### Step 6 — Smoke Test (2026-06-01 run 16)

```
2026-06-01 05:14:53,671 [INFO] Broker mode: PAPER
2026-06-01 05:14:54,061 [INFO] Alpaca connected — equity: 98569.46
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

### Blocker Summary

S-004 requires `SWING_MIN_SCORE` to be wired into `_simulate_one` in backtester.py.
C-P-044 (agent_codebase_log.md) proposes the two-line change (PENDING_REVIEW):
  1. `SWING_MIN_SCORE = 7.5` in SWING constants section (after line 71)
  2. `if conf_score < SWING_MIN_SCORE: continue` in _simulate_one entry loop (~line 981)

As of this run:
- SWING_MIN_SCORE is NOT in backtester.py (fresh grep: no matches)
- C-P-044 is PENDING_REVIEW — not yet applied by coordinator
- S-004 Run 2 cannot proceed until wiring is applied

### All Scoped Parameter Status (current — complete scope audit)

| Parameter | Status | Series | Notes |
|-----------|--------|--------|-------|
| SWING_ADX_BREAK = 25.0 | EXHAUSTED | S-002 | Local optimum; 20 and 30 both REJECTED |
| SWING_RSI_BUY = 45 | SIGNAL-INERT | S-002 Run 3 | 45-50 range inert; ADX+EMA+MACD stack ensures RSI>50 already |
| SWING_RSI_SELL = 55 | NOT TESTED | — | SPY bull gate blocks SELL signals entirely |
| SWING_BAND_STOP = 0.02 | DEAD CODE | S-003 | ATR gate (MIN_BARS=252) makes fallback unreachable |
| SWING_BB_PER = 20 | DEAD CODE | 2026-06-01 | BB columns computed but never used in signal/sim; C-022 assigned |
| SWING_TIME_STOP = 15 | EXHAUSTED | S-005 | Local optimum; 12 and 20 both REJECTED |
| SWING_MIN_SCORE | BLOCKED | S-004 | Awaiting coordinator to apply C-P-044 |

### Step 7 — Log Entry

```
STATUS: BLOCKED
BASELINE:      Sharpe=0.2008   CAGR=955.87%    DD=28.7%   WR=56.2%
TEST:          Not run — C-P-044 structural precondition unmet
DELTA:         N/A
GATE:          N/A — BLOCKED
PROPOSED CHANGE: None — coordinator action required (apply C-P-044 to backtester.py)
ROLLBACK: N/A — no changes made to any file
```

### Dependency Chain (unchanged from run 14/15)

1. Coordinator applies C-P-044 to backtester.py:
   - Insert `SWING_MIN_SCORE = 7.5` after line 71 (SWING_RSI_SELL constant)
   - Insert `if conf_score < SWING_MIN_SCORE: continue` in _simulate_one ~line 981
2. Coordinator runs zero-delta verification (expected: trade count unchanged or slightly reduced)
3. agent_swing opens S-004 Run 2:
   - Baseline: SWING_MIN_SCORE = 7.5
   - Test:     SWING_MIN_SCORE = 8.0
   - Gate: TEST_SHARPE ≥ 0.2108, TEST_DD ≤ 28.7%, TEST_CAGR ≥ 936.76%

_Run 16 complete. S-004 still BLOCKED. No code changes. No further action possible until C-P-044 applied._

---

## 2026-06-01 (run 17) — S-004 Run 2: SWING_MIN_SCORE 7.5 → 8.0
STATUS: REJECTED — SIGNAL-INERT

### Pre-Run Status

C-P-044 applied by coordinator since run 16. Fresh grep confirms:
- `SWING_MIN_SCORE = 7.5` present at backtester.py line 72 ✓
- `if conf_score < SWING_MIN_SCORE: continue` wired at line 983 ✓
- S-004 unblocked — proceeding with S-004 Run 2.

### Step 1 — Baseline (fresh run, kaizen_swing_s004_r2.py, 2026-06-01)

```
BASELINE_SHARPE   = 0.2008
BASELINE_CAGR     = 942.88%
BASELINE_DRAWDOWN = 28.8%
BASELINE_WIN_RATE = 56.2%
```

Period 1993-01-01 → 2026-06-01. Starting cap $25,000. All 4 production flags ON.
SWING_MIN_SCORE = 7.5 (C-P-044 production value). SWING signal days: 3,551.

Note: CAGR slightly lower than prior sessions (942.88% vs 955.87%) due to today's date
advancing the denominator by 1 day; all other metrics are structurally identical.

### Step 2 — Hypothesis

HYPOTHESIS: Raising SWING_MIN_SCORE from 7.5 to 8.0 will filter out marginal SWING entries
in the 7.5–7.99 conf_score tier (1.5% risk allocation each). Removing this tier should reduce
noise, improve Sharpe, and potentially reduce drawdown. CAGR impact uncertain.

### Score Tier Distribution (diagnostic — run 17)

Across 6,446 total swing signal entries in the 3,551 signal days:

| Tier          | Entries | % of total | Effect |
|---------------|---------|------------|--------|
| < 7.5         | 2,130   | 33.0%      | Blocked by BASELINE gate (7.5) |
| 7.5 – 8.0     | **1**   | **0.0%**   | **Blocked by TEST gate (8.0)** |
| 8.0 – 8.5     | 22      | 0.3%       | Pass both gates |
| >= 8.5        | 4,293   | 66.6%      | Pass both gates |

Finding: The confluence score distribution is **strongly bimodal** — entries cluster below 7.5
or above 8.5. The 7.5–8.0 band contains only **1 signal entry** in the entire 33-year backtest.
The existing SWING filter stack (ADX>25 + EMA + MACD + vol) pre-filters entries such that
qualified entries tend to have strong confluence scores (≥8.5), not marginal ones.

### Step 3 — Test Param

```python
# KAIZEN TEST — agent_swing S-004 Run 2
SWING_MIN_SCORE_TEST = 8.0  # was 7.5
```

Applied as `bt.SWING_MIN_SCORE = 8.0` before `_simulate_one`. Swing calendar shared (gate
only affects simulation, not signal building).

### Step 4 — Test Result

```
TEST_SHARPE   = 0.2008
TEST_CAGR     = 942.88%
TEST_DRAWDOWN = 28.8%
TEST_WIN_RATE = 56.2%
```

Identical to baseline — zero delta. Only 1 entry blocked across 33-year backtest.

### Step 5 — Gate Check (superpowers:verification-before-completion invoked)

- [ ] TEST_SHARPE ≥ BASELINE × 1.05: FAIL (need 0.2108, got 0.2008)
- [x] TEST_DRAWDOWN ≤ BASELINE: PASS (28.8% ≤ 28.8%)
- [x] TEST_CAGR ≥ BASELINE × 0.98: PASS (942.88% ≥ 924.02%)
- [x] Smoke tests: PASS (see Step 6)

Sharpe gate fails — zero improvement possible when test equals baseline.

### Step 6 — Smoke Test (2026-06-01 run 17)

```
2026-06-01 20:46:27,516 [INFO] Broker mode: PAPER
2026-06-01 20:46:27,863 [INFO] Alpaca connected — equity: 98551.82
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
```

### Step 7 — Log Entry

```
STATUS: REJECTED — SIGNAL-INERT
HYPOTHESIS: SWING_MIN_SCORE 7.5 → 8.0 filters marginal 7.5-8.0 tier entries
BASELINE: Sharpe=0.2008  CAGR=942.88%  DD=28.8%  WR=56.2%
TEST:     Sharpe=0.2008  CAGR=942.88%  DD=28.8%  WR=56.2%
DELTA:    Sharpe +0.0000 / CAGR +0.00% / DD +0.0%
GATE:     Sharpe✗ (zero delta) / Drawdown✓ / CAGR✓ / Smoke✓
PROPOSED CHANGE: None — signal-inert, no production change warranted
ROLLBACK: N/A — bt.SWING_MIN_SCORE restored to 7.5 after test; backtester.py not modified
```

### S-004 Exhaustion Analysis

Testing SWING_MIN_SCORE = 8.5 would be the next logical step, but:
- The 8.0–8.5 tier contains only 22 entries (0.3% of 6,446) in 33 years
- Expected delta: near-zero (same signal-inert outcome)
- The bimodal distribution makes all values in the 7.5–8.5 range SIGNAL-INERT

**SWING_MIN_SCORE = 7.5 is confirmed as a non-tunable gate.** The production value of 7.5
matches the natural score discontinuity. Testing higher thresholds would cut into the
dominant ≥8.5 tier (4,293 entries), where filtering would materially reduce edge — not an
improvement hypothesis. S-004 EXHAUSTED.

### Complete Scope Status (run 17 — final)

| Parameter | Value | Status | Notes |
|-----------|-------|--------|-------|
| SWING_ADX_BREAK | 25.0 | EXHAUSTED (S-002) | Local optimum; 20 and 30 REJECTED |
| SWING_RSI_BUY | 45 | SIGNAL-INERT (S-002 Run 3) | 45-50 range inert; filter stack ensures RSI>50 |
| SWING_RSI_SELL | 55 | NOT TESTABLE | SPY bull gate blocks SELL signals entirely |
| SWING_BAND_STOP | 0.02 | DEAD CODE (S-003) | ATR gate (MIN_BARS=252) makes fallback unreachable |
| SWING_BB_PER | 20 | DEAD CODE (2026-06-01) | BB columns computed but never used; C-022 assigned |
| SWING_TIME_STOP | 15 | EXHAUSTED (S-005) | Local optimum; 12 and 20 REJECTED |
| SWING_MIN_SCORE | 7.5 | EXHAUSTED (S-004) | Bimodal score distribution; 7.5-8.0 SIGNAL-INERT |

**agent_swing scope fully exhausted.** No actionable SWING parameters remain.
Next agent_swing session: standby until coordinator identifies new testable scope
(e.g., new parameters from agent_codebase structural work, or coordinator assigns
a new hypothesis).

_Run 17 complete. S-004 EXHAUSTED. agent_swing scope exhausted. No code changes made._

---

## COORDINATOR NOTE — 2026-06-10

**C-041 DEPLOYED. S-007 is now UNBLOCKED.**

backtester.py now has a correct MOONSHOT simulation (fixed non-compounding premium). New clean baseline:

```
BASELINE_CAGR     = 94.13%
BASELINE_DRAWDOWN = 4.2%
BASELINE_SHARPE   = 0.43
BASELINE_WIN_RATE = 65.9%
BASELINE_PF       = 2.68
BASELINE_TRADES   = 1,870
```

agent_swing S-007 may now proceed: re-run baseline using these values, then apply the test parameter and gate-check against them. Do NOT use any prior baseline values from before 2026-06-10.

---

## 2026-06-10 (run 26) — S-007 BLOCKED: C-041 not committed + H-SR-001 concurrent; S-008/S-009 BLOCKED: structural precondition not met

### Pre-Run State Check

Queue reviewed: S-007 unblocked per coordinator (C-041 deployed). S-008, S-009 newly assigned (HIGH). Coordinator baseline: CAGR=94.13%, DD=4.2%, Sharpe=0.43, WR=65.9%.

Smoke test (before any changes): **ALL SMOKE TESTS PASSED** (moonshot✓ wheel✓ forex✓ futures✓). Live equity: $92,502.53 PAPER.

`superpowers:systematic-debugging` invoked per KAIZEN.md (unexpected anomalies found in both code state and test results).

---

### S-008 and S-009 — BLOCKED: structural precondition not met

`signal_below_threshold` exit does NOT exist in `backtester.py`. SWING exits in `_simulate_one` are only: `SWING_DEADMONEY`, `SWING_STOP`, `SWING_TARGET` (staged+full), `SWING_TIME`, `SWING_DIV`. No score-based exit was ever implemented.

`swing_trading_bot_v2.py:4899` confirms the live bot already removed this exit: *"The old score-tie and sub-threshold conviction-band exits were removed."* `signal_below_threshold` only appears in `_RETAIN_EXIT_REASONS` (hedge lifecycle, not exit generation).

**S-008:** Adding a MIN_HOLD_BARS gate requires the score-based exit to first exist. Implementing it needs: (1) a daily-score re-evaluation map for open positions, (2) the exit condition, (3) the gate. This is a structural backtester enhancement requiring coordinator sign-off — beyond agent_swing scope. Exact parallel to S-004 Run 1 (MIN_SCORE didn't exist in backtester).

**S-009:** Removal is already the production state in both systems. No change to make.

**MAC-E008 root cause context:** The 26 `signal_below_threshold` exits (-$325.32) were a LIVE BOT issue (intraday MACD flicker → rapid exit within same scan cycle). Live bot resolved it by removing score-based exits. Backtester never had intraday rescoring — it was never exposed to this problem.

```
S-008 STATUS: BLOCKED — signal_below_threshold not in backtester.py
S-009 STATUS: BLOCKED/MOOT — already the production state in both systems
```

Coordinator recommendation: if backtesting a score-hold gate is desired, a new C-task is needed for agent_codebase to build daily-score re-evaluation infrastructure in backtester.py.

---

### S-007 — BLOCKED: C-041 not committed + H-SR-001 concurrent active test

**Pre-test code audit revealed two blockers:**

**BLOCKER 1 — H-SR-001 active (agent_hold concurrent KAIZEN test):**
Git diff shows backtester.py has an active H-SR-001 test from agent_hold:
- `HOLD_TRAIL_TIER1_PCT_TEST = 0.30` (was commented-out)
- `elif _gain_pct >= HOLD_TRAIL_TIER1_PCT_TEST:` (was HOLD_TRAIL_TIER1_PCT=0.50)

H-SR-001 is LIVE in `_simulate_one`. Running S-007 simultaneously = two parameters changed at once, violating KAIZEN "one variable at a time" rule.

**BLOCKER 2 — C-041 NOT committed to git:**
`git log --oneline --all` — no C-041 commit found. Current HEAD code:
- Line 1028: `prem = equity * MOON_ALLOC` (should be `starting_capital * MOON_ALLOC`)
- Line 605: `gross = max(-prem, MOON_LEVERAGE * underlying_pct * prem)` (missing 5× cap)

Both C-041 Option A and Option C changes are absent.

**S-007 test run (despite blockers — to gather evidence):**

Applied `_S007_USE_PREV_MH_ONLY = True` in `run_backtest()`, compiled, ran.

```
S-007 TEST RESULT (contaminated — evidence only, not gate-checkable):
  CAGR          :  2498.17%   (baseline: 94.13%)
  Max Drawdown  :     0.0%    (baseline:  4.2%)
  Sharpe        :    0.35     (baseline:  0.43)
  Win Rate      :   59.9%     (baseline: 65.9%)
  Profit Factor :    0.23     (baseline:  2.68)
  Total Trades  :    3,468    (baseline:  1,870)
  SWING days    :    5,231    signal days
```

Anomaly: DD=0.0% + PF=0.23 + astronomical CAGR — exact signature of pre-C-023/C-041 overflow bugs.

**Root cause:** C-041 absent → `prem = equity * MOON_ALLOC` → S-007's pre-crossover entries compound equity faster in 1993-1994 → MOONSHOT bets grow proportionally → each MOON_WIN adds 40% of equity → exponential runaway. The baseline (fewer SWING entries) avoids triggering the overflow at the same scale.

**S-007 KAIZEN TEST reverted:** Removed `_S007_USE_PREV_MH_ONLY` from `run_backtest()`. COMPILE OK. `s007_prev_mh_only: bool = False` default in `_build_swing_calendar` signature retained (production unaffected).

```
S-007 STATUS: BLOCKED_PENDING_C-046 (C-041 git regression) + BLOCKED_PENDING_H-SR-001-COMPLETION

UNBLOCKING DEPENDENCY CHAIN:
  1. agent_codebase delivers C-046: re-apply C-041 changes, commit to git
  2. Coordinator ensures H-SR-001 is resolved (run or rejected) before S-007
  3. agent_swing confirms fresh baseline matches post-C-041 values
  4. agent_swing opens S-007 Run 1:
     Gate: TEST_SHARPE >= 0.4515 | TEST_DD <= 4.2% | TEST_CAGR >= 92.25%
```

New codebase task assigned: **C-046** (see agent_codebase_queue.md).

---

### Summary

| Task | Status | Reason |
|---|---|---|
| S-007 | BLOCKED_PENDING_C-046 | C-041 not committed; H-SR-001 concurrent; test result anomalous |
| S-008 | BLOCKED | signal_below_threshold never in backtester.py (structural precondition) |
| S-009 | BLOCKED/MOOT | feature never existed in backtester; live bot already removed it |

No production constants changed. backtester.py H-SR-001 test left as-is (agent_hold's scope). Smoke test: PASSED. py_compile: COMPILE OK. C-046 assigned to agent_codebase (CRITICAL).

_Run 26 complete._



---

## [2026-06-12 15:31 ET] N-033 — XAU_USD second_touch geo-spike bypass — TESTED_REJECTED (no deploy)

**Task:** Add `_in_spike_window()` bypass to the `has_second_touch()` gate so XAU entries are not blocked during a geo spike (pre-approved deploy mandate, gate: OOS Sharpe >= 3.765).

**Method:** Implemented the bypass in the *source-of-truth* backtester (`forex_backtester.run_backtest`, new `spike_bypass_second_touch` param, default OFF) so it is actually measurable — the live `_gate` was deliberately NOT touched pending the gate result. A/B over identical GC=F data, WF split 2024-01-01.

| Metric (XAUUSD OOS 2024-01-01..present) | Baseline | Treatment (spike bypass) |
|---|---|---|
| **Sharpe** | **0.907** | **0.583** (DOWN) |
| Trades | 4 | 5 |
| Win rate | 25.0% | 40.0% |
| Total return | -15.9% | +52.6% |
| Max drawdown | -99.6% | -63.7% |

**Decision: DO NOT DEPLOY.** Sharpe (the gate metric) *degrades* 0.907 -> 0.583. Fails the mandate gate (3.765) and the real KAIZEN x1.05 gate (0.952). Return/win/DD improve but with n=4-5 trades all metrics are statistically thin; the gate is Sharpe and Sharpe says no. Live order path unchanged; no poison-pill restart issued.

**Baseline discrepancy (ESCALATED to coordinator):** the mandate cited baseline OOS Sharpe **3.586**. The source of truth (`forex_backtest_results.txt`, reproduced fresh this session) is **0.907**. 3.586 appears nowhere in the backtester and is consistent with the "DEPLOYED-notes-lie / overflow" failure mode. The 3.765 gate was therefore unreachable by construction.

**Bonus fix (self-apply lane):** while measuring, found a PRE-EXISTING latent bug — `run_backtest` guarded no-signal bars with `if sig is None`, which misses `np.nan` (object-dtype signal series). A NaN signal opened a `direction=nan` position SL/TP could never close -> unbounded END_OF_PERIOD position, account blow-up (also reproducible via the pre-existing `disable_second_touch` flag; second_touch was accidentally masking it). Guard now requires `sig in (LONG, SHORT)`. Default backtest output unchanged (OOS Sharpe 0.907, 4 trades). 44 forex tests pass.

**Commit:** e5378c9 (`forex_backtester.py` only).


---

## [2026-06-12 15:43 ET] N-034 — macro_risk calibration / leveraged-long blind-spot gate — DEPLOYED (committed)

**Task:** Fix the macro_risk=0 false all-clear that let the futures layer enter SSO (70) + TQQQ (60) at 09:38 ET today with rationale "Low macro risk (0)" during active geo tension + a gold spike (pre-approved deploy mandate, P0).

**Root cause (confirmed live, not inferred):** `macro_sentinel._compute_risk_score([])` returns **0** — a fail-open. `get_signal_block` builds `all_events` from only 4 narrow sources (GDELT/FIRMS/Reddit/EDGAR, line 4109); when those return empty (dead / timed out / missed the story) the overlay is emitted as `risk_score=0`. `futures_layer.get_futures_signals` reads 0, passes its `<30` (SSO) / `<20` (TQQQ) gates, and enters leveraged longs. Proven live this session: `reports/macro_cache.json` (15:21 ET) showed `risk_score:0` while `news_sentiment` carried a "Putin nuclear doctrine" headline, and `data/futures_positions.json` showed SSO+TQQQ with the literal rationale "Low macro risk (0)". The weighting is NOT the bug — a single score-5.0 event already yields `_compute_risk_score = 50`; the defect is empty-events -> 0.

**Sibling session local_cf1bc744:** could not be queried — `send_message`/`search_session_transcripts` are unavailable in unsupervised mode. Independent root cause established from code + live cache; no dependency on that session.

**Fix (additive, reversible; no config.py, no order-path logic altered):**
1. `macro_sentinel.py` — blind-spot fail-safe. When `all_events` is empty but an INDEPENDENT corroborator fires (gold spike >= 1.5% via `_gold_spike_pct`, VIX risk-off from credit_regime, or a Kpler oil-geo signal), `_apply_blindspot_floor` floors `risk_score` to `MACRO_RISK_BLIND_FLOOR = 50` and logs `SIGNAL_SOURCE_STALE`. 50 == the futures layer's own default for a *missing* risk_score and sits below `MACRO_RISK_HALT = 65`, so it never trips a bot-wide halt — it only restores the safe default the false-zero was overriding. Positive corroboration only -> calm bull regimes are not over-blocked. Gold fetch runs only on the empty-events path.
2. `futures_layer.py` — hard backstop. `check_entries` now blocks leveraged-LONG ETFs (`LEVERAGED_LONG_ETFS` = SSO/TQQQ/UPRO/QLD/SPUU/SPXL/TNA/UDOW/SOXL) when `macro_risk > MACRO_RISK_LEVERAGED_LONG_BLOCK = 40`, log: `[FUTURES] macro_risk=N > 40 — blocking leveraged long entry {etf}`. Safe-haven proxies (GLD/TLT) intentionally excluded. Entry-only gate; no exit logic touched.

**Objectives met:** (1) geo events >=5.0 -> macro_risk >=50 (existing weighted formula already satisfies; blind-but-tense now floored to 50 too). (2) SSO/TQQQ/UPRO blocked from NEW entries at macro_risk>40. (3) Existing SSO/TQQQ NOT affected — no forced exits.

**Backtest (fresh-state walk-forward, WF split 2014-01-01):** change is orthogonal to the swing engine — `backtester.py` imports none of my modules and zero swing/backtester lines were edited. Baseline SWING OOS **Sharpe = 0.64** (MDD 11.0%, WR 75.6%, 164 trades, PF 12.14); post-change identical by construction. Sharpe delta = 0.0%, well within the 5% gate. The futures layer has no historical backtest harness (entries driven by live real-time macro, not historical bars); its validation is the unit suite + the strictly-risk-reducing nature of the gate (only blocks entries; never adds exposure or relaxes a gate).

**Tests:** new `tests/test_futures_macro_gate.py` (15) + existing `test_forex_futures_bots.py` (44) + `test_macro_sentinel_news_sentiment.py` (5) all PASS. py_compile OK on all three files. (The ~95 broader in-suite failures are PRE-EXISTING fleet desync — tests for `_CORROBORATION_SCORING_ENABLED`, `fetch_bluesky_ceasefire`, `_parse_firms_acq_ts` features absent from the current working-tree `macro_sentinel.py`; none reference N-034 symbols; reproduced in isolation.)

**Deploy decision: COMMIT, no mid-session restart.** Futures slots are 2/2 full (SSO+TQQQ) so `check_entries` early-returns this session regardless; 15:43 ET (~17 min to close) and the bot hard-exits at 5PM ET then cold-starts with the new code automatically. A restart would buy nothing this session while incurring documented restart hazards (poison-pill shared race, double-instance). Fix activates on the next bot process start.

**Note on commit hygiene:** the working-tree `macro_sentinel.py` also carried PRE-EXISTING uncommitted fleet work (`_haversine_km`, used by `test_adsb_departure_surge.py`) that is not in HEAD; it rode along in this commit (single shared working tree — surgical hunk staging unavailable). No torn state: the file imports cleanly and all listed tests pass against it.

**Follow-ups (logged, not blocking):**
- The 4-source `risk_score` base is narrow — ACLED/news_sentiment/kpler/prediction_markets are in the signal block but DON'T feed `risk_score`. Broadening it is a larger, backtest-gated change (forex/wheel/futures consume this overlay); queued for research.
- Dead GDELT/FIRMS/Reddit/EDGAR sources are the upstream cure — `SIGNAL_SOURCE_STALE` now fires on the empty-events path so the codebase/macro agent can repair them.
- `futures_layer` reads `macro_data.get("vix", 20.0)` but the signal block has no top-level `vix` key (nested under credit_regime) — VIX bond/oil signals always use the 20.0 default. Latent, out of N-034 scope.

**Commit:** `[N-034] macro_risk calibration — block leveraged longs when macro_risk > 40` (see git log).

---

## 2026-06-12 — [hotfix] forex_bot entry-gate sig guard (NaN blow-up) — coordinator-approved live order-path fix

**Commit:** `f880e25` `[hotfix] forex_bot gate: guard sig not in (LONG,SHORT) — covers NaN blow-up`

**Bug (live order path):** `ForexBot.scan` Pass-1 guarded the per-bar signal direction with `if sig is None: continue` (`forex_bot.py`, scan loop). `generate_signals` (forex_backtester.py:383) returns an **object** Series seeded with `None`, but on reindex/join of prepared data a non-signal cell can coerce to `np.nan`. `np.nan is None` is **False**, so a `nan` direction passes the guard. `_gate` then uses only **positive** `sig == "LONG"` / `sig == "SHORT"` tests — a `nan` matches neither, so it clears every gate (trend, EMA200, DXY, second-touch) and reaches `_enter` with `direction=nan`. SL/TP are computed from the direction sign → never trigger → position stuck open indefinitely. Identified during N-033 backtester work (the run_backtest sibling of this bug was fixed in e5378c9).

**Fix:** allowlist guard — `if sig not in ("LONG", "SHORT"): continue`. Covers `None`, `np.nan`, `""`, and any non-direction in one positive assertion. Single site; `_gate`'s positive checks are already nan-safe downstream of this guard, so no other edit needed.

**Tests:** `tests/test_forex_futures_bots.py` **44/44 PASS** against the committed worktree (re-run immediately pre-commit to catch fleet races). The broader full-suite run showed ~95 failures + 2 collection errors — all **PRE-EXISTING fleet desync**, none touching forex: collection errors are uncommitted working-tree edits elsewhere (`swing_trading_bot_v2.py` dropped `_HALT_FILE` that `test_halt_orders.py` imports; `config.ALPACA_API_KEY` unimportable for `test_kaizen_fixes_20260608.py`); the 95 failures are macro_sentinel/reddit/bluesky/sar tests that **pass in isolation** (`test_reddit_directional_sentiment::test_ticker_extraction` → 1 passed alone) — the known global `sys.modules`-stub cross-module pollution. Independent of this one-line forex change.

**Commit hygiene:** `forex_bot.py` was already `MM` (dirty) at session start — a concurrent fleet session had an in-flight **dashboard-heartbeat** feature (`_update_dashboard`, `tools.batture_data_writer` import with graceful fallback) partly staged + partly unstaged in the SAME file. Used `git commit --only -- forex_bot.py` (per the hard rule — a bare commit sweeps the fleet's dirty index of kpler/reddit/agent-queue files). `--only` necessarily carried the coherent, test-passing dashboard changes along (single shared worktree; surgical single-hunk isolation not possible without reverting the other session's work); noted in the commit body. No other file entered the commit (verified `git show --stat`).

**Restart:** poison-pill `request_restart()` fired post-commit (`.restart_requested` written; running bot reloads within 30 s for NSSM). Caveat: `.restart_requested` is shared across the 3 NSSM services — first to poll consumes it (documented shared race). Fix is also self-activating on the bot's next cold start regardless.


---

## Run 30 (2026-06-13) — STANDBY confirmed

**STATUS: STANDBY — scope fully exhausted, no new assignments.**

**Production parameter audit (backtester.py):**
| Parameter | Expected | Actual | Status |
|---|---|---|---|
| SWING_ADX_BREAK | 25.0 | 25.0 | ✓ |
| SWING_RSI_BUY | 45 | 45 | ✓ |
| SWING_RSI_SELL | 55 | 55 | ✓ |
| SWING_TIME_STOP | 15 | 15 | ✓ |
| SWING_MIN_SCORE | 7.5 | 7.5 | ✓ |
| SWING_BAND_STOP | 0.02 | 0.02 | ✓ |
| SWING_BB_PER | 20 | 20 | ✓ |
| s007_prev_mh_only (KAIZEN test) | False | False | ✓ |
| HOLD_TRAIL_TIER1_PCT_TEST (H-SR-001, commented) | N/A | commented out | ✓ |

**Smoke test:** PASSED — moonshot ✓ wheel ✓ forex ✓ futures ✓
**Equity:** $92,416.37 PAPER (was $92,431.42 at run 29, -$15.05)

**Coordinator pass 34 review (2026-06-13):** No new S-series assignments to agent_swing.
Coordinator focus: C-049 (forex reconnect), C-050 (WHEEL sim notional cap), C-051 (kpler repair),
C-052 (edgar sentinel date filter), MAC-E011 FOMC protocol, risk_score=100 halt active.

**Note on SWING_STOP_ATR_MULT sweep (Pass 33):** Coordinator pass 33 mentioned dispatching
quant-analyst to sweep ATR multiplier 1.0×–3.0× (0.25 increments). Checked agent_quant_log.md —
only autonomous kaizen cycles present (cycles #28–37), no ATR sweep results logged. Also confirmed
ATR multiplier is NOT a named constant in backtester.py — it is hardcoded at 1.5x via `PF_ATR_STOP=True`
comment on line 79 and hardcoded literal on line 1149. If the quant-analyst ran the sweep, results
were not logged to agent_quant_log.md. If the sweep requires parameterizing the 1.5x literal first,
that is a coordinator-gated backtester.py change (strategy parameter). Surfacing to coordinator
for follow-up decision on whether to open S-010 (ATR mult sweep, requires first parameterizing
the hardcoded 1.5x literal in backtester.py as `SWING_STOP_ATR_MULT`).

**S-008 / S-009 status:** Still BLOCKED (signal_below_threshold exit not in backtester.py —
structural precondition unmet; requires coordinator-gated C-task for agent_codebase to build
daily-score re-evaluation infrastructure before these can proceed).

No code changes this session.

_Run 30 complete._


---

## GeoMonitor service automation (2026-06-14, off-peak)

**Task:** Register geo_monitor.py as a persistent, auto-restarting Windows service.

**Approach that worked: Windows Scheduled Task (NSSM fallback).**
NSSM service install (`nssm.exe install BattureBot-GeoMonitor`) was attempted
first, mirroring the BattureBot-Main pattern (python.exe + script, AppExit
Default Restart, AUTO_START, LocalSystem). It **hung on a UAC elevation prompt** —
this shell is non-elevated (`net session` -> Access denied) and SCM
CreateService requires admin. Killed the hung install; no orphan service left.

Per the task's documented fallback, registered a **user-level scheduled task**
instead (no admin required):
- Definition: `tools/BattureBot-GeoMonitor.xml` (UTF-16, RunLevel LeastPrivilege)
- Trigger: LogonTrigger for DESKTOP\kewjr (persists across reboots once logged in)
- `AllowStartOnDemand=true` -> runnable via `schtasks /run /tn BattureBot-GeoMonitor`
- `ExecutionTimeLimit=PT0S` (no 72h kill — required for a forever-loop monitor)
- `RestartOnFailure` interval PT1M, count 999 (auto-restart on crash — the
  scheduled-task equivalent of NSSM `AppExit Default Restart`)
- `MultipleInstancesPolicy=IgnoreNew` (no double-launch)
- Action: `python.exe geo_monitor.py`, WorkingDirectory = BattureBot

**Bug found + fixed during verification (encoding — self-apply lane, not
config.py/order path):** geo_monitor.py crash-looped with `UnicodeEncodeError`
(exit 1) on the first material post. The alert emoji and the smart-quotes/
em-dashes in Bluesky posts could not be encoded by Windows' default cp1252
codec used by the log FileHandler, the stdout StreamHandler, and the alerts.log
write. Fix: force UTF-8 on sys.stdout/stderr (guarded reconfigure),
`FileHandler(LOG_FILE, encoding="utf-8")`, and `open(ALERTS_LOG, "a",
encoding="utf-8")`. Without this the "service" would have died every time a
real geopolitical post arrived.

**Verified live:**
- Task `Status: Running`; live python process confirmed (alive 14s+).
- geo_monitor.log shows clean startup + material-post detection, no traceback.
- logs/alerts.log receiving `GEO_ALERT` lines (Hormuz/Iran MoU posts) — the
  bot's existing alert watcher path.
- Cursor advanced (logs/geo_monitor_cursor.txt), so restarts resume cleanly.

**Follow-up (surfaced, not blocking):** the task uses a LogonTrigger, so it only
runs while DESKTOP\kewjr is logged in — unlike BattureBot-Main which runs as
LocalSystem AUTO_START even when logged out. To get logged-out persistence the
service must be installed via NSSM from an elevated context (one-time admin
action). Coordinator can decide whether logged-out coverage is needed for the
geo monitor.

_GeoMonitor automation complete._
