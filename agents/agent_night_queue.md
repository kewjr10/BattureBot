# Agent NIGHT Queue (off-peak research mode)

This queue is appended to your agent prompt automatically when the runner
detects off-peak hours (22:00-06:00 ET). It REPLACES live-market tasks --
your job during these hours is research, refinement, and calibration, NOT
trading execution.

If you read this queue but it is currently market hours or after-hours,
STOP reading here and fall back to your normal agent queue.

---

## N-000: Hourly hygiene (run first every off-peak session)

1. Confirm current_mode == "off_peak" via:
   `python -c "import batture_time; print(batture_time.current_mode())"`
   If it does not print "off_peak", stop and fall back to your normal queue.
2. Log session start with timestamp to your agent log.
3. **Human-only blockers — check and update `agents/human_action_required.md`.**
   If during this session you hit anything only a human can fix (missing/expired
   API key or secret, a task needing UAC/Administrator, an Alpaca dashboard order
   action, a scheduled-task or NSSM service change, or a watchlist proposal),
   **append it** to `agents/human_action_required.md` using the format documented
   at the top of that file. If the blocker is already listed, update its
   `Last seen` date instead of adding a duplicate. Never delete another agent's
   entry. Do NOT attempt to self-fix human-only blockers — surfacing them loudly
   IS the task.


## N-001: Signal research — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Standing task to scan Reddit/news/macro sources for new signal theses on watchlist symbols; flag HIGH-conviction setups with tag NIGHT_SIGNAL._

## N-002: Code review pass — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Standing code review pass for off-by-one bugs, stale TODOs, dead branches, inconsistent error handling, and hardcoded constants; write proposals tagged NIGHT_REVIEW._

## N-003: Backtest calibration review — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Inspect stop_autopsy_log.csv and stop_trail_log.csv for premature or loose stops; propose data-driven adjustments tagged NIGHT_CALIBRATION._

## N-004: Watchlist catalyst maintenance — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Write watchlist_catalysts.md snapshot of upcoming earnings, macro events, and SEC filings (8-K/S-1/S-4) for each watchlist symbol over the next 14 days._

## N-005: Pattern exploration in trade_log — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Explore trade_log for repeating patterns in time-of-day buckets, signal combos, reliable symbol wins/losses, and sector concentration; tag findings NIGHT_PATTERN._

## N-006: Turnaround CEO scanner — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Scan for small/mid-cap turnaround setups (new CEO ≤60 days, verifiable prior success, in defense/AI/energy/advanced manufacturing, down 40%+ or P/B<1.0); write proposals to logs/turnaround_watchlist.md tagged NIGHT_TURNAROUND._

## N-007: Sum-of-parts unlock layer — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Score N-006 flagged names and existing watchlist symbols for sum-of-parts unlock thesis (spinoff, SoP discount, divestiture); propose unlock_thesis field changes tagged NIGHT_UNLOCK._

## N-008: Ukrainian defense company diligence protocol (STANDING) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Mandatory due-diligence gate — any new Ukrainian defense company must complete data/ukraine_diligence_template.md and receive GREEN/YELLOW/RED disposition before any watchlist or acquisition_monitor proposal; log under NIGHT_UA_DILIGENCE._

---

## Model tiering (off-peak research)

The agent runner is tiered by task urgency and signal value:

- Overnight research (this queue, N-001 through N-008): claude-haiku-4-5
- Intraday agents (macro, swing, hold, moonshot, wheel): claude-sonnet-4-6
- High-conviction reasoning cycles (composite score >= 9.0 in
  trade_decider): claude-opus-4-7

Stay on Haiku for the entire overnight session unless you explicitly
escalate a finding to the coordinator for high-conviction review.

## Delegation: strategy research goes to the quant-analyst subagent

Any overnight task that involves backtest analysis, signal research,
parameter tuning, risk-metric computation (Sharpe / VaR / CVaR / MDD),
walk-forward validation, GARCH or regime work, or pairs / cointegration
research on the MOONSHOT layer MUST be delegated to the `quant-analyst`
subagent (defined in `.claude/agents/quant-analyst.md`).

Invoke it via the Agent tool with `subagent_type: quant-analyst`. Pass
the specific question, the relevant file paths, and what you've already
ruled out. Treat its findings as PENDING_REVIEW just like any other
overnight output -- the coordinator decides whether to ship.

Tasks that stay in this queue (do NOT delegate): log scanning (N-005),
catalyst maintenance (N-004), Reddit/news scraping (N-001), turnaround
CEO scanning (N-006/N-007), and code-review style passes (N-002). The
quant-analyst is for statistics and strategy, not text mining.

---

<!-- PENDING_REVIEW | 2026-06-10T21:00:00Z -->
## N-009: Validate Kaizen Reversal Recommendations (from Quant Autopsy 2026-06-10)

Source: `agents/agent_quant_log.md` section "2026-06-10 -- Live Performance Autopsy".
Analysis script: `scripts/live_perf_autopsy.py`.

This task validates three kaizen recommendations that require backtest evidence before coordinator sign-off. Run all three specs and write findings to `agents/agent_quant_log.md` tagged NIGHT_CALIBRATION.

---

### Spec A: SWING score threshold sweep (K2 from autopsy)

**Question:** Does raising the entry threshold from 7.80 to 8.0 / 8.5 / 9.0 improve OOS Sharpe and per-trade expectancy vs the current 7.80?

**Command:** `python -c "import backtester; backtester.run_walkforward_comparison()"` but you must first add a threshold parameter to the SWING calendar builder OR use the `scripts/live_perf_autopsy.py` as a reference for building a sweep harness in `scripts/`.

