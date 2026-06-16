# C1 Deployment Log

**Created:** 2026-06-15
**Status:** REJECTED — do NOT deploy C1

---

## EXECUTIVE SUMMARY

C1 (staged-exits-only config) was investigated for live deployment. The prior
claimed OOS Sharpe of 2.13 **does not reproduce** on the current backtester
(actual: 1.13). The discrepancy is caused by `SWING_MIN_SCORE` changing from
7.5 to 7.80 (commit cfc6adc, matching the live bot's `MIN_SCORE_TREND`).

On the current codebase, TRUE prod (all flags ON, vol_filter=True) **dominates
C1 on every risk-adjusted metric** — trade-level Sharpe 2.30 vs 1.13, account
Sharpe 0.84 vs 0.44, account MDD -21.8% vs -44.4%.

**Recommendation: do NOT deploy C1. TRUE prod is the correct live config.**

---

## 1. WHAT IS C1

C1 = four backtester flag settings:

| Constant            | Production | C1        | Effect |
|---------------------|------------|-----------|--------|
| `SWING_VOL_FILTER`  | True       | **False** | Drop VolRatio>=1.5 entry gate |
| `PF_ATR_STOP`       | True       | **False** | Drop 1.5xATR hard stop + 3-bar dead-money |
| `PF_SCORE_SIZING`   | True       | **False** | Drop score-tiered 1.0-2.5% sizing -> flat |
| `PF_STAGED_EXITS`   | True       | **True**  | Keep +6% partial / +12% full (already live) |

Entry gates unchanged: EMA20>50>200, MACD hist>0 & rising, ADX>25, RSI[45,70],
SPY-bull regime, SWING_MIN_SCORE>=7.80.

---

## 2. VALIDATION RESULTS (standard backtester `--c1` path)

Run: `python backtester.py --c1` — 2026-06-15 18:39:53
Train: 1993-01-01 to 2014-01-01 (21 yr IS) | Test: 2014-01-01 to today (12.5 yr OOS)

### Trade-level OOS SWING metrics

| Config | n | WR | PF | Sharpe | MDD |
|--------|---|----|----|--------|-----|
| A0 baseline (volF=T, no flags) | 82 | 73.2% | 15.82 | **0.67** | -18.3% |
| TRUE prod (volF=T, staged+atr+sizing) | 229 | 61.1% | 8.10 | **2.30** | -12.6% |
| C1 (volF=F, staged only) | 58 | 77.6% | 10.21 | **1.13** | -10.4% |

### Portfolio equity-curve OOS metrics

| Config | TL_Shrp | Slv_Shrp | Acct_Shrp | Acct_MDD | Acct_CAGR | n |
|--------|---------|----------|-----------|----------|-----------|---|
| A0 baseline | 0.67 | 0.75 | **0.77** | -24.8% | 8.6% | 82 |
| TRUE prod | 2.30 | 2.95 | **0.84** | -21.8% | 6.1% | 229 |
| C1 | 1.13 | 1.22 | **0.44** | -44.4% | 14.8% | 58 |

### Why C1 is rejected

1. **Account Sharpe 0.44 < 0.77 (A0) < 0.84 (TRUE prod)**: worst risk-adjusted
   account return of the three configs
2. **Account MDD -44.4%**: nearly double A0 (-24.8%) and TRUE prod (-21.8%).
   Unacceptable drawdown for a compounding account.
3. **Only 58 OOS trades** (vs 229 for TRUE prod): thin sample, unreliable
4. **TRUE prod dominates**: highest account Sharpe (0.84), lowest MDD (-21.8%),
   highest sleeve Sharpe (2.95), most trades (229)

C1's higher CAGR (14.8% vs 6.1%) comes at unacceptable risk — removing the vol
filter without ATR stops admits high-volatility names with wide band stops,
amplifying drawdown during adverse regimes.

---

## 3. WHY THE PRIOR 2.13 DOES NOT REPRODUCE

The 2.13 was produced by `_wf_sweep.py` on 2026-06-14 22:55 (commit b0060e7).
Between that run and now, `SWING_MIN_SCORE` changed from 7.5 to 7.80 (commit
cfc6adc). This raised the conf_score entry gate in `_simulate_one:1515`:

```python
if conf_score < SWING_MIN_SCORE:  # was 7.5, now 7.80
    continue
```

Effect on trade counts (OOS):

| Config | Prior (7.5) | Current (7.80) | Drop |
|--------|-------------|----------------|------|
| A0 baseline | 164 | 82 | -50% |
| C1 | 154 | 58 | -62% |
| TRUE prod | n/a | 229 | — |

The 7.80 value matches the live bot's `MIN_SCORE_TREND` and is the correct
production config. The prior 2.13 was computed on a config that doesn't match
live production.

Additionally, TRUE prod was not in the original sweep. Under 7.80, TRUE prod
scores 2.30 — the tighter gate HELPS when combined with ATR stops + score
sizing (filters out low-quality signals that would have been stopped out anyway).

---

## 4. BACKTESTER FIX: THE GAP THAT WAS CLOSED

### Problem

`run_walkforward_comparison` (the `--walkforward` path) only tested vol_filter
True vs False. It passed **no flags** to `_simulate_one`, so all exit/sizing
flags defaulted to False. This meant:
- It couldn't test C1 (requires `staged_exits=True`)
- It couldn't test TRUE prod (requires all PF_* flags)
- There was no standard path to validate any flag combination

The C1 number (2.13) came from `_wf_sweep.py`, a standalone harness outside the
backtester. No canonical way to reproduce it.

### Fix

Added `run_c1_validation()` and `--c1` CLI argument to `backtester.py`. This
function runs three configs (A0/TRUE prod/C1) through `_simulate_one` and
reports trade-level IS/OOS metrics AND portfolio equity-curve metrics (sleeve +
account Sharpe, CAGR, MDD). Results write to `c1_validation_results.txt`.

Usage: `python backtester.py --c1`

---

## 5. LIVE BOT AUDIT — what C1 would have changed

This audit was completed even though deployment is rejected, to document the
exact wiring gap for future reference.

### 5.1 ATR Hard Stop (to be REMOVED under C1)

- **Constant:** `swing_trading_bot_v2.py:201` — `SWING_STOP_ATR_MULT = 1.5`
- **Stop floor:** line 202 — `MIN_STOP_PCT = 0.005` (0.5% of price)
- **ATR calc:** lines 1892-1899 — `TechnicalAnalysis.atr()` 14-period
- **Stop placement:** lines 2391-2420 — `stop_dist = SWING_STOP_ATR_MULT * atr`
- **3-bar dead-money:** lines 7437-7446 — exit if no favorable move in 3 bars

Under C1, both the ATR stop and 3-bar dead-money would be removed. The band stop
(lower_BB - 2%) would be the only downside protection. **This is NOT live** — the
band stop exists only in `backtester.py:64` (`SWING_BAND_STOP = 0.02`) as a
fallback. `swing_trading_bot_v2.py` has NO band stop check in `monitor_positions()`.

### 5.2 Score-Sizing Ladder (to be REPLACED under C1)

- **Lines 2430-2438:** Risk % by score tier:
  - score >= 8.5: 2.5%
  - score >= 8.0: 2.0%
  - score >= 7.5: 1.5%
  - else: 1.0%
- **Line 2440:** `shares = int(equity * risk_pct / risk_per_share)`
- **Concentration cap:** line 236 — `CONCENTRATION_CAP_PCT = 0.20`

Under C1, this would be replaced with flat base sizing (single risk_pct, no
score tiers). No flat alternative currently exists in the live bot.

### 5.3 Staged Exits (ALREADY LIVE — no change needed)

- **Constants:** lines 209-210 — `PARTIAL_TARGET = 0.06`, `FULL_TARGET = 0.12`
- **Partial exit (+6%) BUY:** lines 7498-7507 — exit 50%, stop->BE+0.5%
- **Partial exit (+6%) SELL:** lines 7551-7560
- **Full exit (+12%) BUY:** lines 7534-7538
- **Full exit (+12%) SELL:** lines 7581-7584
- **Graduated trail (post-partial):** lines 7509-7532

These match C1's backtester behavior. No change needed.

### 5.4 Vol Filter in morning_scan.py

- **Import:** `morning_scan.py:32` — `from backtester import SWING_VOL_FILTER`
- **Gate:** lines 181-184 — `if SWING_VOL_FILTER: vr = ... if vr < 1.5: return None`

Under C1, `SWING_VOL_FILTER = False` would bypass this gate.

### 5.5 Critical Gap: Band Stop Not Live

The backtester uses `SWING_BAND_STOP = 0.02` (lower_BB - 2% cushion) as the
stop when `PF_ATR_STOP=False`. **This stop does not exist in the live bot.**
`swing_trading_bot_v2.py` only has:
1. ATR hard stop (1.5x, always active)
2. Graduated trailing stop (post-partial-TP)
3. Break-even floor (after partial)

Deploying C1 would remove the ATR stop (item 1) and leave the live bot with
**no initial downside stop at all** until the partial TP triggers. The band stop
would need to be IMPLEMENTED in the live bot first.

---

## TRUE_C1_SPEC — exact changes IF deployment were approved

**STATUS: NOT APPROVED — for reference only**

### Change 1: morning_scan.py — remove vol filter gate

```python
# morning_scan.py:32 — change import (or remove)
# morning_scan.py:181-184 — remove the SWING_VOL_FILTER block
```

### Change 2: swing_trading_bot_v2.py — implement band stop

New code needed in `TradeCalculator.calculate()` around line 2391:

```python
# Replace: stop_dist = SWING_STOP_ATR_MULT * atr
# With:    stop = lower_BB * (1 - SWING_BAND_STOP)
# Where lower_BB is the 20-period Bollinger lower band at entry
# SWING_BAND_STOP = 0.02 (from backtester.py)
```

This requires adding BB calculation to the entry signal data flow.

### Change 3: swing_trading_bot_v2.py — remove score-sizing

```python
# Lines 2430-2438: Replace score-tiered risk_pct with flat value
risk_pct = 0.015  # flat 1.5% risk (matches backtester's base sizing)
```

### Change 4: swing_trading_bot_v2.py — remove 3-bar dead-money

```python
# Lines 7437-7446: Remove or gate behind a flag
```

### Change 5: backtester.py — flip constants

```python
SWING_VOL_FILTER = False
PF_ATR_STOP      = False
PF_SCORE_SIZING  = False
PF_STAGED_EXITS  = True   # already True
```

### Pre-deploy verification

- [ ] Band stop implementation + unit tests
- [ ] Re-run `python backtester.py --c1` after all changes, confirm no regression
- [ ] Coordinator sign-off on removing 1.5xATR live hard stop
- [ ] Paper-trade for 20 SWING trades, monitor WR and MDD
- [ ] Rollback plan: revert all 5 changes

---

## 6. RECOMMENDATION

**Do NOT deploy C1.**

TRUE prod (current live config: all flags ON, vol_filter=True) is the validated
optimal configuration:
- Highest account Sharpe: 0.84
- Lowest account MDD: -21.8%
- Highest sleeve Sharpe: 2.95
- Most trades (229) — best statistical power

C1 was a promising candidate when researched on 2026-06-14 with
`SWING_MIN_SCORE=7.5` (trade Sharpe 2.13). After the entry gate was corrected to
7.80 (matching live bot), C1's edge collapsed to 1.13 and its account-level risk
profile is unacceptable (-44.4% MDD).

The C1 deploy objective should be **closed** in the coordinator queue.

---

## 7. REPRODUCE

```
python backtester.py --c1    # canonical path, writes c1_validation_results.txt
```

Prior (non-canonical) harnesses: `_wf_sweep.py`, `_wf_portfolio.py` — these
produced the 2.13 figure on an older codebase with SWING_MIN_SCORE=7.5. Do not
use them as authoritative references.
