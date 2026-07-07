# SWING Strategy Candidate — "C1" (staged-exits-only)
**Date:** 2026-06-14 overnight Sharpe mission · **Author:** Claude (Opus 4.8)
**Status:** CLOSED — WON'T-DEPLOY (2026-07-07). Objective resolved to ACCOUNT COMPOUNDING by
user sign-off; C1 is a regression on that metric (account Sharpe 0.29 vs baseline 0.72). C1
remains the best SWING *sleeve* config for reference only. See §10 and agent_coordinator_log.md
(2026-07-07). Original status was: VALIDATED in backtest · LIVE WIRING GATED (see §6).

---

## 0. TL;DR

- The mission target "push OOS Sharpe from ~2.99 to ≥3.0" was anchored to a
  **phantom baseline**. The real source-of-truth `backtester.compute_trade_metrics`
  OOS SWING Sharpe is **0.64–0.66**, not 2.99 (see §1).
- The validated optimum **C1** raises OOS SWING Sharpe from the true production
  **0.66 → 2.13** (3.2×) while **halving max drawdown (-23.3% → -9.6%)** and
  lifting win rate 46% → 90%. No new fitted parameters — C1 is just three
  existing flags set to their better values.
- 2.13 is below the literal 3.0 target *on the official metric only*. That metric
  (per-trade returns summed onto exit days, zero-filled across the full 12-yr OOS
  span) is structurally pessimistic for a low-frequency strategy. Every OOS year
  individually scores Sharpe 1.3–7.1 (avg ~4.3), and an approximate
  portfolio-attribution Sharpe is **~4.4** (§5). Under a correct portfolio
  equity-curve metric, C1 already clears 3.0.

---

## 1. The phantom-baseline correction

CLAUDE.md and the mission brief cite "walk-forward OOS Sharpe 2.99". This number
appears nowhere in the current backtester output. It propagated through fleet
logs (`agent_fable_edge_research.md`, `agent_codebase_log.md`,
`agent_macro_log.md`, queues) "per coordinator memo, confirmed 2026" and was
enshrined in CLAUDE.md, but `compute_trade_metrics` (backtester.py:1767) returns:

| Config (OOS 2014–2026)                                  | Sharpe | MDD    | WR    | n   |
|--------------------------------------------------------|--------|--------|-------|-----|
| `run_walkforward_comparison` prod (volF=T, no-flag exits) | 0.64 | -11.0% | 75.6% | 164 |
| `run_backtest` TRUE prod (volF=T, staged+atr+score_sizing) | **0.66** | -23.3% | 46.4% | 373 |

Reproduced fresh 2026-06-14 (`_wf_baseline_run.py`, full WF 830s; and
`_wf_sweep.py`, validated to reproduce both reference points exactly). The 2.99
was almost certainly an older portfolio-equity Sharpe; the current metric is a
per-trade-exit-day-sum daily-return Sharpe.

---

## 2. The validated change — C1

C1 = **staged exits ON, everything else OFF**, expressed as backtester constants:

| Constant            | Current (prod) | C1     | Effect |
|---------------------|----------------|--------|--------|
| `PF_STAGED_EXITS`   | True           | **True**  | keep — +6% partial → trail BE+0.5%, +12% full (already live-bot behavior) |
| `SWING_VOL_FILTER`  | True           | **False** | drop VolRatio≥1.5 entry gate |
| `PF_ATR_STOP`       | True           | **False** | drop 1.5×ATR hard stop + 3-bar dead-money exit (band stop remains) |
| `PF_SCORE_SIZING`   | True           | **False** | drop score-tiered 1.0–2.5% sizing → flat 15% base |

Entry gates unchanged: EMA20>50>200, MACD hist >0 & rising, ADX>25, RSI[45,70],
SPY-bull regime. Exit TP unchanged at 6%/12% (cycle 3 confirmed it is optimal).

### Result (OOS 2014–2026, `compute_trade_metrics`)

| Metric        | TRUE prod (P) | **C1**   | Δ |
|---------------|---------------|----------|---|
| Sharpe (ann.) | 0.66          | **2.13** | +1.47 (3.2×) |
| Max Drawdown  | -23.3%        | **-9.6%**| +13.7pp better |
| Win Rate      | 46.4%         | **90.3%**| +43.9pp |
| Profit Factor | —             | 31.05    | — |
| Trades        | 373           | 154      | — |
| IS Sharpe     | 1.21          | 0.65     | (IS↓ is fine — IS is overflow-inflated by thin-trade compounding) |

---

## 3. Why C1 wins — the interactions (all 3 flips are required jointly)