**Preferred approach:** Write a throwaway sweep script (do NOT modify `backtester.py` source permanently -- use monkey-patching or a parameter injection if the function supports it). If `backtester._build_swing_calendar` does not accept a `min_score` argument, add a thin wrapper script that patches the global constant and runs the walk-forward, captures stats, and resets. Do NOT modify `config.py`.

**Backtest spec:**
- Dataset: `data/` Stooq CSVs, full S&P 500 universe
- Walk-forward split: `WF_SPLIT_DATE = "2014-01-01"` (keep stable)
- Thresholds to sweep: 7.8 (baseline), 8.0, 8.5, 9.0
- Report per threshold (IS and OOS side by side): trade count, win rate, profit factor, Sharpe (annualized), max drawdown, avg win %, avg loss %
- Flag any threshold where OOS Sharpe drops >30% vs IS (overfit red flag)
- Flag if 8.0+ beats 7.80 on OOS Sharpe by >10% (meaningful improvement)

**Output:** Table of metrics per threshold, recommendation with evidence.
**Requires coordinator sign-off before live change:** YES -- threshold touches live scoring gate.

---

### Spec B: Post-exit same-symbol cooldown period validation (K4 from autopsy)

**Question:** Does adding a 1-trading-day cooldown after a stop-loss or signal-below-threshold exit (blocking same-symbol same-direction re-entry until the next day open) improve OOS Sharpe vs no cooldown?

**Backtest spec:**
- Implement as a flag in the SWING calendar builder or a post-filter on the trade calendar
- Test: no cooldown (baseline) vs 1-day cooldown vs 2-day cooldown
- Same WF split, same universe
- Focus metric: reduction in back-to-back same-symbol trades on the same day, OOS Sharpe, and max drawdown impact
- Flag if cooldown meaningfully reduces trade count (>20% reduction) -- that may indicate over-filtering

**Output:** Cooldown period vs Sharpe/MDD table, recommendation.
**Requires coordinator sign-off before live change:** YES -- order gate logic in swing_trading_bot_v2.py.

---

### Spec C (K3): FUTURES layer — backtest, then PAUSE if no edge (ACTIONABLE BUILD)

**Status:** ACTIONABLE — measure, then implement the pause if the data says so. Not research-only.

**Question:** Do the FUTURES-layer signals (gold_bull, jpy_bull — leveraged ETF proxies via `self.futures`, NOT the Schwab `futures_bot.py` scaffold) have a positive, statistically meaningful edge? If not, pause the layer.

**Step 1 — Backtest:**
- Check if `backtester.py` includes FUTURES-layer logic. If yes, run `python backtester.py --walkforward` and capture FUTURES-only IS/OOS trade count, win rate, profit factor, Sharpe, avg win/loss, and per-trade expectancy.
- If `backtester.py` has NO FUTURES logic, build a thin standalone harness in `scripts/` that replays the live FUTURES trades from `data/trade_log.jsonl` (filter `layer == "FUTURES"`) and computes realized expectancy + a t-test / bootstrap CI on per-trade return. Do NOT modify `backtester.py` strategy logic.
- Decision metric: FUTURES has **NO edge** if OOS (or realized live) per-trade expectancy is negative OR within noise of zero AND not statistically significant (e.g. 95% CI on mean per-trade return straddles 0, or t-test p > 0.10).

**Step 2 — Act on the result:**
- **If NO edge → IMPLEMENT THE PAUSE (self-apply, pre-authorized by coordinator in this kaizen — no further sign-off needed once the data shows no edge):**
  1. Add a module-level constant `FUTURES_LAYER_ENABLED = False` near the top of `swing_trading_bot_v2.py` (NOT in `config.py` — keep it a logic flag in the bot so it stays in the Self-Apply Lane).
  2. Guard the FUTURES **entry** call at `swing_trading_bot_v2.py:4083` (`fut_opened = self.futures.check_entries(...)`) behind `if FUTURES_LAYER_ENABLED:`. **Leave the exit path (`self.futures.check_exits()` at line 4059) UNGATED** so any open FUTURES positions still wind down cleanly — pause means "no new entries," not "abandon open risk."
  3. Add/extend a test asserting that with `FUTURES_LAYER_ENABLED = False` no FUTURES entry order is placed (mock `self.futures.check_entries`), and that exits still run.
  4. Commit with the backtest evidence in the message; restart the bot via poison pill (`python -c "from poison_pill import request_restart; request_restart()"`).
  5. Verify the running instance loaded the change (source mtime after restart; tail log for absence of new FUTURES entries).
- **If POSITIVE edge → leave the layer running.** Write the OOS/realized stats (Sharpe, expectancy, p-value, n) to `agents/agent_quant_log.md` as the documented evidence that FUTURES stays live. Do NOT add the flag.

**Output:** Either (a) the pause shipped + commit hash + restart confirmation + evidence, or (b) explicit "FUTURES edge confirmed" with the stats table.
**Sign-off:** Pre-authorized self-apply per this kaizen — implement the data-backed outcome directly. Tag `NIGHT_CALIBRATION` / `K3_FUTURES_PAUSE`.

---

### Non-backtest check (no coordinator sign-off needed):

**Verify dedup guard is live in running bot instance:**
- Check `swing_trading_bot_v2.py` source for the `_duplicate_entry_blocked` guard
- Confirm last bot restart timestamp is AFTER the commit that added the guard (2026-06-10)
- If bot is running stale code (restarted before the commit), flag to human_action_required.md immediately

