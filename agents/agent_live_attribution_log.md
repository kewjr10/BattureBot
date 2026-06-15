# Live Trade Attribution Analysis — LIVE_ATTR_2026-06-15

**Date:** 2026-06-15  
**Data range:** 2026-05-27 through 2026-06-15 (15 trading days)  
**Source:** data/trade_log.jsonl (171 records, 75 completed exits)

---

## Executive Summary

**Grand total P&L: -$1,656.01** across 75 completed trades (SWING -$1,839, FUTURES +$33, HEDGE +$150).

Two compounding problems explain the entire loss:

1. **Churn bug (now fixed):** 53 of 69 SWING exits (77%) were same-day threshold_tie / signal_below_threshold churn. Cost: -$180 in friction, but the real damage was **opportunity cost** — capital was churning in AAPL 37 times instead of holding a trend.

2. **Real trades lose big, win small:** The 16 non-churn trades have 43.8% win rate but deeply asymmetric outcomes: avg win $57 vs avg loss $-229. This is **inverted** from what a trend-following system should produce.

---

## Section 1: Layer Breakdown

| Layer | Trades | P&L |
|-------|--------|-----|
| SWING | 69 | -$1,839.05 |
| FUTURES/FOREX | 4 | +$33.04 |
| HEDGE | 2 | +$150.00 |
| **TOTAL** | **75** | **-$1,656.01** |

## Section 2: Exit Reason Decomposition (SWING only)

| Exit Reason | Count | % | Win Rate | Total P&L | Avg P&L | Avg Hold |
|-------------|-------|---|----------|-----------|---------|----------|
| threshold_tie | 27 | 39.1% | 63.0% | +$144.86 | +$5.37 | 0d |
| signal_below_threshold | 26 | 37.7% | 30.8% | -$325.32 | -$12.51 | 0d |
| stop_loss | 4 | 5.8% | 25.0% | -$940.59 | -$235.15 | 0d |
| break_even_stop_fill | 4 | 5.8% | 50.0% | -$9.38 | -$2.35 | 0d |
| full_tp | 2 | 2.9% | 100.0% | +$20.50 | +$10.25 | 0d |
| stop_fill_reconciled | 2 | 2.9% | 0.0% | -$4.32 | -$2.16 | 0d |
| macro_veto_close | 2 | 2.9% | 0.0% | -$1,100.00 | -$550.00 | multi |
| manual_close_oob | 1 | 1.4% | 100.0% | +$355.20 | +$355.20 | 0d |
| coordinator_directed_exit | 1 | 1.4% | 100.0% | +$20.00 | +$20.00 | multi |

**Key insight:** Zero genuine take-profit hits. The two "full_tp" exits netted $20.50 total — essentially break-even fills from compressed 2R TPs, not the 12% take-profit targets.

## Section 3: Churn Analysis (Historical — Bug Now Fixed)

The threshold_tie/signal_below_threshold churn was caused by the old conviction-check exit logic (removed; test_batturebot.py:1795-1796 confirms deletion). The _same_day_exits re-entry block (swing_trading_bot_v2.py:2544) provides a backstop.

| Date | Symbol | Entries | Exits | Net P&L |
|------|--------|---------|-------|---------|
| 2026-05-29 | DDOG | 11 | 11 | +$90.22 |
| 2026-05-29 | QQQ | 5 | 5 | -$415.98 |
| 2026-06-02 | AAPL | 16 | 16 | +$54.64 |
| 2026-06-03 | AAPL | 22 | 21 | -$44.86 |
| 2026-06-03 | BAC | 3 | 3 | -$108.00 |
| 2026-06-08 | BAC | 3 | 2 | -$7.00 |
| 2026-06-11 | DAL | 2 | 2 | +$350.38 |

**Total churn entries:** 68 across 10 symbol-days  
**Churn P&L:** -$180.46 (friction cost, not catastrophic)  
**Opportunity cost:** AAPL rallied from $314 to $317+ while the bot churned 37 times for +$9.78 net. A single held position at 100 shares would have made +$300+.

**Status: RESOLVED.** Post-fix (after ~06-08), entries reduced to 1-2 per symbol per day.

## Section 4: Score-to-Outcome Calibration

| Score Bucket | Count | Win Rate | Total P&L | Avg P&L | Real Trades Only |
|-------------|-------|----------|-----------|---------|------------------|
| no_score | 6 | 66.7% | -$1,076.98 | -$179.50 | 6 trades, 66.7% WR, -$1,077 |
| 7.80–8.49 | 27 | 63.0% | +$144.86 | +$5.37 | (all churn) |
| 8.50–8.99 | 22 | 36.4% | -$5.86 | -$0.27 | 2 real, 0% WR, -$7 |
| 9.00–9.49 | 7 | 28.6% | +$197.39 | +$28.20 | 3 real, 67% WR, +$351 |
| 9.50+ | 7 | 14.3% | -$1,098.46 | -$156.92 | 5 real, 20% WR, -$926 |