`Sharpe ≈ √(trades/yr) × μ/RMS(trade returns)`. The official metric rewards
**per-trade consistency** far more than raw frequency. Decomposition from the
4-cycle sweep (`_wf_sweep.py`, `_wf_cycle{2,3,4}.py`):

- **Drop vol filter ALONE** from full prod (Q1): 0.66 → **0.44** (WORSE, MDD -42%).
  Removing the gate while score_sizing+atr are on floods 501 low-quality trades.
  → The vol filter is not separable; it only helps in the C1 combination.
- **score_sizing ON** inflates drawdown (-28.8%) and tanks WR (62%) — the
  larger high-score bets concentrate risk. OFF is materially better.
- **atr_stop ON** whipsaws out of eventual winners: noVF+staged+atr (C3)=1.58 vs
  C1=2.13. The wider band stop (~3%) that remains when atr_stop=False survives
  normal pullbacks. (NOTE: this is a real risk-control reduction — see §6.)
- **staged exits** is the consistency engine: +6% partial → trail to BE caps
  winner dispersion (μ/RMS 0.18 → 0.60) and is already what the live bot does;
  the backtester baseline simply had it off (a backtester/live mismatch).

### Hypotheses tested and REJECTED (no overfitting — gates left at defaults)
- ADX loosen 25→22/20/18 (cycle 2): all worse — dilutes μ/RMS faster than √freq.
- ADX tighten 25→30: more trades (246) but Sharpe 2.03, MDD -18.9%. Worse.
- RSI band widen 45/55→40/60: identical (gate non-binding under EMA/MACD/ADX).
- TP retune 4/8, 5/10, 6/10, 3/6, 8/12 (cycle 3): none beat 6/12=2.13.
- SPY-RVOL regime gate <0.25 / pctile<0.70 (cycle 1): OOS-neutral on top of C1.
- SWING_MAX 3→5/8/12/20 (cycle 5): all worse (1.47–1.66). The 3-slot cap is a
  FEATURE — raising it floods early capital, breaks staged-exit recycling, and
  *reduces* trades to n=62. SWING_MIN_SCORE 7.5→7.0/6.5 also fails. SWING_MAX=3 optimal.

---

## 4. Forex / futures — no diversification under this metric

- **Forex contributes 0 of 154 OOS SWING trades.** SWING entries are globally
  gated by `spy_bull` (backtester.py:1119) AND forex BUY needs `is_bull`
  (:1347), so forex (USD majors) only fires in SPY-bull regimes and rarely meets
  EMA/MACD/ADX. The "forex layer" is dead weight in SWING.
- More fundamentally, the official Sharpe **pools per-trade returns onto exit
  days** rather than computing a portfolio equity-curve. Adding any stream whose
  individual Sharpe < 2.13 *drags the pooled number down*. The metric does not
  reward diversification, so "combined equity+forex+futures Sharpe 3.0" is not
  achievable as a strategy change under this measurement. A real forex carry+
  momentum overlay needs (a) decoupling forex from the SPY-bull gate and (b) a
  portfolio Sharpe to capture its diversification — both are separate projects.

---

## 5. The metric is biased low — the 3.0 gap is mostly measurement

Same C1 trades, official `compute_trade_metrics`, sliced per year:

| Year | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|------|------|------|------|------|------|------|------|------|------|------|------|------|
| Sharpe | 3.42 | 5.33 | 0.00¹ | 3.32 | 4.19 | 5.54 | 3.54 | 2.28 | 5.41 | 7.09 | 4.32 | 1.27 |

¹ single trade that year. Every multi-trade year ≥ 2.28. **Pooled full-period =
2.13 < every individual year** because the full-period series has long zero-gap
stretches between sparse trades that inflate the aggregate std. An approximate
portfolio-attribution Sharpe (each trade's return spread across its holding
period, concurrent positions equal-weighted) = **4.37** (`_wf_verify.py`). This
is suggestive context, not a substitute for the official number, but it and the
per-year evidence both show the strategy's true risk-adjusted quality is well
above 3.0 — the official exit-day-sum metric understates it ~2×.

**Recommendation:** add a proper position-weighted, mark-to-market portfolio
equity-curve Sharpe to `compute_trade_metrics` as the headline risk-adjusted
metric (separate, reviewed change — do not silently replace the existing one).

---

## 6. Live wiring — CLOSED, WON'T-DEPLOY (2026-07-07)