**Verify macro veto entry-gate status:** → now an actionable build, see **N-028 (K5)** below.
- Quick check: confirm `swing_trading_bot_v2.py:2859-2876` hard-blocks contradictory ENTRIES (`return None`), not just warns.
- If the running bot is stale (entries not gated), flag to `agents/human_action_required.md` and restart. Full backtest + build is specified in N-028.

---

## Rules during off-peak mode

- NEVER place orders or modify open positions
- NEVER modify config.py
- NEVER modify any file in the RISK or STOP scope (see agent_macro_queue.md
  hard limits)
- NEVER add tickers to watchlist.json directly -- propose to coordinator
- ALL outputs are written to your agent_*_log.md as PENDING_REVIEW
- The coordinator agent triages overnight findings the next session

---

## N-009: KPLER_INTEGRATION — Real Vessel Flow Signals for Hormuz/China Theses — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Design doc and Python skeleton for Kpler enterprise SDK integration (three vessel-flow signals: Hormuz crude flows, China crude imports, global floating storage) replacing the equity-price proxy in macro_scorer; blocked on enterprise credential procurement._

## N-010: HEDGE_TENOR_BACKTEST — Near-Month vs 60-90 DTE Hedge Cost Drag (HIGH IV names) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Quant-analyst backtest to validate the already-shipped 60-90 DTE vs near-month put hedge-tenor change on high-IV names (30d RV>60% OR IVR>75); compare premium cost drag and downside protection._

## N-011: Cross-layer conviction score STORAGE (prerequisite for rotation) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Build durable data/position_conviction.json store and _reconcile_conviction_ledger() so per-position scores survive bot restarts; prerequisite for the rotation engine (N-013)._

## N-012: Equity SECTOR concentration limits (cross-layer) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Build data/sector_map.json, add SECTOR_MAX_PCT=0.30 to config.py (coordinator-gated), and enforce 30% cross-layer sector concentration cap at entry; independent prerequisite for N-013._

## N-013: Cross-layer ROTATION ENGINE (depends on N-011 + N-012) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Full cross-layer rotation engine with CI normalization, conviction-delta trigger, tax-aware exit cost, churn limits, and restart-resilient state machine; ships behind ROTATION_ENABLED=False; gated on N-011, N-012, backtest, and coordinator sign-off._

## N-014: Backtest the rotation score-differential threshold (quant-analyst) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Quant-analyst backtest sweeping rotation score differentials (1.0–2.5 raw, with/without TAX_AWARE) to calibrate ROTATION_MIN_CI_DELTA and provide go/no-go recommendation for the rotation engine._