**CRITICAL FINDING: Score calibration is inverted.**
- Score 9.5+ has 14.3% win rate and -$1,098 P&L (worst bucket)
- Score 9.0–9.49 is the only profitable bucket on real trades (+$351)
- The highest-score trade in the log (GS at 10.5) produced the largest single loss (-$678)

**Root cause hypothesis:** High scores correlate with high ADX and strong recent momentum. By the time ADX is extreme (GS had ADX 39.3, 36% ROC-63), the trend may be exhausted. The scoring stack rewards momentum strength but doesn't penalize late entry into an extended move.

## Section 5: Symbol-Level P&L

| Symbol | Layer | Trades | Churn | W/L | P&L |
|--------|-------|--------|-------|-----|-----|
| GS | SWING | 1 | 0 | 0/1 | -$678.16 |
| LUV | SWING | 2 | 0 | 0/2 | -$459.32 |
| QQQ | SWING | 5 | 2 | 1/4 | -$415.98 |
| DAL | SWING | 3 | 0 | 1/2 | -$294.62 |
| SPXS | FUTURES | 1 | 0 | 0/1 | -$192.80 |
| GLD | FUT+SWING | 3 | 0 | 1/2 | -$188.35 |
| BAC | SWING | 6 | 3 | 1/5 | -$112.67 |
| AAPL | SWING | 37 | 37 | 18/19 | +$9.78 |
| DDOG | SWING | 11 | 11 | 7/4 | +$90.22 |
| TQQQ | FUTURES | 1 | 0 | 1/0 | +$414.30 |
| DAL (hedge) | HEDGE | 1 | 0 | 1/0 | +$195.00 |

**Sector concentration:** 4 of top 5 losers are financials (GS, BAC) or cyclicals (LUV, DAL). All were entered long during what became a macro-bearish window (06-10 macro veto). The system had no sector-level risk cap.

## Section 6: Entry Timing

| UTC Hour | ET Hour | Trades | Win Rate | P&L |
|----------|---------|--------|----------|-----|
| 14:00 | 10:00 | 17 | 18% | -$1,063 |
| 15:00 | 11:00 | 16 | 38% | -$157 |
| 16:00 | 12:00 | 2 | 50% | +$15 |
| 17:00 | 13:00 | 11 | 64% | +$41 |
| 18:00 | 14:00 | 12 | 67% | +$54 |
| 19:00 | 15:00 | 4 | 50% | -$6 |

**CRITICAL FINDING: 10AM ET entries have 18% win rate and -$1,063 P&L.**

This matches a well-known pattern: the first 30-60 minutes after open are noisy with gap fills, opening-range fakeouts, and institutional rebalancing. The bot's 5-minute scan fires immediately at market open, catching these false signals.

Afternoon entries (1-2 PM ET) have 64-67% win rate and positive P&L. The trend signal is more reliable after the opening noise settles.

## Section 7: Same-Day Re-Entry After Stop-Out

| Date | Symbol | Stop P&L | Re-entries | Subsequent P&L | Net |
|------|--------|----------|------------|----------------|-----|
| 2026-05-29 | QQQ | -$148 | 4 | -$268 | **-$416** |
| 2026-06-08 | BAC | -$7 | 2 | $0 | **-$7** |
| 2026-06-11 | DAL | -$5 | 1 | +$355 | **+$350** |

QQQ was stopped out, re-entered, stopped again, re-entered again — 4 times on 05-29. This is the definition of revenge trading against a choppy market. DAL worked because the Iran de-escalation event genuinely changed the setup.

**The _same_day_exits block now prevents this pattern** (added post-churn fix).

## Section 8: GS Stop-Loss Deep Dive

The single largest loss in the entire trade log:

- **Entry:** $1,081.50 (fill), score 10.5 (highest ever)
- **Stop set at:** $1,025.39 (1.5× ATR = $55.87 below entry)
- **Actual exit:** $996.73 (2.28× ATR = $84.77 below entry)
- **P&L:** -$678.16 (-7.8%)
- **Slippage through stop:** $28.66 (stop at $1,025, filled at $997)

This represents **$229 of stop-loss slippage** — the stop was correct at 1.5× ATR but filled 0.77× ATR worse. On a $1,000+ stock with limited lot size (8 shares), a fast market gap through the stop is expected. For high-priced stocks, the ATR-based stop must account for wider fills.

**If 2.0× ATR stop:** Entry would have survived to $1,007 before triggering. Unknown if this would have changed outcome (same gap would still fill below).

## Section 9: The Take-Profit Problem

Current TP logic: entry × 1.12 for new positions (12% target). For a SWING horizon (expected hold 5-20 days), this target is essentially unreachable:

- SPY ATR ~$6.81 on $760 stock = 0.9% daily range
- AAPL ATR ~$5.64 on $315 = 1.8% daily range
- Reaching 12% requires ~7-13 ATR moves in one direction