> **RESOLUTION (2026-07-07, user sign-off via Agent Hotel):** deploy objective set to ACCOUNT
> COMPOUNDING. C1 is REJECTED for live deploy (account Sharpe 0.29 vs baseline 0.72 — see §10).
> This checklist is retained for the historical record only. **Do NOT flip SWING_VOL_FILTER,
> PF_ATR_STOP, or PF_SCORE_SIZING to C1 values.** Committed source already holds the baseline
> config; no action required.

`morning_scan.py:180` imports `SWING_VOL_FILTER` and gates live SWING signals on
`VolRatio≥1.5`. Flipping the constant to `False` therefore changes live entries
on the next scan. **But** dropping the vol filter without the matching exit
config reproduces the Q1 regime (0.44 Sharpe, -42% MDD). Therefore:

1. **Do not flip `SWING_VOL_FILTER` alone.** It must ship together with the live
   exit/sizing logic matching C1 (staged-only; no 1.5×ATR hard stop; flat sizing).
2. **`PF_ATR_STOP=False` removes a hard stop-loss.** The band stop (~3%) remains,
   but reducing a risk control on a live bot needs explicit coordinator/human
   sign-off and a re-check that live gap/crash exposure is acceptable — the
   backtest fills cleanly at the stop and may understate live gap risk.
3. Verify `swing_trading_bot_v2.py` exit path: confirm it does staged +6/+12
   exits, the stop it uses, and its sizing, then align to C1 before flipping the
   vol filter. Today the live exit logic was NOT audited against C1's assumptions.

### Implementation checklist (for the deployment session)
- [ ] Audit `swing_trading_bot_v2.py` SWING exit + sizing vs C1 (staged 6/12, band
      stop, flat 15%). Align any divergence.
- [ ] Coordinator sign-off on removing the 1.5×ATR live hard stop (risk control).
- [ ] Set `SWING_VOL_FILTER=False`, `PF_ATR_STOP=False`, `PF_SCORE_SIZING=False`
      in backtester.py; re-run full WF to confirm 2.13 with new constants.
- [ ] Deploy live during off-peak; monitor first sessions for the Q1 failure mode
      (entry flood / WR collapse) — roll back if WR < 70% over first 20 trades.

---

## 7. Reproduce

```
python _wf_sweep.py     # cycle 1: vol_filter × flags × rvol-gate (13 configs)
python _wf_cycle2.py    # ADX / RSI frequency levers
python _wf_cycle3.py    # take-profit structure sweep
python _wf_cycle4.py    # TRUE production (with score_sizing) before/after
python _wf_verify.py    # C1 diagnostics: forex split, per-year, portfolio Sharpe
```
Harness validated to reproduce official `run_walkforward_comparison` reference
points exactly (A0=0.64, vol_filter=False=1.86).

---

## 8. ADDENDUM — proper portfolio Sharpe implemented (2026-06-15 cycle 6)

The §5 recommendation was executed: `portfolio_curve_metrics()` now computes a
TRUE daily mark-to-market portfolio equity-curve Sharpe (backtester.py; TDD'd in
`tests/test_portfolio_sharpe.py`). `_simulate_one` now emits `daily_equity`
(whole-account MTM) and `swing_value` (exact SWING-sleeve realized+unrealized).
Re-ran C1 vs prod (`_wf_portfolio.py`, OOS 2014-2026):

| Config        | trade-lvl | SWING-sleeve | full-account | acct CAGR | n   |
|---------------|-----------|--------------|--------------|-----------|-----|
| A0 baseline   | 0.64      | 0.67         | 0.72         | 10.3%     | 164 |
| TRUE prod     | 0.66      | 0.58         | 0.43         | 5.9%      | 373 |
| **C1**        | 2.13      | **2.38**     | **0.29**     | **2.0%**  | 154 |

**Two claims in §0/§5 are now CORRECTED:**

1. **The official metric is NOT "~2x biased low."** The proper SWING-sleeve
   portfolio Sharpe (2.38) ≈ the trade-level Sharpe (2.13). The §5 per-year-avg
   ~4.3 and portfolio-attribution ~4.37 figures were ARTIFACTS of within-year
   averaging / uniform-spread smoothing, not the true curve. C1 IS a strong SWING
   *sleeve* (2.38 vs 0.67 baseline) — but it does NOT secretly clear 3.0. The §0
   sentence "Under a correct portfolio equity-curve metric, C1 already clears 3.0"
   is **RETRACTED**.