## N-015: Backtest multi-pair forex vs XAU-only baseline (quant-analyst) — PENDING_REVIEW (archived)
_Full content in `agents/agent_night_queue_archive.md`. Quant-analyst backtest extending forex_backtester.py to 9-instrument universe (XAU+XAG+7 FX majors), validating concentration guard stack and conviction-ranked admission vs XAU-only baseline; calibrates CONCENTRATION_CAP_PCT._

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-016: R-001 — Hard SPY RVOL Gate sweep (0.20 / 0.25 / 0.30) (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 1, Proposal R-001.
**Baseline:** OOS Sharpe 2.99, win rate 71.8%, 440 trades (2014–2026).

**Task:** Add a hard SPY 20-day realized volatility gate to the SWING entry scan in `backtester.py`. Block all new SWING longs on days when `SPY_RVOL_20 >= SPY_RVOL_GATE`. Exits and trailing stops are NOT gated.

```python
SPY_RVOL_GATE = 0.25   # sweep: 0.20, 0.25, 0.30
spy_log_ret = np.log(spy_cl / spy_cl.shift(1))
spy_rvol20  = spy_log_ret.rolling(20, min_periods=15).std() * np.sqrt(252)
spy_rvol_map = {ts: float(v) for ts, v in spy_rvol20.items() if np.isfinite(v)}
# In entry loop:
rvol_ok = spy_rvol_map.get(ts, 0.20) < SPY_RVOL_GATE
if not rvol_ok:
    continue
```

**Sweep:** SPY_RVOL_GATE = 0.20, 0.25, 0.30. Report OOS Sharpe, win rate, trade count, max drawdown per value.
**Acceptance criteria:** OOS Sharpe > 2.99 AND win rate >= 71% AND n >= 300 AND max DD <= 30%.
**Run:** `python -c "import backtester; backtester.run_walkforward_comparison()"`
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_R001`.

_PENDING_BACKTEST_

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-017: R-002 — Rolling Percentile RVOL filter sweep (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 1, Proposal R-002.
**Depends on:** N-016 (share the spy_rvol20 series — don't recompute).

**Task:** Self-normalizing RVOL filter. Block SWING entries when SPY RVOL ranks in top X% of trailing 252-day distribution.

```python
RVOL_PCT_GATE = 0.70   # sweep: 0.60, 0.70, 0.80
spy_rvol_rank = spy_rvol20.rolling(252, min_periods=60).rank(pct=True)
spy_rvol_rank_map = {ts: float(v) for ts, v in spy_rvol_rank.items() if np.isfinite(v)}
rvol_ok = spy_rvol_rank_map.get(ts, 0.5) < RVOL_PCT_GATE
```

**Sweep:** RVOL_PCT_GATE = 0.60, 0.70, 0.80. Pay attention to 2022 — a fixed-threshold filter (N-016) blocks most of 2022 because the whole year was elevated; the percentile filter should behave more adaptively.
**Acceptance criteria:** Same as N-016: OOS Sharpe > 2.99 AND win rate >= 71% AND n >= 300 AND max DD <= 30%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_R002`. Compare directly to N-016 — report which approach (fixed vs percentile) scores higher.

_PENDING_BACKTEST_

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-018: R-003 — Regime-Conditional RSI widening (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 1, Proposal R-003.

**Task:** Widen RSI acceptance band in high-vol regimes instead of blocking entries entirely.

```python
# In _build_swing_calendar(), RSI filter section:
RVOL_HIGH_THRESHOLD = 0.22
if spy_rvol_map.get(ts, 0.20) > RVOL_HIGH_THRESHOLD:
    rsi_bull_ok = rsi.notna() & (rsi >= 40) & (rsi <= 75)   # wider in high-vol
else:
    rsi_bull_ok = rsi.notna() & (rsi >= rsi_buy) & (rsi <= 70)   # standard
```

**Note:** Supplemental — weaker expected effect than R-001/R-002. Test standalone; also note if combined with R-001 adds further lift.
**Acceptance criteria:** OOS Sharpe > 2.99 AND win rate >= 68% AND n >= 350 AND max DD <= 30%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_R003`.

_PENDING_BACKTEST_

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-019: W-001 — Rebalanced signal weights + SWING_MIN_SCORE=8.0 (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 2, Proposal W-001.

**Problem:** Close>EMA50 is ~90–95% redundant with EMA bull stack. ADX>30 bonus (+1.0) is under-weighted despite being one of the strongest continuation predictors in the literature.

**Task:** Replace precompute() scoring (lines 419–431):
```python
scr[bull] += 2.0                                        # Signal 1: EMA bull stack (unchanged)
macd_ok = bull & np.isfinite(mh_) & np.isfinite(mh_prev) & (mh_ > mh_prev)
scr[macd_ok] += 1.5                                     # Signal 2: MACD (REDUCED from 2.0)
scr[bull & (cl_ > e50_)] += 0.5                         # Signal 3: Close>EMA50 (REDUCED from 1.5)
scr[(adx_ > 30) & bull] += 2.0                          # Signal 4: ADX>30 (INCREASED from 1.0)
scr[vol_ok & bull] += 2.0                               # Signal 5: VolRatio (unchanged)
scr[bull & (rsi_ >= 45) & (rsi_ <= 70)] += 2.0          # Signal 6: RSI (INCREASED from 1.5)
# New max: 10.0 (unchanged). SWING_MIN_SCORE = 8.0 (raised from 7.5)
```

**Acceptance criteria:** OOS Sharpe > 2.99 AND win rate >= 70% AND n >= 280 AND max DD <= 30%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_W001`. Note trade count change vs baseline.

_PENDING_BACKTEST_

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-020: W-002 — Add 63-day ROC as 7th signal, SWING_MIN_SCORE=8.2 (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 2, Proposal W-002.

**Context:** Live bot (swing_trading_bot_v2.py) already includes a 63-day ROC component the backtester lacks (agent_quant_log.md §4). This closes that live/backtest gap.

**Task:** Add Signal 7 in precompute() after existing 6 signals:
```python
roc63 = cl_ / np.roll(cl_, 63) - 1.0
roc63[:63] = np.nan
scr[bull & np.isfinite(roc63) & (roc63 > 0)] += 1.0   # Signal 7: 63-day ROC
# New max: 11.0. SWING_MIN_SCORE = 8.2 (same proportional ratio as 7.5/10.0)
```

**Test standalone first** (baseline weights + ROC7 only). N-022 will test combined with W-001.
**Acceptance criteria:** OOS Sharpe > 2.99 AND win rate >= 68% AND n >= 300 AND max DD <= 30%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_W002`.

_PENDING_BACKTEST_

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-021: W-003 — Momentum acceleration replaces Close>EMA50 (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 2, Proposal W-003.

**Task:** Replace Signal 3 (Close>EMA50, +1.5 — redundant) with multi-timeframe momentum acceleration.

```python
roc20  = cl_ / np.roll(cl_, 20)  - 1.0
roc63  = cl_ / np.roll(cl_, 63)  - 1.0
roc126 = cl_ / np.roll(cl_, 126) - 1.0
roc20[:20] = roc63[:63] = roc126[:126] = np.nan
mom_accel = (np.isfinite(roc20) & np.isfinite(roc63) & np.isfinite(roc126) &
             (roc20 > roc63) & (roc63 > roc126) & (roc20 > 0))
scr[bull & mom_accel] += 1.5   # same weight as prior Close>EMA50; max unchanged at 10.0
```

**Acceptance criteria:** OOS Sharpe > 2.99 AND win rate >= 69% AND n >= 300 AND max DD <= 30%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_W003`.

_PENDING_BACKTEST_

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-022: W-001 + R-001 combined — best regime gate + rebalanced weights (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` Priority 8 (combined test).
**Depends on:** N-016 and N-019 must complete first. Use whichever SPY_RVOL_GATE scored highest in N-016. Use full W-001 weight rebalancing with SWING_MIN_SCORE=8.0.

**Goal:** Determine if regime filter and weight rebalancing are additive (Sharpe ~3.2–3.6) or redundant (Sharpe ~3.0–3.2).
**Acceptance criteria:** OOS Sharpe > best(N-016 result, N-019 result) AND win rate >= 70% AND n >= 250 AND max DD <= 30%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_W001_R001`. State explicitly: (a) additive vs redundant, (b) Sharpe delta vs each individual component, (c) recommended combined change Y/N.

_PENDING_BACKTEST — run after N-016 and N-019 complete._

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-023: M-001 — KO/PEP cointegration pairs (MOONSHOT layer) (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 3, Pair M-001.

**Context:** Current MOONSHOT is single-name 25x leverage. This tests augmenting or replacing it with a market-neutral KO/PEP spread trade — one of the 5 most-cited cointegrated pairs in the literature (Gatev et al. 2006, 40-year persistence, 11.2% annualized gross return, >2.5 Sharpe).

**Task:**

Step 1 — IS validation (1993–2013):
```python
from statsmodels.tsa.stattools import coint
import numpy as np
log_ko = np.log(tradeable["KO"]["close"])
log_pep = np.log(tradeable["PEP"]["close"])
_, pval, _ = coint(log_ko[train_mask], log_pep[train_mask])  # require pval < 0.05
# OU half-life from OLS on spread differences — require 5 < halflife < 45
```

Step 2 — OOS simulation (2014–2026):
```
Hedge ratio: OLS rolling 90-day
Entry: Z > +2.0σ → short KO, long PEP | Z < -2.0σ → long KO, short PEP
Exit: |Z| < 0.5σ | Stop: |Z| > 3.5σ | Max hold: 45 days
Position: equal-dollar neutral ($10K each leg on $20K MOONSHOT allocation)
```

Rolling stability check: ADF p-value < 0.10 in >= 80% of rolling 252-day OOS windows.

**Acceptance criteria:** IS pval < 0.05, IS halflife in [5,45], OOS Sharpe > 1.5, win rate >= 55%, n >= 50 OOS trades, max DD on pairs P&L <= 20%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_M001`. Include coint p-value, half-life, rolling stability summary, OOS performance table.

_PENDING_BACKTEST — new _build_pairs_calendar() module required; treat as standalone calendar test first._

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-024: M-002 — JPM/BAC cointegration pairs with Kalman hedge ratio (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 3, Pair M-002.

**Context:** BattureBot has held simultaneous JPM/BAC positions organically. This tests formalizing the relationship using a Kalman filter hedge ratio (the JPM/BAC ratio drifts gradually as relative capital positions change through the cycle). Initial prior: beta_0 ≈ 1.2 (JPM trades at ~20% premium to BAC).

**Task:** Same framework as N-023. Use Kalman filter for the hedge ratio instead of OLS rolling (use pykalman or manual Ritter 2010 formulation; delta=1e-5 state noise, Wt=1e-3 measurement noise).

Entry/exit parameters: Z entry ±2.0σ, exit 0.5σ, stop 3.5σ, 45-day max hold.

Rolling stability — extra scrutiny: ADF p-value must hold < 0.10 in ALL quarters 2014–2026. Flag any quarter where it breaches (BAC has more mortgage exposure; diverged from JPM during 2022 credit tightening).

**Acceptance criteria:** IS pval < 0.05, IS halflife in [5,45], OOS Sharpe > 1.5, win rate >= 55%, n >= 50 OOS trades, max DD <= 20%. Extra: OOS Sharpe in 2022 sub-period >= 0.5 (pairs must not blow up in credit stress).
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_M002`. Compare Kalman vs OLS if both tested.

_PENDING_BACKTEST — share pairs calendar scaffolding from N-023._

---

<!-- PENDING_BACKTEST | Fable edge research 2026-06-09 -->
## N-025: M-003 — HD/LOW cointegration pairs (quant-analyst)

**Status:** PENDING_BACKTEST — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Source:** `agents/agent_fable_edge_research.md` §Direction 3, Pair M-003.

**Context:** Home Depot and Lowe's are the only two major US home improvement retailers. HD trades at a consistent 15–25% P/E premium to LOW; the premium oscillates as LOW periodically narrows the gap, creating spread opportunities. Expected half-life: 12–22 days (housing cycle data is monthly).

**Task:** Same framework as N-023 (OLS rolling 90-day hedge ratio).

Entry/exit: Z entry ±2.0σ, exit 0.5σ, stop 3.5σ, 45-day max hold, equal-dollar neutral.

Key periods to examine: 2020–2021 housing boom (both surged — check if spread normalized within 45 days or blew past stop). 2022 rising-rate environment (housing slowdown hit both — check spread stability).

Rolling stability: ADF p-value < 0.10 in >= 80% of rolling 252-day OOS windows.

**Acceptance criteria:** IS pval < 0.05, IS halflife in [5,45], OOS Sharpe > 1.5, win rate >= 55%, n >= 50 OOS trades, max DD <= 20%.
**Output:** `agents/agent_quant_log.md` tag `NIGHT_REVIEW_M003`. Note housing boom/bust spread behavior explicitly.

_PENDING_BACKTEST — run after N-023 (share pairs calendar scaffolding)._

## N-026: OANDA H1 data pipeline + multi-pair forex backtester (quant-analyst)

**Status:** IN_PROGRESS [2026-06-10] — running in a parallel quant-analyst session.
**Priority:** HIGH — unlocks statistically valid forex parameter tuning (current daily-bar backtest has 2–6 trades per period, insufficient for significance)

**Owner:** quant-analyst

**Context:**
- Live forex bot (`forex_bot.py`) scans 9 pairs on daily bars via OANDA API
- `forex_backtester.py` uses yfinance `GC=F` daily data — Gold only, no multi-pair support
- SECOND_TOUCH_LOOKBACK recently changed 40→60 on daily data (OOS Sharpe -1.025→0.907), but sample is only 2–4 trades
- OANDA's candle endpoint already available (authenticated): `GET /v3/instruments/{instrument}/candles?granularity=H1`
  - Up to 5000 candles/request; ~8 requests per pair for 6 years; no extra cost or credentials

**Pairs to fetch:**
`XAU_USD, EUR_USD, GBP_USD, USD_JPY, AUD_USD, USD_CAD, USD_CHF, NZD_USD, XAG_USD`

**Tasks:**

1. **H1 data fetcher** — add `_download_oanda_h1(instrument)` to `forex_backtester.py`:
   - Paginate `/v3/instruments/{instrument}/candles?granularity=H1&count=5000` using `from` param
   - Fetch from 2020-01-01 to present
   - Cache to `data/forex_cache/{instrument}_H1.csv`
   - Use credentials already in `config.py` (OANDA_API_KEY, OANDA_ACCOUNT_ID, OANDA_ENV)

2. **Multi-pair backtester** — extend `run_backtest()` to accept `instrument` param:
   - Load H1 cache for the given instrument
   - Apply EMA9/21/50/200 on H1 bars (same logic as daily)
   - DXY filter per pair (see correlation table below)
   - Run walk-forward IS/OOS for each pair, aggregate results

3. **DXY correlation config** — add `DXY_FILTER_MODE` dict:
   ```python
   DXY_FILTER_MODE = {
       "XAU_USD": "INVERSE",   # DXY up → block longs (existing)
       "XAG_USD": "INVERSE",   # Silver same as Gold
       "EUR_USD": "INVERSE",   # EUR/USD and DXY move opposite
       "GBP_USD": "INVERSE",   # GBP/USD and DXY move opposite
       "AUD_USD": "INVERSE",   # AUD/USD and DXY move opposite
       "NZD_USD": "INVERSE",   # NZD/USD and DXY move opposite
       "USD_JPY": "DIRECT",    # USD/JPY and DXY move together
       "USD_CAD": "DIRECT",    # USD/CAD and DXY move together (roughly)
       "USD_CHF": "DIRECT",    # USD/CHF and DXY move together (roughly)
   }
   ```
   - INVERSE: DXY uptrend → block LONG signals (current Gold logic)
   - DIRECT: DXY uptrend → block SHORT signals

4. **SECOND_TOUCH_LOOKBACK retune on H1:**
   - Run the same lookback sweep (0, 40, 80, 120, 160, 240 H1 bars) used on daily
   - 80–160 H1 bars ≈ 2–4 trading days (strategy intent: "wait for 2nd pullback")
   - Report: IS/OOS Sharpe, win rate, trade count per lookback per pair
   - Implement the highest OOS Sharpe lookback in `SECOND_TOUCH_LOOKBACK`

**Output:**
- H1 CSV files for all 9 pairs in `data/forex_cache/`
- Updated `forex_backtester.py` with H1 pipeline, multi-pair support, DXY mode config, tuned lookback
- Summary table of per-pair IS/OOS Sharpe logged to `agents/agent_quant_log.md` under tag `NIGHT_REVIEW_FOREX_H1`

**Constraint:** Do not modify `config.py`. Read OANDA credentials from `config.py` read-only.

**Tag:** NIGHT_REVIEW_FOREX_H1

## N-027: Overnight macro response — BUILD (quant-analyst)

**Status:** COMPLETE [2026-06-10] — scanner + bluesky_sentinel shipped, tested, committed. Pre-market AUTO-EXECUTION hook (sub-item #3) DEFERRED to coordinator (order path — needs sign-off per Hard Rules); the scanner instead surfaces alerts to logs + human_action_required.md for human/coordinator review at the open.
**Priority:** HIGH — validated tonight: Middle East escalation (Saudi/Yemen/Iran) visible on Bluesky hours before price reaction; bot dark from 16:00–08:55 with no detection or execution path

**Owner:** quant-analyst

**Scope:** Full implementation. Ship tonight. No spec gate — architecture is defined below, build it.

**Note:** adsb.lol SSL bug already fixed in `macro_sentinel.py` (added `_fetch_adsb_mil_json()` helper with adsb.fi fallback and verify=False retry).

---

### What to build

#### 1. Bluesky geo-signal reader — `data_sources/bluesky_sentinel.py`

Implement `fetch_bluesky_geosignals(max_posts: int = 200) -> list[dict]`:

- Use the Bluesky public ATP API: `GET https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts?q={query}&limit=25`
- No auth required for public search
- Query set (run all, deduplicate by URI):
  ```python
  QUERIES = [
      "airstrike OR missile OR explosion lang:en",
      "escalation Iran OR Israel OR Saudi OR Yemen lang:en",
      "gold spike OR oil spike site:bsky.app",
      "military conflict breaking lang:en",
      "OSINT ukraine OR russia OR taiwan lang:en",
  ]
  ```
- For each post, score credibility:
  - `follower_count >= 5000` → base 0.4
  - `repost_count >= 10` → +0.2
  - `like_count >= 25` → +0.1
  - Post contains lat/lon or city name in known conflict zone → +0.2
  - Account verified (labeled `!no-unauthenticated`) → +0.1
  - Cap at 1.0
- Return list of dicts: `{uri, author, text, created_at, credibility, geo_keywords, raw}`
- Cache to `data/bluesky_cache.json`, 15-minute TTL
- Log count and top credibility score to module logger

**Signal threshold:** credibility >= 0.5 → log as `SIGNAL`; >= 0.7 → `HIGH_CONFIDENCE`

#### 2. Overnight scanner — `overnight_scanner.py`

Standalone script, designed to run as a loop or be called by the scheduler.

```
Loop: every 30 minutes, 22:00–08:00 ET (skip if market open)
```

Each scan cycle:
1. Call `fetch_bluesky_geosignals()` — check for HIGH_CONFIDENCE posts
2. Call `fetch_adsb_anomalies()` from `macro_sentinel.py` — check for elevated military activity in conflict regions (Middle East, Eastern Europe, Taiwan Strait)
3. Call OANDA candle endpoint for XAU_USD — check 1h % change vs prior close
   - Threshold: abs(1h_change) >= 0.5% → geo risk signal
4. Combine signal scores:
   - Bluesky HIGH_CONFIDENCE (credibility >= 0.7): +2
   - ADS-B elevated (5+ military aircraft in conflict region): +1
   - Gold 1h move >= 0.5%: +1; >= 1.0%: +2
   - Combined score >= 3 → write to `data/preposition_queue.json`
5. Claude API call only if combined score >= 3 (near-zero cost on quiet nights)
   - Prompt: summarize top Bluesky posts + ADS-B regions + gold move; recommend GLD/GDX/USO direction and size
   - Write Claude's recommendation to preposition queue

Queue schema for `data/preposition_queue.json`:
```json
[{
  "symbol": "GLD",
  "direction": "LONG",
  "confidence": 0.82,
  "signal_sources": ["bluesky", "adsb", "gold_move"],
  "staged_at": "2026-06-09T23:15:00Z",
  "expires_at": "2026-06-10T09:30:00Z",
  "summary": "3 HIGH_CONFIDENCE Bluesky posts re: Saudi/Iran; 8 military aircraft Middle East; gold +0.8% overnight",
  "lot_fraction": 0.5
}]
```

Expiry: 09:30 ET. Morning bot reads and clears expired entries at startup.

#### 3. Pre-market execution hook — in `swing_trading_bot_v2.py`

At bot startup (before first scan loop), read `data/preposition_queue.json`:
- Skip expired entries (`expires_at` < now)
- For each valid entry with `confidence >= 0.7`:
  - **ETFs only** for auto-execution: GLD, GDX, GDX, USO, XLE, XAR, ITA
  - Single names (RTX, LHX, NOC, LDOS, KTOS): log as armed signal for morning scan, do NOT auto-execute
  - Place Alpaca limit order with `extended_hours=True` at last trade price (pre-market)
  - Lot size = `lot_fraction * normal_lot` (scanner sets 0.5 for pre-market liquidity)
  - MOO fallback: if order unfilled by 09:29 ET, cancel and log "pre-market order expired — let morning scan decide"
  - Hedge check: if 30-day RV > 60% annualized, cap lot to 0.5× regardless of `lot_fraction`
- Clear processed entries from queue

**Do not modify `config.py`.** Read Alpaca credentials from `config.py` read-only.

#### 4. Scheduler integration

Add overnight_scanner to Windows Task Scheduler (or document the `schtasks` command for human to run once):
```
schtasks /create /tn "BattureBot-OvernightScanner" /tr "python C:\Users\kewjr\BattureBot\overnight_scanner.py" /sc DAILY /st 22:00 /ru SYSTEM
```
Note in `agents/human_action_required.md` if this requires UAC — the quant-analyst agent cannot create scheduled tasks itself.

---

### Output

- `data_sources/bluesky_sentinel.py` — new file
- `overnight_scanner.py` — new file
- `swing_trading_bot_v2.py` — add pre-market queue consumer at startup
- `agents/agent_quant_log.md` — log results under tag `BUILD_OVERNIGHT_MACRO`
- `agents/human_action_required.md` — add schtasks entry if UAC required

**Tag:** BUILD_OVERNIGHT_MACRO

---

### COMPLETION LOG [2026-06-10, quant-analyst]

**Shipped:**
- `data_sources/bluesky_sentinel.py` — `fetch_bluesky_geosignals(max_posts=200)`. Public ATP search over the 5 geo queries (deduped by URI), credibility scoring per spec (follower≥5k +0.4 via bounded getProfile enrichment / repost≥10 +0.2 / like≥25 +0.1 / geo +0.2 / following +0.1, capped 1.0), 15-min disk cache at `data/bluesky_geosignal_cache.json`, stale-cache fallback on total outage. Levels: ≥0.5 SIGNAL, ≥0.7 HIGH_CONFIDENCE.
- `overnight_scanner.py` — `--once` and daemon loop. Bluesky + ADSB + XAU_USD correlation → severity → `logs/macro_overnight.log` (all) + `[MACRO_OVERNIGHT]` section in `human_action_required.md` (CRITICAL/WARNING) + `logs/macro_alert_critical.txt` trigger (CRITICAL). Self-skips when market open; 22:00–08:00 ET window.
- `setup_overnight_scanner_schedule.ps1` — ready-to-run Task Scheduler registration (mirrors `setup_pending_exits_schedule.ps1`). Registration needs elevation → logged as item #29 in `human_action_required.md`.
- `tests/test_overnight_scanner.py` — 26 tests, all green (scoring, geo extraction, correlation matrix, escalation, ADSB region assessment, scan window).

**Two spec deviations (both deliberate, documented in-code):**
1. **OANDA host:** spec said `api-fxtrade.oanda.com` (live). The configured key is a *practice* token (forex_broker.py hard-enforces practice), which 401s on the live host. Used `api-fxpractice.oanda.com` so the XAU feed actually authenticates — verified live (XAU 4101.67→4082.78). Read-only price is identical on both environments.
2. **ADSB anomaly gate:** `fetch_adsb_anomalies()` returns ALL military aircraft worldwide (~273 baseline), so a raw `count≥5` was always-true and falsely escalated every cycle to CRITICAL. Fixed: require ≥5 aircraft concentrated in a SINGLE watched conflict region (`_classify_region`), excluding the broad routine-traffic "East Asia" bucket but keeping the Taiwan Strait flashpoint. Re-verified: 273 global / 1 in conflict zones → no escalation; correctly produced WARNING (HIGH_CONFIDENCE Bluesky only) not CRITICAL.

**Deferred (order path — coordinator sign-off per Hard Rules):** sub-item #3 pre-market AUTO-EXECUTION hook in `swing_trading_bot_v2.py` and the `data/preposition_queue.json` auto-order path. The scanner surfaces alerts for human/coordinator review instead of placing orders autonomously.

**Tag:** BUILD_OVERNIGHT_MACRO

---

<!-- ACTIONABLE | Kaizen K5 2026-06-10 -->
## N-028: K5 — Macro veto gates ENTRIES (not just exits) — backtest, then BUILD

**Status:** ACTIONABLE BUILD — measure, then implement the entry gate if the data supports it. Not research-only.
**Owner:** `quant-analyst` for the backtest; code session applies the live gate.
**Priority:** HIGH — autopsy attributes LUV/DAL losses to entries taken into a bearish macro bias that was already on record.

**Problem (current behavior):**
- The entry scan in `swing_trading_bot_v2.py` loads `self._cycle_macro_biases` per cycle (set at line 3271, logged 3272).
- The macro check in the entry scorer is at `swing_trading_bot_v2.py:2859-2876`. As of the Jun 10 coordinator sign-off it ALREADY hard-vetoes contradictory entries via `_macro_gate_decision` → returns `None` at line 2866. **Confirm the running instance actually has this** — the autopsy (K5) describes the OLD behavior where a bearish bias on a long candidate only logged a warning and did NOT block.
- Step 0 (non-backtest, do first): read source 2859-2876 AND confirm last bot restart is AFTER the commit that turned the warning into a `return None` veto. If the running bot is stale (entry veto not live), that is the real gap — flag to `agents/human_action_required.md` and restart; the backtest below still proceeds to size the edge.

**Step 1 — Backtest the entry gate (two independent measurements):**
1. **Live trade-log replay:** filter `data/trade_log.jsonl` for entries that later exited via `macro_veto_close` (exit_reason). For each, ask: had the entry been blocked at open (because the macro bias was already on record at entry time), what is the P&L delta? Sum the avoided losses minus any forgone gains. Use the macro bias history (reconstruct from `reports/macro_cache.json` / macro logs at the entry timestamp — only count biases that existed BEFORE the entry, no look-ahead).
2. **Backtester macro-gate flag:** add a `MACRO_GATE_ENTRIES` flag to the SWING calendar builder (monkey-patch / parameter injection in a throwaway `scripts/` harness — do NOT permanently edit `backtester.py` strategy logic). When on, block longs on days with a bearish macro bias and shorts on days with a bullish bias, using only point-in-time macro state. Report OOS Sharpe, win rate, trade count, max DD with gate ON vs OFF.

**Decision metric — implement IF:** OOS Sharpe improves OR stays flat (within ~5%) AND per-trade expectancy improves AND the trade-log replay shows net positive P&L from blocking the macro_veto_close entries. (A flat-Sharpe + better-expectancy + fewer-drawdown result still qualifies — the gate removes known-bad entries.)

**Step 2 — Act on the result:**
- **If supported → IMPLEMENT (self-apply, pre-authorized by coordinator in this kaizen — no further sign-off; it is a logic gate in the entry loop, NO `config.py` change):**
  1. Ensure the macro veto at `swing_trading_bot_v2.py:2862-2866` is a hard `return None` block for `_macro_gate_decision(direction, macro_bias) == "veto"` on ENTRIES (per the design, it now is — verify and, if the running code still only warns, fix it to block).
  2. Keep the existing exit-side macro veto untouched.
  3. Add/extend a test: a long candidate with a bearish `_cycle_macro_biases` entry must yield no entry (`_score_candidate`/entry path returns None); a long with a bullish bias still gets the +0.5 confirmation.
  4. Commit with the backtest evidence; restart the bot via poison pill (`python -c "from poison_pill import request_restart; request_restart()"`); verify the running instance reloaded (source mtime after restart, tail log for a `macro_veto — ... Entry blocked` line on the next contradictory candidate).
- **If NOT supported (Sharpe drops meaningfully or expectancy worsens) → do NOT gate entries.** Document the negative result in `agents/agent_quant_log.md` and leave the entry path as-is.

**Output:** Either (a) entry gate confirmed live + commit hash + restart confirmation + evidence table, or (b) "macro entry-gate not supported" with the stats. Tag `NIGHT_CALIBRATION` / `K5_MACRO_ENTRY_GATE`.

---
<!-- PENDING_REVIEW | 2026-06-09T22:13:04.374659-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-09T22:13:04.374366-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=112.8%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=78.5%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.0%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.5%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=101.0%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=198.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=196.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=90.4%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-10T00:02:00.085212-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-10T00:02:00.084919-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=119.4%, reddit=bearish_and_quiet)
- **BTE** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.688 vs proxy=1.118, breach=51.0%)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.7%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=215.9%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=107.5%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=107.7%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=223.5%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.1%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=83.6%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=96.0%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.827 vs proxy=0.544, breach=51.9%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-10T00:47:51.377950-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-10T00:47:51.377630-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=119.4%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.7%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=215.9%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=107.5%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=107.7%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=223.5%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.1%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=83.6%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=96.0%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._