The backtester achieves its CAGR through the trailing stop, not the fixed TP. The 12% TP is a ceiling that should almost never trigger — but the bot's exit logic was terminating positions long before they could run via threshold_tie/signal_below_threshold (now fixed) and break_even_stop_fill.

**With the churn fix deployed, the question becomes: will the trailing stop now let winners run?** The only way to know is to track the next 20+ non-churn exits.

## Section 10: Estimated Friction Cost

| Item | Amount |
|------|--------|
| Churn notional traded | $1,587,529 |
| Estimated bid-ask spread cost (0.02% RT) | ~$317 |
| Actual churn P&L | -$180 |
| Opportunity cost (AAPL hold vs churn) | ~$300+ |
| **Total churn cost** | **~$500-800** |

---

## Actionable Recommendations

### R1: MINIMUM HOLD PERIOD AFTER ENTRY (HIGH PRIORITY)
**Problem:** Positions exit within one scan cycle (5-8 min).  
**Fix:** Add a 30-minute minimum hold period after fill. No exit (except hard stop_loss at broker) within MIN_HOLD_MINUTES=30 of fill_timestamp.  
**Expected impact:** Eliminates any residual churn that the _same_day_exits block doesn't catch. The backtester implicitly has daily bars so it never sees intraday churn.  
**Status:** Needs backtest on intraday data; safe to implement as a guard.

### R2: DELAY FIRST SCAN TO 10:30 AM ET (HIGH PRIORITY)
**Problem:** 10AM entries have 18% win rate (-$1,063 P&L). Opening 30 min is noise.  
**Fix:** Set SCAN_START_TIME = "10:30" ET. The first entry scan begins 60 minutes after open instead of at open.  
**Expected impact:** Based on this data, eliminates the worst timing bucket. 10AM entries account for $1,063 of the $1,839 SWING loss.  
**Backtest:** Run walk-forward with entry_start=10:30 vs 10:00 to quantify.

### R3: SCORE CALIBRATION — ROC-63 EXHAUSTION PENALTY (MEDIUM PRIORITY)
**Problem:** Score 9.5+ has 14% win rate. High ADX + high ROC-63 predicts LATE entry, not strong entry.  
**Proposal:** Add a diminishing-returns penalty when ROC-63 > 30%: score -= min(1.0, (roc63 - 30) * 0.02). This caps the "momentum bonus" and prevents entering stocks that have already moved 30%+ in 63 days.  
**Backtest:** Walk-forward with/without the ROC-63 exhaustion penalty.

### R4: HIGH-PRICE STOCK STOP ADJUSTMENT (MEDIUM PRIORITY)
**Problem:** GS at $1,081 had $29 stop slippage on 8 shares. ATR-based stops on $1,000+ stocks need a slippage buffer.  
**Fix:** For stocks > $500, use stop = entry - 1.75×ATR (instead of 1.5×ATR), or reduce position size to cap dollar-loss at 1% of equity regardless of ATR.  
**Expected impact:** Prevents outsized single-trade losses. GS cost 0.68% of equity in one trade.

### R5: SECTOR CONCENTRATION LIMIT (LOW PRIORITY)
**Problem:** 4 of 5 biggest losers were correlated (financials + cyclicals) that all failed on the same macro event.  
**Fix:** Max 2 positions in same GICS sector, or max 40% of active SWING notional in one sector.  
**Note:** This is a portfolio construction issue, not a signal issue. Defer to coordinator.

### R6: VERIFY TRAILING STOP IS FUNCTIONING POST-CHURN-FIX (HIGH PRIORITY)
**Problem:** With churn eliminated, the trailing stop should be the primary profit-taking mechanism. But we have zero trailing_stop exits in 15 days of trading.  
**Action:** Monitor the next 10 SWING exits. If no trailing_stop exits appear within 5 trading days of the churn fix, investigate whether the trail logic is arming correctly.

---

## Open Positions (not yet exited as of 06-15)

Based on entry records with no matching exit:
- SPY (SWING, BUY, 06-04, $752.66, score 8.5)
- BAC (SWING, BUY, 06-12, $55.72 fill, score 8.5)
- SBUX (SWING, BUY, 06-12, $102.18 fill, score 10.5)
- JPM (SWING, BUY, 06-12, $318.99 fill, score 10.5)
- DAL (SWING, BUY, 06-11, $77.22 fill, score 9.0)
- LLY (SWING, BUY, 06-11, $1,166.84 fill, score 8.5)
- LUV (SWING, BUY, 06-11 — may have been stopped)
- SSO (FUTURES, 06-12)
- SPXS (FUTURES, 06-11 hedge re-entry)
- GLD (FUTURES, 06-10)
- XOM (SWING manual, 05-29, $147.50, Hormuz thesis)
- AAPL (SWING, 06-03 — last entry before close, may still be held)

---

## Tags
LIVE_ATTR_2026-06-15 | attribution | churn-analysis | score-calibration | entry-timing | stop-slippage