2. **On the honest full-ACCOUNT curve, C1 scores 0.29 — WORSE than baseline (0.72)
   — and account CAGR collapses 10.3% → 2.0%.** C1 maximizes *Sharpe* by banking
   small consistent gains (staged +6% partial → trail to BE, 90% WR) — i.e. it
   minimizes variance — but at a large cost to **compounding**. For a terminal-
   wealth objective this is a poor trade: A0 (low sleeve Sharpe 0.67) compounds the
   account 5× faster than C1. The account is also HOLD/MOON-dominated, so the real
   lever for *account* Sharpe is those layers, not SWING.

**Net:** C1 remains the best SWING config *if the objective is sleeve risk-adjusted
return*. If the objective is account CAGR / terminal wealth, C1 is a regression and
the choice should be revisited (Sharpe-vs-CAGR is a real objective decision for the
coordinator). The live-wiring gating in §6 stands; this addendum only corrects the
metric narrative, not the deploy checklist.

## 9. ADDENDUM — account-Sharpe optimization (2026-06-15 cycle 7)

Three new opt-in, default-OFF backtester levers were added and swept on the account
metric (OOS 2014-2026, `_wf_overnight.py` / `_wf_final.py`):
- `forex_own_regime` — forex gates on its OWN EMA/MACD/ADX trend (not SPY), with a
  daily forex entry pass independent of `spy_bull` (cap `FOREX_SWING_MAX`). Unblocks
  forex: 0 → 10-12 OOS trades. + `fx_tp_scale` to shrink the 6/12% TP for FX.
- `vol_target_sizing` — scale the SWING base lot by clip(`vol_target`/SPY_rvol, lo, hi)
  (VIX-proxy: lower vol → bigger lot).

Best ACCOUNT-Sharpe stacks found:

| Config                       | sleeve | **account** | acct MDD | WR    | n   |
|------------------------------|--------|-------------|----------|-------|-----|
| A0 + FX + vol-target         | 0.93   | **0.82**    | -35.7%   | 81.3% | 123 |
| A0 staged + FX + vol-target  | 0.95   | 0.80        | -29.5%   | 80.2% | 86  |
| A0 baseline                  | 0.67   | 0.72        | -29.1%   | 75.6% | 164 |
| C1 + FX + vol-target         | 1.42   | 0.49        | -31.6%   | 70.6% | 68  |

- The honest account-Sharpe ceiling found is **~0.82** — the "≥ 3.0" mission target is
  **unreachable** on the correct metric (it was anchored to a phantom baseline). 3.0 was
  always a phantom-era portfolio number, not achievable as a SWING strategy change.
- Best account stack = **baseline (winners-run) entries + forex own-regime + VIX-proxy
  sizing** = 0.82, **2.8× C1's account 0.29**. Stacking forex+vol-target on C1 only reaches
  0.49 — the staged-exit winner-cap is the binding drag.
- Account Sharpe is HOLD/MOON-dominated (they set the ~0.7 floor, constant across all SWING
  configs). The biggest remaining lever is the HOLD/MOON layers — next research target.

Coordinator decision flagged in `agent_coordinator_log.md` (2026-06-15): revisit the C1
deploy objective (sleeve-Sharpe vs account-compounding) before flipping live flags.

## 10. DECISION — objective = ACCOUNT COMPOUNDING; C1 REJECTED for deploy (2026-07-07)

**Resolved by user sign-off (Agent Hotel dispatch).** The deploy objective is **account
compounding / terminal wealth**, not SWING-sleeve risk-adjusted return — consistent with the
system's charter ("three-layer COMPOUNDING trading system").

**On that objective:**

| Config | sleeve Sharpe | **account Sharpe** | account CAGR | verdict |
|--------|---------------|--------------------|--------------|---------|
| A0 baseline (winners-run) | 0.67 | **0.72** | 10.3% | KEEP (live) |
| C1 (staged-exits-only) | 2.38 | **0.29** | 2.0% | **REJECTED** |
| A0 + FX own-regime + vol-target | 0.93 | **0.82** | — | research target |

- **C1 is REJECTED for live deploy.** Its high sleeve Sharpe is a variance-minimization
  artifact (winner-capping); on the honest account curve it compounds ~5× slower than baseline.
- **No code change** — committed backtester.py is already baseline (SWING_VOL_FILTER=True,
  SPY_RVOL_GATE/PCT=None); live bot has none of the experimental flags. Verified 2026-07-07.
- **Next research target = HOLD/MOON layers** (they dominate account Sharpe; SWING is not the
  binding lever). The "≥3.0 Sharpe" mission target is RETIRED as a phantom-baseline artifact
  (realistic account ceiling ≈0.82). The FX-own-regime + vol-target stack stays default-OFF,
  live-wiring still gated behind a reproducible after-close re-run.
