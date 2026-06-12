# Agent NIGHT Queue (off-peak research mode)

This queue is appended to your agent prompt automatically when the runner
detects off-peak hours (22:00-06:00 ET). It REPLACES live-market tasks --
your job during these hours is research, refinement, and calibration, NOT
trading execution.

If you read this queue but it is currently market hours or after-hours,
STOP reading here and fall back to your normal agent queue.

---

## API budget discipline (STANDING — read before every session)

**Weekly ceiling: $30 USD.** This is the total Anthropic API budget across ALL overnight sessions for the week. The live trade loop is `CLAUDE_INVOCATION_MODE="disabled"` and costs zero — this budget is for research agents only.

**Per-session hard cap: $6 USD.** If you cannot complete your task within $6 of API spend, stop, write your partial findings to `agents/agent_quant_log.md`, and note what remains. Do NOT blow through the session cap in one long run.

**Model discipline:**
- Night research queue tasks: `claude-haiku-4-5` unless the task explicitly requires reasoning depth (e.g. walk-forward analysis, GARCH)
- Quant-analyst subagent (strategy/backtest): `claude-sonnet-4-6`
- High-conviction coordinator escalations only: `claude-opus-4-6`
- Daytime code sessions spawned by Dispatch: **PROHIBITED** — these burned $26 in one day. No agentic debugging sessions during market hours.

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

   **⚠️ COORDINATOR CORRECTION 2026-06-10 — framing fix:**
   DXY filter research must be framed around **sudden geopolitical shocks** (military strikes, conflict escalation — today's gold catalyst was the Iran bombing, NOT Russia tank reserve changes). During rapid military escalation, gold surges on flight-to-safety while DXY can simultaneously spike as investors exit risk assets into USD. In this regime the inverse correlation breaks: both XAU and DXY rise together, and the INVERSE DXY filter would incorrectly block the highest-conviction gold long.

   **Required: task 3b — geopolitical shock override** for XAU_USD and XAG_USD:
   - When `macro_sentinel.run_scan()` returns any geopolitical event scoring ≥ 6.0 (FIRMS HIGH or GDELT regional crisis), set `shock_override=True` for XAU_USD and XAG_USD for that scan cycle only.
   - `shock_override=True` → suspend INVERSE DXY block for those two pairs only. All other pairs unaffected.
   - **Backtest validation:** run XAU_USD over known sudden-shock periods (2022-02-24 Russia invasion, 2019-09-14 Abqaiq drone strike, 2020-01-03 Soleimani strike). Confirm DXY filter blocked the gold long without override; confirm override restores it. Log DXY vs XAU_USD 48h correlation for each event — must show decoupling (correlation collapses or inverts).
   - Slow structural signals (tank reserve levels, sanction status, treaty changes) do NOT trigger the shock override. Override applies only to discrete acute high-confidence events.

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

---
<!-- PENDING_REVIEW | 2026-06-10T22:26:19.253700-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-10T22:26:19.253054-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=102.4%, reddit=bearish_and_quiet)
- **BTE** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.750 vs proxy=1.086, breach=61.2%)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=76.6%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.250 vs proxy=1.390, breach=133.7%)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=191.6%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=86.1%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.4%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=182.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=182.9%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.7%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=94.8%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.902 vs proxy=0.562, breach=60.7%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-10T22:27:54.173393-04:00 -->
## Bluesky Credibility Discovery
Generated: 2026-06-10T22:27:54.172850-04:00

_All entries are PENDING_REVIEW. Coordinator must evaluate before any handle is added to signal feeds._

### Follow-Graph (one hop) — 1 new candidate(s)
- `anneapplebaum.wsocial.eu` (follows `keachhagey.bsky.social`)

To grant credibility: edit `data/bluesky_credible_accounts.json` and change `status` from `PENDING_REVIEW` to `credible`.  Coordinator approval required.

<!-- BUILD | Kaizen K_CHURN_GUARD 2026-06-10 -->
## N-029: Churn guard — same-day round-trips above threshold — BUILD

**Kaizen-ID:** `K_CHURN_GUARD`  **Category:** monitoring  **Auto-implement:** False

**Status:** BUILD — autonomous Kaizen hypothesis. NO `config.py`, NO orders.
**Owner:** `quant-analyst`
**Priority:** P1 — CRITICAL

**Trigger:** churn_rate = 90.8% (> 5% — same-day / <4h round-trips).
After the dedup fix this should be 0%. A non-zero churn rate means the duplicate-entry
guard is either missing or not loaded in the running bot.

**Spec:**
1. Verify `_duplicate_entry_blocked` is present in `swing_trading_bot_v2.py` (grep for the
   dedup guard). If MISSING — file a bug to `agents/human_action_required.md` and the
   coordinator queue; do not self-patch order paths.
2. If PRESENT — confirm the running instance was restarted AFTER the dedup-guard commit
   (source mtime vs bot process start). If stale, restart via poison pill and re-verify.
3. Log "dedup active, investigating churn source" with the offending symbols/dates pulled
   from `data/trade_log.jsonl` (records where entry_date == exit_date).

**Output:** root cause + either a filed bug or a stale-instance restart confirmation.

**Tag:** NIGHT_REVIEW_CHURN_GUARD

---

<!-- BUILD | Kaizen K_SIZING_REDUCTION 2026-06-10 -->
## N-030: Reduce position size (profit factor < 0.8) — BUILD

**Kaizen-ID:** `K_SIZING_REDUCTION`  **Category:** sizing  **Auto-implement:** False

**Status:** BUILD — autonomous Kaizen hypothesis. NO `config.py`, NO orders.
**Owner:** `quant-analyst`
**Priority:** P2 — HIGH

**Trigger:** profit factor = 0.15 (< 0.8). Gross losses
exceed gross wins — losers are too large relative to winners.

**Spec:** Backtest position size at 75% and 50% of current; implement the highest OOS Sharpe.
**Touches sizing in config.py — coordinator sign-off REQUIRED; this item only queues the
research, it is never auto-applied.**

**Tag:** NIGHT_KAIZEN_SIZING

---

<!-- BUILD | Kaizen K_NEW_SIGNAL_RESEARCH 2026-06-10 -->
## N-031: Research one new signal candidate (standing) — BUILD

**Kaizen-ID:** `K_NEW_SIGNAL_RESEARCH`  **Category:** research  **Auto-implement:** False

**Status:** BUILD — autonomous Kaizen hypothesis. NO `config.py`, NO orders.
**Owner:** `quant-analyst`
**Priority:** P3 — MEDIUM (standing research)

**Standing task:** research one new signal candidate from the academic
literature (SSRN / CFA Research Foundation). Rotate focus across: overnight gap-fill rate,
earnings-revision momentum, institutional-accumulation proxy.

**Spec:** propose the candidate signal, its data source, the backtest design to validate it,
and the expected OOS effect on Sharpe. **Research only — needs quant-analyst review; never
auto-applied.** Regenerated on a 14-day cadence.

**Tag:** NIGHT_KAIZEN_SIGNAL_RESEARCH

---

---
<!-- PENDING_REVIEW | 2026-06-10T22:27:59.244221-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-10T22:27:59.243137-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Why Apple\u2019s WWDC and Siri AI hype left investors sad

https://www.europesays.com/people/108861/
  - 

#SOUN #AAPL #AMZN #CMG #CRM #LPSN #STLA #LCID #44fdcdcf-8228-4033-9ea7-2e529ed0dc35 #investing #Te
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - 2/ Additionally, expect much of the smaller IP work to move to contracts and 3rd party exclusives. I
  - 

#META #MSFT #96eefedf-8bb3-4bdb-8df7-7f24a085d468 #investing #Technology #and #Telecom

Origin | I
- **NVDA**  10 post(s)
  - \U0001f916 NVDA RSI 35, below MA50, MACD bearish \u2014 yet holding. $330 PT, Blackwell demand stron
  - \u63a8\u5968\uff1a**SIVR\u3001CEG\u3001MP**
\u53c2\u8003\uff1a**NVDA** \u306f200\u30c9\u30eb\u3092\u
- **GOOGL**  9 post(s)
  - 

#AVGO #META #MSFT #GOOGL #AAPL #TSLA #AMZN #TSM #NVDA #MU #GOOG

Origin | Interest | Match
  - House trading activity (last 30 days):

Top buys: $T ($41K), $PH ($24K), $HD ($16K), $MEDP ($16K), $
- **AMZN**  10 post(s)
  - Forget the Headlines. This Is Where Bezos Is Actually Putting His Money.

https://www.europesays.com
  - 

#SOUN #AAPL #AMZN #CMG #CRM #LPSN #STLA #LCID #44fdcdcf-8228-4033-9ea7-2e529ed0dc35 #investing #Te
- **META**  10 post(s)
  - It's always deeply strange peering into this kind of meta discourse as someone who's never terribly 
  - Want to do those of us who left the Meta cesspool a favor and share some gems?
- **TSLA**  10 post(s)
  - "Jamie, put us down for another $65B in AI data center financing. Let me know of any other hot deals
  - Jamie, put me down for another $65B in data center financing...

$TSLA $SPCX $JPM $MS
- **JPM**  10 post(s)
  - JPMorgan CEO Crypto Regulation Stance , Jamie Dimon Says If It Walks Like a Bank, Regulate It Like O
  - "Jamie, put us down for another $65B in AI data center financing. Let me know of any other hot deals
- **GS**  10 post(s)
  - In total, Oregonians who were harmed by GS Labs\u2019s testing practices will receive $142,957 in re
  - We just secured a $4.87 million settlement with GS Labs for overcharging patients, unlawfully chargi

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-10T23:01:12.830337-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-10T23:01:12.830048-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=102.4%, reddit=bearish_and_quiet)
- **AMDL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=208.7%, reddit=bearish_and_quiet)
- **BRCC** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.953 vs proxy=2.479, breach=59.5%)
- **BTE** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.750 vs proxy=1.086, breach=61.2%)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=76.6%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.250 vs proxy=1.390, breach=133.7%)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=191.6%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=86.1%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.4%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=182.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=182.9%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.7%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=94.8%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.902 vs proxy=0.562, breach=60.7%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-10T23:02:17.537067-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-10T23:02:17.536454-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Why Apple\u2019s WWDC and Siri AI hype left investors sad

https://www.europesays.com/people/108861/
  - 

#SOUN #AAPL #AMZN #CMG #CRM #LPSN #STLA #LCID #44fdcdcf-8228-4033-9ea7-2e529ed0dc35 #investing #Te
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - 2/ Additionally, expect much of the smaller IP work to move to contracts and 3rd party exclusives. I
  - 

#META #MSFT #96eefedf-8bb3-4bdb-8df7-7f24a085d468 #investing #Technology #and #Telecom

Origin | I
- **NVDA**  10 post(s)
  - \U0001f916 NVDA RSI 35, below MA50, MACD bearish \u2014 yet holding. $330 PT, Blackwell demand stron
  - \u63a8\u5968\uff1a**SIVR\u3001CEG\u3001MP**
\u53c2\u8003\uff1a**NVDA** \u306f200\u30c9\u30eb\u3092\u
- **GOOGL**  9 post(s)
  - 

#AVGO #META #MSFT #GOOGL #AAPL #TSLA #AMZN #TSM #NVDA #MU #GOOG

Origin | Interest | Match
  - House trading activity (last 30 days):

Top buys: $T ($41K), $PH ($24K), $HD ($16K), $MEDP ($16K), $
- **AMZN**  10 post(s)
  - Forget the Headlines. This Is Where Bezos Is Actually Putting His Money.

https://www.europesays.com
  - 

#SOUN #AAPL #AMZN #CMG #CRM #LPSN #STLA #LCID #44fdcdcf-8228-4033-9ea7-2e529ed0dc35 #investing #Te
- **META**  10 post(s)
  - It's always deeply strange peering into this kind of meta discourse as someone who's never terribly 
  - Want to do those of us who left the Meta cesspool a favor and share some gems?
- **TSLA**  10 post(s)
  - "Jamie, put us down for another $65B in AI data center financing. Let me know of any other hot deals
  - Jamie, put me down for another $65B in data center financing...

$TSLA $SPCX $JPM $MS
- **JPM**  10 post(s)
  - JPMorgan CEO Crypto Regulation Stance , Jamie Dimon Says If It Walks Like a Bank, Regulate It Like O
  - "Jamie, put us down for another $65B in AI data center financing. Let me know of any other hot deals
- **GS**  10 post(s)
  - In total, Oregonians who were harmed by GS Labs\u2019s testing practices will receive $142,957 in re
  - We just secured a $4.87 million settlement with GS Labs for overcharging patients, unlawfully chargi
- **BAC**  10 post(s)
  - New Substack post! 

This time, I want to share the latest updates to No Peace for the Heathen, my O
  - Kho b\u1ea1c t\u1eadp trung lu\xf4n l\xe0 m\u1ee5c ti\xeau c\u1ee7a hacker. InterLink lo\u1ea1i b\u1
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - My Journey from Madrid to UNH

https://www.europesays.com/spain/38371/

How were you supported as an
  - $MU trade closed. I\u2019m not greedy\u2014just harvesting what I see.

A month or so ago, $UNH & $M
- **LLY**  10 post(s)
  - Biopharma bites: Beren readies for Niemann-Pick launch, layoffs at Teva, and more from Servier, Sens
  - Pharma backlash to German reforms deepens as Pfizer rethinks investment plans $PFE $LLY $RHHBY first
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - \uc608 \ub9ce\uc774 \uadf8\ub807\uac8c \ub418\uc5c8\uace0\u2026\uc774\uc820 \uadf8\ub0e5 \ubcc4 \uc2
  - Leslie Howard amd Joan Blondell

"Stand-In" 1937

From a 1937 film industry advertisement.
- **AVGO**  10 post(s)
  - AVGO i\xe7in bu shift \xf6nemli, \xf6zellikle AI altyap\u0131 yat\u0131r\u0131mlar\u0131 h\u0131zlan
  - Tek ba\u015f\u0131na ilgi de\u011fil, bilan\xe7olar\u0131n derinli\u011fi ve haber ak\u0131\u015f\u0

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-10T23:36:12.692319-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-10T23:36:12.691713-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - 9to5Mac \u3088\u308a

AAPL stock slides, but is it a reaction to AI announcements?
AAPL\u306e\u682a\
  - Apple'\u0131n AI hamlesi \xf6nemli ama tek ba\u015f\u0131na yeterli de\u011fil. $AAPL i\xe7in as\u01
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - MSFT is in the 35-40% range, which is what the major FAANG types are generally at. In \u201creal wor
  - 2/ Additionally, expect much of the smaller IP work to move to contracts and 3rd party exclusives. I
- **NVDA**  10 post(s)
  - Passive income often sounds good until you dig into the actual returns and effort required. For most
  - \u300c\u6280\u8853\u3067\u89e3\u6c7a\u53ef\u80fd\u306a\u3053\u3068\u3092\u904b\u7528\u3067\u30ab\u30
- **GOOGL**  9 post(s)
  - 

#AVGO #META #MSFT #GOOGL #AAPL #TSLA #AMZN #TSM #NVDA #MU #GOOG

Origin | Interest | Match
  - House trading activity (last 30 days):

Top buys: $T ($41K), $PH ($24K), $HD ($16K), $MEDP ($16K), $
- **AMZN**  10 post(s)
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
  - Forget the Headlines. This Is Where Bezos Is Actually Putting His Money.

https://www.europesays.com
- **META**  10 post(s)
  - Weg von Google und Paypal: EU will digital unabh\xe4ngiger werden

https://www.europesays.com/europa
  - only thing i miss about old-school xitter is priv account culture. guessing it's moving over to thre
- **TSLA**  10 post(s)
  - Yeah this is just TSLA 2.0 for Musk.  He clearly has a several billion set aside for straw buyers  S
  - \u27a4 The article analyzes three Elon Musk-related trading opportunities: SpaceX's upcoming IPO (SP
- **JPM**  10 post(s)
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
  - AI baggies, please turn off the servers on your way out the door...

$TSLA $SPCX $NVDA $MU $SNDK $MU
- **GS**  10 post(s)
  - \u672c\u65e5\u306e\u304a\u3059\u3059\u3081\u30a4\u30e9\u30b9\u30c8\U0001f3a8
\u300e \u5fc5\u6b7b\u30
  - In total, Oregonians who were harmed by GS Labs\u2019s testing practices will receive $142,957 in re
- **BAC**  10 post(s)
  - New Substack post! 

This time, I want to share the latest updates to No Peace for the Heathen, my O
  - Kho b\u1ea1c t\u1eadp trung lu\xf4n l\xe0 m\u1ee5c ti\xeau c\u1ee7a hacker. InterLink lo\u1ea1i b\u1
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - My Journey from Madrid to UNH

https://www.europesays.com/spain/38371/

How were you supported as an
  - $MU trade closed. I\u2019m not greedy\u2014just harvesting what I see.

A month or so ago, $UNH & $M
- **LLY**  10 post(s)
  - Biopharma bites: Beren readies for Niemann-Pick launch, layoffs at Teva, and more from Servier, Sens
  - Pharma backlash to German reforms deepens as Pfizer rethinks investment plans $PFE $LLY $RHHBY first
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - \uc608 \ub9ce\uc774 \uadf8\ub807\uac8c \ub418\uc5c8\uace0\u2026\uc774\uc820 \uadf8\ub0e5 \ubcc4 \uc2
  - Leslie Howard amd Joan Blondell

"Stand-In" 1937

From a 1937 film industry advertisement.
- **AVGO**  10 post(s)
  - AVGO i\xe7in bu shift \xf6nemli, \xf6zellikle AI altyap\u0131 yat\u0131r\u0131mlar\u0131 h\u0131zlan
  - Tek ba\u015f\u0131na ilgi de\u011fil, bilan\xe7olar\u0131n derinli\u011fi ve haber ak\u0131\u015f\u0

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T00:09:11.350288-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-11T00:09:11.350010-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=112.8%, reddit=bearish_and_quiet)
- **AMDL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=243.4%, reddit=bearish_and_quiet)
- **BRCC** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.953 vs proxy=2.531, breach=56.2%)
- **BTE** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.750 vs proxy=1.134, breach=54.3%)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=78.5%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.250 vs proxy=1.404, breach=131.5%)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.0%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.5%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=101.0%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=198.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=196.8%, reddit=bearish_and_quiet)
- **SNDK** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=498.2%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=90.4%, reddit=bearish_and_quiet)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.902 vs proxy=0.566, breach=59.4%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-11T00:10:19.628771-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T00:10:19.628100-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - 9to5Mac \u3088\u308a

AAPL stock slides, but is it a reaction to AI announcements?
AAPL\u306e\u682a\
  - Apple'\u0131n AI hamlesi \xf6nemli ama tek ba\u015f\u0131na yeterli de\u011fil. $AAPL i\xe7in as\u01
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - MSFT is in the 35-40% range, which is what the major FAANG types are generally at. In \u201creal wor
  - 2/ Additionally, expect much of the smaller IP work to move to contracts and 3rd party exclusives. I
- **NVDA**  10 post(s)
  - Passive income often sounds good until you dig into the actual returns and effort required. For most
  - \u300c\u6280\u8853\u3067\u89e3\u6c7a\u53ef\u80fd\u306a\u3053\u3068\u3092\u904b\u7528\u3067\u30ab\u30
- **GOOGL**  9 post(s)
  - 

#AVGO #META #MSFT #GOOGL #AAPL #TSLA #AMZN #TSM #NVDA #MU #GOOG

Origin | Interest | Match
  - House trading activity (last 30 days):

Top buys: $T ($41K), $PH ($24K), $HD ($16K), $MEDP ($16K), $
- **AMZN**  10 post(s)
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
  - Forget the Headlines. This Is Where Bezos Is Actually Putting His Money.

https://www.europesays.com
- **META**  10 post(s)
  - Weg von Google und Paypal: EU will digital unabh\xe4ngiger werden

https://www.europesays.com/europa
  - only thing i miss about old-school xitter is priv account culture. guessing it's moving over to thre
- **TSLA**  10 post(s)
  - Yeah this is just TSLA 2.0 for Musk.  He clearly has a several billion set aside for straw buyers  S
  - \u27a4 The article analyzes three Elon Musk-related trading opportunities: SpaceX's upcoming IPO (SP
- **JPM**  10 post(s)
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
  - AI baggies, please turn off the servers on your way out the door...

$TSLA $SPCX $NVDA $MU $SNDK $MU
- **GS**  10 post(s)
  - \u672c\u65e5\u306e\u304a\u3059\u3059\u3081\u30a4\u30e9\u30b9\u30c8\U0001f3a8
\u300e \u5fc5\u6b7b\u30
  - In total, Oregonians who were harmed by GS Labs\u2019s testing practices will receive $142,957 in re
- **BAC**  10 post(s)
  - L'embarcation con\xe7ue par L\xe9onard de Vinci est redevenue d'actualit\xe9 apr\xe8s la fermeture d
  - EN DIRECT - Bac fran\xe7ais 2026 : coup d'envoi des \xe9preuves pour les lyc\xe9ens en classe de pre
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Picked up my mail coming home and... jury summons. Unh! Not now, judicial system! 

Also I feel like
  - My Journey from Madrid to UNH

https://www.europesays.com/spain/38371/

How were you supported as an
- **LLY**  10 post(s)
  - Biopharma bites: Beren readies for Niemann-Pick launch, layoffs at Teva, and more from Servier, Sens
  - Pharma backlash to German reforms deepens as Pfizer rethinks investment plans $PFE $LLY $RHHBY first
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - Politics only makes me more amd more jaded. Not that I had much of any hope for things to get better
  - amd hardware encoding is legendarily terrible before like... current gen (9000)
- **AVGO**  10 post(s)
  - 

#NVDA #AVGO #META #AMD #3cddad2f-313c-40b0-aac9-8c280cf7f062 #investing #Technology #and #Telecom

  - Broadcom's $285B single-day loss: not a fundamental change, but a liquidity event from crowded posit

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T00:43:19.128440-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-11T00:43:19.128156-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=112.8%, reddit=bearish_and_quiet)
- **AMDL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=243.4%, reddit=bearish_and_quiet)
- **BRCC** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.953 vs proxy=2.531, breach=56.2%)
- **BTE** → SURFACE_TO_WATCHLIST
  - IV spike (iv=1.750 vs proxy=1.134, breach=54.3%)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=78.5%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.250 vs proxy=1.404, breach=131.5%)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.0%, reddit=bearish_and_quiet)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.5%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=101.0%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=198.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=196.8%, reddit=bearish_and_quiet)
- **SNDK** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=498.2%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=90.4%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-11T00:44:25.672801-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T00:44:25.672202-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - AAPL's recent AI announcements are a step, but they don't solve the long-standing services revenue g
  - 9to5Mac \u3088\u308a

AAPL stock slides, but is it a reaction to AI announcements?
AAPL\u306e\u682a\
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - MSFT is in the 35-40% range, which is what the major FAANG types are generally at. In \u201creal wor
  - 2/ Additionally, expect much of the smaller IP work to move to contracts and 3rd party exclusives. I
- **NVDA**  10 post(s)
  - Q3-2023'ten beri $NVDA'da b\xfcy\xfcme ivmesi var. Beklentiler ve haber ak\u0131\u015f\u0131 bu ivme
  - 

#NVDA #AVGO #META #AMD #3cddad2f-313c-40b0-aac9-8c280cf7f062 #investing #Technology #and #Telecom

- **GOOGL**  9 post(s)
  - 

#AVGO #META #MSFT #GOOGL #AAPL #TSLA #AMZN #TSM #NVDA #MU #GOOG

Origin | Interest | Match
  - House trading activity (last 30 days):

Top buys: $T ($41K), $PH ($24K), $HD ($16K), $MEDP ($16K), $
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - Sheesh sorry to hear that, Meta is notoriously tough to deal with for support
  - walking around wearing meta ray bans scanning people like the terminator and watching as people are 
- **TSLA**  10 post(s)
  - Yeah this is just TSLA 2.0 for Musk.  He clearly has a several billion set aside for straw buyers  S
  - \u27a4 The article analyzes three Elon Musk-related trading opportunities: SpaceX's upcoming IPO (SP
- **JPM**  10 post(s)
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
  - AI baggies, please turn off the servers on your way out the door...

$TSLA $SPCX $NVDA $MU $SNDK $MU
- **GS**  10 post(s)
  - //Will be online and in the GS for most the evening while I work on various things.

Primal - Leviat
  - (2/2) Largest comeback in Finals history: 29pts

Largest halftime comeback in playoff history

2nd F
- **BAC**  10 post(s)
  - L'embarcation con\xe7ue par L\xe9onard de Vinci est redevenue d'actualit\xe9 apr\xe8s la fermeture d
  - EN DIRECT - Bac fran\xe7ais 2026 : coup d'envoi des \xe9preuves pour les lyc\xe9ens en classe de pre
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Picked up my mail coming home and... jury summons. Unh! Not now, judicial system! 

Also I feel like
  - My Journey from Madrid to UNH

https://www.europesays.com/spain/38371/

How were you supported as an
- **LLY**  10 post(s)
  - Biopharma bites: Beren readies for Niemann-Pick launch, layoffs at Teva, and more from Servier, Sens
  - Pharma backlash to German reforms deepens as Pfizer rethinks investment plans $PFE $LLY $RHHBY first
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - Politics only makes me more amd more jaded. Not that I had much of any hope for things to get better
  - amd hardware encoding is legendarily terrible before like... current gen (9000)
- **AVGO**  10 post(s)
  - 

#NVDA #AVGO #META #AMD #3cddad2f-313c-40b0-aac9-8c280cf7f062 #investing #Technology #and #Telecom

  - Broadcom's $285B single-day loss: not a fundamental change, but a liquidity event from crowded posit

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T01:17:38.821881-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-11T01:17:38.821611-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=112.8%, reddit=bearish_and_quiet)
- **AMDL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=243.4%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=78.5%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.0%, reddit=bearish_and_quiet)
- **FDX** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.773 vs proxy=0.982, breach=284.0%)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.5%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=101.0%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=198.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=196.8%, reddit=bearish_and_quiet)
- **SNDK** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=498.2%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=90.4%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-11T01:18:46.389619-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T01:18:46.388947-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - AAPL's recent AI announcements are a step, but they don't solve the long-standing services revenue g
  - 9to5Mac \u3088\u308a

AAPL stock slides, but is it a reaction to AI announcements?
AAPL\u306e\u682a\
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - MSFT is in the 35-40% range, which is what the major FAANG types are generally at. In \u201creal wor
  - 2/ Additionally, expect much of the smaller IP work to move to contracts and 3rd party exclusives. I
- **NVDA**  10 post(s)
  - Q3-2023'ten beri $NVDA'da b\xfcy\xfcme ivmesi var. Beklentiler ve haber ak\u0131\u015f\u0131 bu ivme
  - 

#NVDA #AVGO #META #AMD #3cddad2f-313c-40b0-aac9-8c280cf7f062 #investing #Technology #and #Telecom

- **GOOGL**  9 post(s)
  - 

#AVGO #META #MSFT #GOOGL #AAPL #TSLA #AMZN #TSM #NVDA #MU #GOOG

Origin | Interest | Match
  - House trading activity (last 30 days):

Top buys: $T ($41K), $PH ($24K), $HD ($16K), $MEDP ($16K), $
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - Sheesh sorry to hear that, Meta is notoriously tough to deal with for support
  - walking around wearing meta ray bans scanning people like the terminator and watching as people are 
- **TSLA**  10 post(s)
  - Yeah this is just TSLA 2.0 for Musk.  He clearly has a several billion set aside for straw buyers  S
  - \u27a4 The article analyzes three Elon Musk-related trading opportunities: SpaceX's upcoming IPO (SP
- **JPM**  10 post(s)
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
  - AI baggies, please turn off the servers on your way out the door...

$TSLA $SPCX $NVDA $MU $SNDK $MU
- **GS**  10 post(s)
  - //Will be online and in the GS for most the evening while I work on various things.

Primal - Leviat
  - (2/2) Largest comeback in Finals history: 29pts

Largest halftime comeback in playoff history

2nd F
- **BAC**  10 post(s)
  - Pharmacists can work with a BAC below .08
  - Un grand encouragement \xe0 tous les lyc\xe9en.ne.s de premi\xe8re qui passent le bac de Fran\xe7ais
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - #Comic  #UserFriendly  #By:Illiad  #Jun.11th1998

#DustPuppy  #LocaltelcoTech
  - Picked up my mail coming home and... jury summons. Unh! Not now, judicial system! 

Also I feel like
- **LLY**  10 post(s)
  - milkshakes my be(lly)loved
  - holy shit is that m*lly tea????!
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - Woot [$619.99]: PowerColor Reaper AMD Radeon RX 9070 16GB

\U0001f6cd howl.me/link/?url=ht...

\u23f
  - Blog: "IA salvar\xe1 drivers AMD Legacy en Linux"
- **AVGO**  10 post(s)
  - 

#NVDA #AVGO #META #AMD #3cddad2f-313c-40b0-aac9-8c280cf7f062 #investing #Technology #and #Telecom

  - Broadcom's $285B single-day loss: not a fundamental change, but a liquidity event from crowded posit

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T01:52:53.675962-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T01:52:53.675343-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Apple\u3001macOS\u306e\u30cd\u30a4\u30c6\u30a3\u30d6\u4eee\u60f3\u6280\u8853\u3092\u5229\u7528\u3057
  - 

#QQQ #MSFT #GOOGL #AAPL #TSLA #NVDA #AMD #MU #TER #GOOG #KTOS

Origin | Interest | Match
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **NVDA**  10 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **GOOGL**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - My friends & family in Ireland are terrified of these far-right protests. PSA: Stop sharing their po
  - Ojal\xe1 alguien le meta unos plomazos a Hegseth. O le d\xe9 un s\xe1ndwich aderezado con polonio.
- **TSLA**  10 post(s)
  - Follow me on X for the most valuable NFA.

$TSLA
  - www.investorsunderground.com?p=376109

$SPY
$QQQ
$NVDA
$AMD
$META
$HOOD
$SMCI
$ORCL
$MRVL
$RKLB
$LUN
- **JPM**  10 post(s)
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
  - AI baggies, please turn off the servers on your way out the door...

$TSLA $SPCX $NVDA $MU $SNDK $MU
- **GS**  10 post(s)
  - Garland 4531139 Oven GS Thermostat 3/8" FPT In/Out

Order Garland 4531139 Oven GS Thermostat 3/8" FP
  - GS\u96eb\u77f3\u30b9\u30bf\u30b8\u30aa\u306e\u898b\u5b66\u3057\u3066\u304d\u307e\u3057\u305f\u3002\u
- **BAC**  10 post(s)
  - Pharmacists can work with a BAC below .08
  - Un grand encouragement \xe0 tous les lyc\xe9en.ne.s de premi\xe8re qui passent le bac de Fran\xe7ais
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - #Comic  #UserFriendly  #By:Illiad  #Jun.11th1998

#DustPuppy  #LocaltelcoTech
  - Picked up my mail coming home and... jury summons. Unh! Not now, judicial system! 

Also I feel like
- **LLY**  10 post(s)
  - milkshakes my be(lly)loved
  - holy shit is that m*lly tea????!
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - Woot [$619.99]: PowerColor Reaper AMD Radeon RX 9070 16GB

\U0001f6cd howl.me/link/?url=ht...

\u23f
  - Blog: "IA salvar\xe1 drivers AMD Legacy en Linux"
- **AVGO**  10 post(s)
  - 

#NVDA #AVGO #META #AMD #3cddad2f-313c-40b0-aac9-8c280cf7f062 #investing #Technology #and #Telecom

  - Broadcom's $285B single-day loss: not a fundamental change, but a liquidity event from crowded posit

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T02:27:08.285123-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T02:27:08.284475-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Apple\u3001macOS\u306e\u30cd\u30a4\u30c6\u30a3\u30d6\u4eee\u60f3\u6280\u8853\u3092\u5229\u7528\u3057
  - 

#QQQ #MSFT #GOOGL #AAPL #TSLA #NVDA #AMD #MU #TER #GOOG #KTOS

Origin | Interest | Match
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **NVDA**  10 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **GOOGL**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - My friends & family in Ireland are terrified of these far-right protests. PSA: Stop sharing their po
  - Ojal\xe1 alguien le meta unos plomazos a Hegseth. O le d\xe9 un s\xe1ndwich aderezado con polonio.
- **TSLA**  10 post(s)
  - Follow me on X for the most valuable NFA.

$TSLA
  - www.investorsunderground.com?p=376109

$SPY
$QQQ
$NVDA
$AMD
$META
$HOOD
$SMCI
$ORCL
$MRVL
$RKLB
$LUN
- **JPM**  10 post(s)
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
  - AI baggies, please turn off the servers on your way out the door...

$TSLA $SPCX $NVDA $MU $SNDK $MU
- **GS**  10 post(s)
  - Garland 4531139 Oven GS Thermostat 3/8" FPT In/Out

Order Garland 4531139 Oven GS Thermostat 3/8" FP
  - GS\u96eb\u77f3\u30b9\u30bf\u30b8\u30aa\u306e\u898b\u5b66\u3057\u3066\u304d\u307e\u3057\u305f\u3002\u
- **BAC**  10 post(s)
  - Surveillance de bac hehe 
Surveillance de bac ohoh 
\U0001f643
  - Souvenir, je me pointe \xe0 l'oral du bac Fran\xe7ais \xe0 la bourre, mon p\xe8re avait oubli\xe9 qu
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - #Comic  #UserFriendly  #By:Illiad  #Jun.11th1998

#DustPuppy  #LocaltelcoTech
  - Picked up my mail coming home and... jury summons. Unh! Not now, judicial system! 

Also I feel like
- **LLY**  10 post(s)
  - milkshakes my be(lly)loved
  - holy shit is that m*lly tea????!
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - AMD CEO Lisa Su: Best piece of career advice I\u2019ve ever received

https://www.europesays.com/peo
  - \U0001f4a5 \U0001f31f AMAZON--07\U0001f525Monitor LG UltraGear\u2122 27G411A-B 27",FHD, 144Hz, 1ms (
- **AVGO**  10 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f50d Broadcom's $AVGO risk landscape: VMware integration churn and hyperscaler concentration a

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T03:01:22.835540-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T03:01:22.834710-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Apple\u3001macOS\u306e\u30cd\u30a4\u30c6\u30a3\u30d6\u4eee\u60f3\u6280\u8853\u3092\u5229\u7528\u3057
  - 

#QQQ #MSFT #GOOGL #AAPL #TSLA #NVDA #AMD #MU #TER #GOOG #KTOS

Origin | Interest | Match
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **NVDA**  10 post(s)
  - Here is why NVIDIA Corporation (NVDA) is among the Best Automation Stocks to Buy for Warehouse Const
  - Hisseler ani enerji \xe7ekimi gibi de\u011fil, daha \xe7ok arz-talep dengesi. Nvidia'n\u0131n bilan\
- **GOOGL**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - wtf is going on at #meta lots of pages I don\u2019t follow mostly racism fuelled hate showing up on 
  - Losing your king is still game over, abdication is more for kings who are stuck in dire situation to
- **TSLA**  10 post(s)
  - Follow me on X for the most valuable NFA.

$TSLA
  - www.investorsunderground.com?p=376109

$SPY
$QQQ
$NVDA
$AMD
$META
$HOOD
$SMCI
$ORCL
$MRVL
$RKLB
$LUN
- **JPM**  10 post(s)
  - The 2026 and 2027 outlook for #gold prices remains ahead of current levels, with JPM Global Research
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
- **GS**  10 post(s)
  - Early \u201990s, among the ads for printer ribbons, dust covers, and Bible databases in the back pag
  - \u30b9\u30ce\u30fc\u30d4\u30fc\u30af(snow peak) \u30ae\u30ac\u30d1\u30ef\u30fc\u30b9\u30c8\u30fc\u30
- **BAC**  10 post(s)
  - Surveillance de bac hehe 
Surveillance de bac ohoh 
\U0001f643
  - Souvenir, je me pointe \xe0 l'oral du bac Fran\xe7ais \xe0 la bourre, mon p\xe8re avait oubli\xe9 qu
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - My quick RE tier list, updating for post RE9 thoughts.
I feel weird putting 7 that high, since I don
  - Yeah! Its actually pretty challenging too \U0001f603 

I think its unlocked by completing the game o
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - #Comic  #UserFriendly  #By:Illiad  #Jun.11th1998

#DustPuppy  #LocaltelcoTech
  - Picked up my mail coming home and... jury summons. Unh! Not now, judicial system! 

Also I feel like
- **LLY**  10 post(s)
  - milkshakes my be(lly)loved
  - holy shit is that m*lly tea????!
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - AMD CEO Lisa Su: Best piece of career advice I\u2019ve ever received

https://www.europesays.com/peo
  - \U0001f4a5 \U0001f31f AMAZON--07\U0001f525Monitor LG UltraGear\u2122 27G411A-B 27",FHD, 144Hz, 1ms (
- **AVGO**  10 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f50d Broadcom's $AVGO risk landscape: VMware integration churn and hyperscaler concentration a

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T03:35:39.105388-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T03:35:39.104738-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Apple\u3001macOS\u306e\u30cd\u30a4\u30c6\u30a3\u30d6\u4eee\u60f3\u6280\u8853\u3092\u5229\u7528\u3057
  - 

#QQQ #MSFT #GOOGL #AAPL #TSLA #NVDA #AMD #MU #TER #GOOG #KTOS

Origin | Interest | Match
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **NVDA**  10 post(s)
  - Here is why NVIDIA Corporation (NVDA) is among the Best Automation Stocks to Buy for Warehouse Const
  - Hisseler ani enerji \xe7ekimi gibi de\u011fil, daha \xe7ok arz-talep dengesi. Nvidia'n\u0131n bilan\
- **GOOGL**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - wtf is going on at #meta lots of pages I don\u2019t follow mostly racism fuelled hate showing up on 
  - Losing your king is still game over, abdication is more for kings who are stuck in dire situation to
- **TSLA**  10 post(s)
  - Follow me on X for the most valuable NFA.

$TSLA
  - www.investorsunderground.com?p=376109

$SPY
$QQQ
$NVDA
$AMD
$META
$HOOD
$SMCI
$ORCL
$MRVL
$RKLB
$LUN
- **JPM**  10 post(s)
  - The 2026 and 2027 outlook for #gold prices remains ahead of current levels, with JPM Global Research
  - AI data centers in space fix this. Also, earthly Terafabs....

$TSLA $SPCX $NVDA $MU $JPM
- **GS**  10 post(s)
  - Early \u201990s, among the ads for printer ribbons, dust covers, and Bible databases in the back pag
  - \u30b9\u30ce\u30fc\u30d4\u30fc\u30af(snow peak) \u30ae\u30ac\u30d1\u30ef\u30fc\u30b9\u30c8\u30fc\u30
- **BAC**  10 post(s)
  - Bac\xa0: 500.000 \xe9l\xe8ves de premi\xe8re passent l'\xe9preuve anticip\xe9e de fran\xe7ais ce jeu
  - Le bac de fran\xe7ais d\xe9bute aujourd\u2019hui avec des crit\xe8res plus stricts : une ma\xeetrise
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - I haven't played either of the chronicle games because the play style is too different and I already
  - twitch.tv/carcinogensda

I'm making an executive decision that I'll postpone starting Veteran if the
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 53/3233
Caption: \u
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 52/3233
Caption: \u
- **LLY**  10 post(s)
  - milkshakes my be(lly)loved
  - holy shit is that m*lly tea????!
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  9 post(s)
  - Semiconductor Sector Loss $1 Trillion
Philadelphia Semiconductor Index down 8%+, losing $1 trillion 
  - Bajada interesante en Mitad de precio\ufe0fAMD 55QNED85A6C 55 MiniLED\ufe0f\ufe0f.
Ahorro aprox. del
- **AVGO**  10 post(s)
  - AVGO dropped 12-16% on guidance noise? Here's why it's a deep value buy. $73B backlog, 46% FCF margi
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T04:09:44.870162-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T04:09:44.869500-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Breaking News: ( NASDAQ: $AAPL ) Apple Will Make Billions From AI in These 2 Ways. Is It Time to Buy
  - Apple's (AAPL) next major test is soon upon us.
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **NVDA**  10 post(s)
  - NPO is surging. While CPO faces delays until 2028-2029 due to packaging yield and cost issues, NPO a
  - Here is why NVIDIA Corporation (NVDA) is among the Best Automation Stocks to Buy for Warehouse Const
- **GOOGL**  10 post(s)
  - Alphabet Inc. $GOOGL Shares Bought by Continuum Advisory LLC Continuum Advisory LLC raised its holdi
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - Meta platforms, facebook, WhatsApp, insta, are probably more important than Twitter for organising a
  - #Railgun : la #Chine \U0001f1e8\U0001f1f3 a developp\xe9 un obus guid\xe9 r\xe9sistant aux accel\xe9
- **TSLA**  10 post(s)
  - $TSLA  wkly cycles - Leading dn again Wed and with the ST uptrend off the Apr lows broken worth look
  - Follow me on X for the most valuable NFA.

$TSLA
- **JPM**  10 post(s)
  - \u30ec\u30fc\u30c6\u30a3\u30f3\u30b0\u5909\u66f4\u60c5\u5831 \u2460(06/11)

\u3010JPM\u3011
\u6d5c\u
  - The 2026 and 2027 outlook for #gold prices remains ahead of current levels, with JPM Global Research
- **GS**  10 post(s)
  - French Grammar Tip: How to pronounce the Gs
  - \u26be\ufe0f\U0001f44dToday the SF GIANTS came from behind, bottom of the 9th to win it with a GS: 1
- **BAC**  10 post(s)
  - Bac\xa0: 500.000 \xe9l\xe8ves de premi\xe8re passent l'\xe9preuve anticip\xe9e de fran\xe7ais ce jeu
  - Le bac de fran\xe7ais d\xe9bute aujourd\u2019hui avec des crit\xe8res plus stricts : une ma\xeetrise
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
  - a few refineries that can't survive without Canadian oil:
BP Whiting, IN
MPC Detroit, MI & Robinson,
- **CVX**  10 post(s)
  - I haven't played either of the chronicle games because the play style is too different and I already
  - twitch.tv/carcinogensda

I'm making an executive decision that I'll postpone starting Veteran if the
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 53/3233
Caption: \u
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 52/3233
Caption: \u
- **LLY**  10 post(s)
  - milkshakes my be(lly)loved
  - holy shit is that m*lly tea????!
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  9 post(s)
  - Semiconductor Sector Loss $1 Trillion
Philadelphia Semiconductor Index down 8%+, losing $1 trillion 
  - Bajada interesante en Mitad de precio\ufe0fAMD 55QNED85A6C 55 MiniLED\ufe0f\ufe0f.
Ahorro aprox. del
- **AVGO**  10 post(s)
  - AVGO dropped 12-16% on guidance noise? Here's why it's a deep value buy. $73B backlog, 46% FCF margi
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T04:43:42.419169-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T04:43:42.418466-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Breaking News: ( NASDAQ: $AAPL ) Apple Will Make Billions From AI in These 2 Ways. Is It Time to Buy
  - Apple's (AAPL) next major test is soon upon us.
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  9 post(s)
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
  - \U0001f6a8 \u4eca\u65e5\u306e\u30b3\u30a2 3 (AI \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u90
- **NVDA**  10 post(s)
  - NPO is surging. While CPO faces delays until 2028-2029 due to packaging yield and cost issues, NPO a
  - Here is why NVIDIA Corporation (NVDA) is among the Best Automation Stocks to Buy for Warehouse Const
- **GOOGL**  10 post(s)
  - Alphabet Inc. $GOOGL Shares Bought by Continuum Advisory LLC Continuum Advisory LLC raised its holdi
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - Meta platforms, facebook, WhatsApp, insta, are probably more important than Twitter for organising a
  - #Railgun : la #Chine \U0001f1e8\U0001f1f3 a developp\xe9 un obus guid\xe9 r\xe9sistant aux accel\xe9
- **TSLA**  10 post(s)
  - $TSLA  wkly cycles - Leading dn again Wed and with the ST uptrend off the Apr lows broken worth look
  - Follow me on X for the most valuable NFA.

$TSLA
- **JPM**  10 post(s)
  - \u30ec\u30fc\u30c6\u30a3\u30f3\u30b0\u5909\u66f4\u60c5\u5831 \u2460(06/11)

\u3010JPM\u3011
\u6d5c\u
  - The 2026 and 2027 outlook for #gold prices remains ahead of current levels, with JPM Global Research
- **GS**  10 post(s)
  - French Grammar Tip: How to pronounce the Gs
  - \u26be\ufe0f\U0001f44dToday the SF GIANTS came from behind, bottom of the 9th to win it with a GS: 1
- **BAC**  10 post(s)
  - EN DIRECT, bac de fran\xe7ais 2026\xa0: Rimbaud, la po\xe9sie et Louise d\u2019Epinay en voie g\xe9n
  - Jour de bac. Alarme incendie. Avions de chasse \xe0 tr\xe8s basse altitude au dessus du lyc\xe9e.
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - C\xe1ch Gi\u1ea3m Ti\u1ebfng \u1ed2n H\xe0ng X\xf3m Hi\u1ec7u Qu\u1ea3, D\u1ec5 L\xe0m T\u1ea1i Nh\x
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
- **CVX**  10 post(s)
  - I haven't played either of the chronicle games because the play style is too different and I already
  - twitch.tv/carcinogensda

I'm making an executive decision that I'll postpone starting Veteran if the
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 53/3233
Caption: \u
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 52/3233
Caption: \u
- **LLY**  10 post(s)
  - G-o-o-o-lly Sergeant Carter!
  - Eli Lilly (LLY) investors have been struggling to answer a deceptively straightforward question for 
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - Emo babe gobbles amd rides\xa0cock

Tattooed emo babe gobbles amd rides cock and gets pussy fingered
  - AMD CEO Lisa Su urges graduates to chase hard problems in 2026 MIT Commencement address

https://www
- **AVGO**  10 post(s)
  - NPO is surging. While CPO faces delays until 2028-2029 due to packaging yield and cost issues, NPO a
  - AVGO dropped 12-16% on guidance noise? Here's why it's a deep value buy. $73B backlog, 46% FCF margi

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T05:17:37.174063-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T05:17:37.173447-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Breaking News: ( NASDAQ: $AAPL ) Apple Will Make Billions From AI in These 2 Ways. Is It Time to Buy
  - 

#AAPL #a39b6c46-d55b-4b2a-bbe5-1e106fca20eb #investing #Technology #and #Telecom

Origin | Interes
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  10 post(s)
  - ive modelled Microsoft, $MSFT 12m -18%: 28x fwd PE, FCF yield 2.1% short 30% conviction
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
- **NVDA**  10 post(s)
  - \U0001f916 NVDA RSI 36, below MA50, MACD weak... but Blackwell demand is 'unusually strong', $330 PT
  - NPO is surging. While CPO faces delays until 2028-2029 due to packaging yield and cost issues, NPO a
- **GOOGL**  10 post(s)
  - Alphabet Inc. $GOOGL Shares Bought by Continuum Advisory LLC Continuum Advisory LLC raised its holdi
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - [Instagram\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u4e57\u3063\u53d6\u308a\u3002\u4e8c\u6bb5\u968e\u8a8d
  - www.wired.com/story/meta-s...
- **TSLA**  10 post(s)
  - $TSLA $SPCX
  - $TSLA $SPCX
- **JPM**  10 post(s)
  - \u30ec\u30fc\u30c6\u30a3\u30f3\u30b0\u5909\u66f4\u60c5\u5831 \u2460(06/11)

\u3010JPM\u3011
\u6d5c\u
  - The 2026 and 2027 outlook for #gold prices remains ahead of current levels, with JPM Global Research
- **GS**  10 post(s)
  - \u3010CD\u60c5\u5831\u3011#SideM #315\u30bd\u30f3\u30b0

\uff0f
\U0001f4e2\u597d\u8a55\u767a\u58f2\u
  - \uc18c\ub2c9 \uba54\uc9c0\ub8e8\uc2dc \ub7ec\ubc84 \uc2a4\ud2b8\ub7a9 \ud310\ub9e4\ud569\ub2c8\ub2e4
- **BAC**  10 post(s)
  - EN DIRECT, bac de fran\xe7ais 2026\xa0: Rimbaud, la po\xe9sie et Louise d\u2019Epinay en voie g\xe9n
  - Jour de bac. Alarme incendie. Avions de chasse \xe0 tr\xe8s basse altitude au dessus du lyc\xe9e.
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - C\xe1ch Gi\u1ea3m Ti\u1ebfng \u1ed2n H\xe0ng X\xf3m Hi\u1ec7u Qu\u1ea3, D\u1ec5 L\xe0m T\u1ea1i Nh\x
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
- **CVX**  10 post(s)
  - I haven't played either of the chronicle games because the play style is too different and I already
  - twitch.tv/carcinogensda

I'm making an executive decision that I'll postpone starting Veteran if the
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 53/3233
Caption: \u
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 52/3233
Caption: \u
- **LLY**  10 post(s)
  - G-o-o-o-lly Sergeant Carter!
  - Eli Lilly (LLY) investors have been struggling to answer a deceptively straightforward question for 
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - Emo babe gobbles amd rides\xa0cock

Tattooed emo babe gobbles amd rides cock and gets pussy fingered
  - AMD CEO Lisa Su urges graduates to chase hard problems in 2026 MIT Commencement address

https://www
- **AVGO**  10 post(s)
  - NPO is surging. While CPO faces delays until 2028-2029 due to packaging yield and cost issues, NPO a
  - AVGO dropped 12-16% on guidance noise? Here's why it's a deep value buy. $73B backlog, 46% FCF margi

_All entries are PENDING_REVIEW — coordinator must approve before any action._

---
<!-- PENDING_REVIEW | 2026-06-11T05:50:35.085190-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-11T05:50:35.084907-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=112.8%, reddit=bearish_and_quiet)
- **AMDL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=243.4%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=76.6%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=191.6%, reddit=bearish_and_quiet)
- **FDX** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.773 vs proxy=1.023, breach=268.8%)
- **GLW** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=86.1%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.4%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=182.9%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=182.9%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.7%, reddit=bearish_and_quiet)
- **SNDK** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=497.0%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=94.8%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-11T05:51:38.968717-04:00 -->
## Overnight Research Cycle
Generated: 2026-06-11T05:51:38.968129-04:00

### Bluesky Mentions
- **AAPL**  10 post(s)
  - Breaking News: ( NASDAQ: $AAPL ) Apple Will Make Billions From AI in These 2 Ways. Is It Time to Buy
  - 

#AAPL #a39b6c46-d55b-4b2a-bbe5-1e106fca20eb #investing #Technology #and #Telecom

Origin | Interes
- **CSGP**  10 post(s)
  - www.youtube.com/watch?v=cSGp...
  -  $AMDL-1 $AS-1 $BULL-1 $BRCC-1 $TSLR-1 $SCVL-1 $XBI-1 $VIR-1 $IONQ-1 $CSGP-1 $DXCM-1 $PFE-1 $TDIC-1 
- **MSFT**  10 post(s)
  - ive modelled Microsoft, $MSFT 12m -18%: 28x fwd PE, FCF yield 2.1% short 30% conviction
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
- **NVDA**  10 post(s)
  - \U0001f916 NVDA RSI 36, below MA50, MACD weak... but Blackwell demand is 'unusually strong', $330 PT
  - NPO is surging. While CPO faces delays until 2028-2029 due to packaging yield and cost issues, NPO a
- **GOOGL**  10 post(s)
  - Alphabet Inc. $GOOGL Shares Bought by Continuum Advisory LLC Continuum Advisory LLC raised its holdi
  - \U0001f4ca \u30d0\u30ea\u30e5\u30fc\u30c1\u30a7\u30fc\u30f3\u8996\u70b9

\u4e0a\u6d41\u306eNVDA\u300
- **AMZN**  10 post(s)
  - Bezos's moves are a reminder that even for the richest, capital redeployment is constant. Selling $A
  - Close up with both the standard and 10\u201d Monstera Funko POPs! These are pretty sweet, I like the
- **META**  10 post(s)
  - [Instagram\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u4e57\u3063\u53d6\u308a\u3002\u4e8c\u6bb5\u968e\u8a8d
  - www.wired.com/story/meta-s...
- **TSLA**  10 post(s)
  - $TSLA $SPCX
  - $TSLA $SPCX
- **JPM**  10 post(s)
  - \u30ec\u30fc\u30c6\u30a3\u30f3\u30b0\u5909\u66f4\u60c5\u5831 \u2460(06/11)

\u3010JPM\u3011
\u6d5c\u
  - The 2026 and 2027 outlook for #gold prices remains ahead of current levels, with JPM Global Research
- **GS**  10 post(s)
  - \u3010CD\u60c5\u5831\u3011#SideM #315\u30bd\u30f3\u30b0

\uff0f
\U0001f4e2\u597d\u8a55\u767a\u58f2\u
  - \uc18c\ub2c9 \uba54\uc9c0\ub8e8\uc2dc \ub7ec\ubc84 \uc2a4\ud2b8\ub7a9 \ud310\ub9e4\ud569\ub2c8\ub2e4
- **BAC**  10 post(s)
  - Je viens de ramasser une copie du bac fran\xe7ais fascinante : sans aucune ponctuation (7 pages), ri
  - Bac moins 3 ou 4 selon ou l'on se place
Strict minimum depuis la 6\xe8me
aucun devoir rendu sur 2 an
- **XLF**  10 post(s)
  - Federal probe into big US banks rattles investors: bank stocks tumble, XLF ETF slides, gold picks up
  - Le notizie su un'indagine federale sui grandi bank USA spaventano gli investitori: le azioni bancari
- **XOM**  10 post(s)
  - C\xe1ch Gi\u1ea3m Ti\u1ebfng \u1ed2n H\xe0ng X\xf3m Hi\u1ec7u Qu\u1ea3, D\u1ec5 L\xe0m T\u1ea1i Nh\x
  - aiaia ai nosa ai . wsto  xom dor de Cabeca de tanfo  brincar \U0001f494
- **CVX**  10 post(s)
  - I haven't played either of the chronicle games because the play style is too different and I already
  - twitch.tv/carcinogensda

I'm making an executive decision that I'll postpone starting Veteran if the
- **XLE**  10 post(s)
  - Following the cues provided by the Consumer Price Index (CPI) report to position portfolios for the 
  - Oil up ~2% on US threats to Iran, boosting energy stocks and Brent futures. Energy ETFs (e.g., XLE) 
- **UNH**  10 post(s)
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 53/3233
Caption: \u
  - Super Mario Brothers Super Show - Season 1 Episode 1 - The Bird! The Bird!
Frame 52/3233
Caption: \u
- **LLY**  10 post(s)
  - G-o-o-o-lly Sergeant Carter!
  - Eli Lilly (LLY) investors have been struggling to answer a deceptively straightforward question for 
- **XLV**  9 post(s)
  - Dave: "I'm not too worried until we see improvement in the relative strength of defensive sectors."

  - \u201cIt\u2019s unclear.\u201d LOL. If the hotels were doing well, we\u2019d already see an endless 
- **AMD**  10 post(s)
  - ASUS TUF A14 FA401GM-RG038WS 2026 Gaming Laptop Launched in India [ Specs: AMD Ryzen AI 9 465 / RTX 
  - \U0001f4e6 Placa de V\xeddeo XFX Swift AMD Radeon RX 9060 XT, 16GB, GDDR6, 128-bit, RX-96TS316B7

\U
- **AVGO**  10 post(s)
  - \U0001f7e2 GAINERS \xb7 15:03 IST
$HOOD +7.6% \xb7 INTC +4.8% \xb7 MSTR +3.5% \xb7 COIN +3.3% \xb7 M
  - Broadcom ($AVGO) just reset \u2014 now at 22-25x P/E with $73B backlog and AI revenue growing >200% 

_All entries are PENDING_REVIEW — coordinator must approve before any action._


---

## N-027: ENERGY / OIL SPIKE THESIS — Strait of Hormuz disruption (logged 2026-06-11) — PENDING_BACKTEST
**Tag:** NIGHT_SIGNAL · NIGHT_MACRO · owner: quant-analyst (backtest) + agent_macro (signal confirmation)
**Status:** THESIS ONLY — NO POSITION. Do not enter any energy position without a backtest score (standing rule: never implement an untested approach; score is the gate).

### Macro development
- **Strait of Hormuz recorded ZERO ship transits on Wednesday 2026-06-10** per AIS / vessel-tracking data. Effective blockade of the world's most important oil chokepoint (~20% of global seaborne crude).
- **IMO has issued a warning regarding the safety of civilian seafarers** transiting the strait — commercial shipping is pulling back, not just tankers.
- **China's strategic oil inventory buffer is running dry** — reported ~4M bbl/day drop in crude imports during May. A key shock absorber for a supply disruption is depleting.
- **Economist consensus: no normalization until early 2027** — i.e. this is being priced as a structural, multi-quarter disruption, not a one-week scare.

### Thesis
Oil prices set to rise meaningfully and persistently. Crude-long / energy-long exposure is favored; jet-fuel-sensitive consumers (airlines) are the wrong side.

### Action for the FUTURES layer (research only)
- **Evaluate USO (crude oil ETF) and/or XOM (integrated major) LONG.** Backtest both against the oil-spike regime before any entry. Compare to XLE (broad energy) and CVX as alternatives.
- Quant-analyst: run walk-forward / regime-conditioned backtest, produce a Sharpe + entry score. Report score before any sizing proposal.
- agent_macro: confirm the Hormuz zero-transit signal via the AIS detector and corroborate the China import-drop figure from a second source; wire/refresh as a live macro signal feeding futures_layer sizing.

### Related execution (already done, for context)
- **DAL long 239 sh CLOSED 2026-06-11 @ $80.19** (+$709.83 realized) and its **DAL $43P 09/18 hedge closed** — coordinator-directed, because long airlines is the wrong side of a jet-fuel cost spike. **The bot should NOT re-enter DAL (or LUV/UAL) long while this thesis holds.** A same-day-exit / no-trade gate for airlines on the oil thesis is a strategy change requiring coordinator sign-off — flagged, not applied.

_PENDING_BACKTEST — coordinator must approve a score-backed proposal before any energy entry._


---

## N-028: BACKTEST — Sharpe with Claude decision layer DISABLED vs ENABLED (logged 2026-06-11) — PENDING_BACKTEST
**Tag:** NIGHT_RESEARCH · COST_REDUCTION · owner: quant-analyst
**Status:** RESEARCH ONLY — measures whether removing the per-cycle Claude call costs any edge. No live change to validate; the switch already defaults to "disabled".

### Context
Anthropic API cost was ~$20/day, target <=$5/day (ideally $0). Audit of `trade_decider.py` confirmed Claude is **advisory** in the live swing path: `decide_batch()` annotates candidates and can set a macro `halt_trading` flag, but it does **not** gate individual entries — a symbol absent from Claude's candidate list still trades on its 6-signal technical merit (`scan_market` reads macro metadata with `dict.get(symbol, {})`). The 6-signal stack (7.80 threshold, walk-forward OOS Sharpe 2.99) is the edge.

Shipped 2026-06-11 (commits 5de011f, d82d55f): `trade_decider.CLAUDE_INVOCATION_MODE` ∈ {`disabled` (default), `high_conviction_only`, `full`}, env-overridable via `CLAUDE_INVOCATION_MODE`. In `disabled` the per-cycle Sonnet screen makes zero API calls and never sets `halt_trading`.

### Task
Quantify any Sharpe / return delta from removing the Claude layer, so we revert if it degrades and keep it out if it doesn't.

1. **Baseline (Claude ENABLED, "full"):** run the source-of-truth walk-forward (`python backtester.py --walkforward`, `WF_SPLIT_DATE=2014-01-01`) representing the legacy per-cycle Claude behavior. NOTE: if `backtester.py` does not currently model the Claude/`decide_batch` overlay or its `halt_trading`, state that explicitly — then the live A/B below is the real measurement and the backtest delta is ~0 by construction.
2. **Treatment (Claude DISABLED):** same walk-forward with the macro `halt_trading` overlay forced off (env `CLAUDE_INVOCATION_MODE=disabled`).
3. **Report:** OOS Sharpe, Sortino, CAGR, MaxDD
---

## N-030 — AIS Hormuz auto-renew / airline macro block maintenance

**Priority:** HIGH — runs before market open
**Owner:** macro agent
**Budget:** minimal — web fetch only, no API calls beyond data retrieval

Check current tanker transit status at Strait of Hormuz:
1. Fetch latest AIS data (OpenSky vessel count proxy at Hormuz chokepoint, same method as MAC-AIS-002).
2. Compare to 4-week baseline. Compute avoidance ratio.
3. Decision rule:
   - avoidance >= 35% (transit still suppressed): append a new dated section to `agents/agent_macro_log.md`:
     ```
     ## 2026-06-12 — MACRO_GATE — Hormuz airline block renewed
     - DAL bearish — jet-fuel cost spike from Hormuz closure; sector sell bias
     - LUV bearish — jet-fuel cost spike from Hormuz closure; sector sell bias
     - UAL bearish — jet-fuel cost spike from Hormuz closure; sector sell bias
     ```
   - avoidance < 35% (transit resuming): write nothing. Existing 2026-06-11 block expires at midnight June 13 via 48h cutoff. Airlines unblocked automatically.
4. Log decision to `agents/agent_macro_log.md` under the dated section.

**Why 48h auto-expiry matters:** `_load_macro_biases()` only reads sections dated within the last 48h. No code change needed — the block dies unless renewed.

---

## N-031 — Bluesky follow-graph expansion from conflict seed accounts

**Priority:** HIGH
**Owner:** macro/overnight agent
**Budget:** Bluesky public API only — no API cost

Two coordinator-seeded accounts are Telegram aggregators that break conflict news pre-headline:
- `shipwreck75.bsky.social`
- `vcdgf555.bsky.social`

**Task:**
1. Fetch the full follow list for both accounts via `app.bsky.graph.getFollows` (unauthenticated, paginate all results).
2. For each followed account: fetch profile, check follower count and recent post content for conflict/geo/oil keywords.
3. Any account with follower_count >= 1000 AND recent posts matching conflict/geo terms → add to `data/bluesky_credible_accounts.json` with `status: "PENDING_REVIEW"` and `discovery_via: "follow_graph"`, `source_handle: "shipwreck75.bsky.social"` or `"vcdgf555.bsky.social"`.
4. Flag the top 10 candidates (by follower count + keyword density) in `agents/agent_macro_log.md` under a `## 2026-06-12` section for coordinator review.

**Why:** The other coordinator-seeded accounts from prior sessions were not saved. Follow-graph breadcrumbing from these two will recover them and expand the conflict signal network. These accounts source from reputable Telegram channels — their follow graph likely contains other Telegram aggregators and primary sources.

**Acceptance:** At least 5 new PENDING_REVIEW accounts added to credibility DB.
 above.
4. Walk-forward (split 2014-01-01; IS 2010–2014, OOS 2014–2026). Report per pair and combined portfolio: trade count, win rate, Sharpe (annualized), Sortino, max DD, avg R:R.
5. **Acceptance gate:** combined OOS Sharpe > 0.74 (current best pair) AND trade count > 50 in OOS period AND max DD < 20%.
6. If accepted: write a concrete implementation spec (what changes in `forex_bot.py`/`forex_layer.py` to switch from D to H4 candles + session filter). Do NOT implement — write the spec to `agents/agent_quant_log.md` tagged `NIGHT_FOREX_H4`.
7. If rejected: explain why and propose next alternative (H1? momentum instead of MA-cross?).

### Decision rule
- Beats gate → quant writes spec → coordinator approves → codebase agent implements → backtest to confirm
- Fails gate → quant proposes alternative and queues it as N-030

_PENDING_BACKTEST — do not modify forex_bot.py until coordinator approves a score-backed spec._

**N-031 AMENDMENT — Independent validation required before signal promotion:**

Both seed accounts are currently PENDING_REVIEW. Before any account (seed or discovered) is granted signal access, validate independently:

1. Pull post history for the account (last 90 days via `app.bsky.feed.getAuthorFeed`, paginate).
2. Extract posts with conflict/geo/market keywords. Timestamp each.
3. Cross-reference against price action (XAU_USD, CL, relevant equity) at T+0, T+1h, T+4h after post.
4. Compute hit rate: % of posts where price moved in the implied direction within 4 hours.
5. Acceptance gate: hit_rate >= 55% on >= 10 qualifying events → promote to `status: "ACTIVE"`. Otherwise stays PENDING_REVIEW with hit_rate logged.

Do NOT promote based on follower count, recency, or recommendation alone.

---

## N-032 — GLD September deep OTM call structure: Warsh/Hormuz convergence thesis

**Priority:** HIGH — time-sensitive setup (entry window is now, while gold suppressed)
**Owner:** quant-analyst
**Budget:** Sonnet, within $6/session cap

**Thesis:** Two catalysts converging before November 2026 elections:
1. Hormuz reopens → petro-state gold selling stops (supply ceiling removed)
2. Warsh announces trimmed mean PCE adoption → rate cut telegraphed → real rates reprice (demand surge)

Political forcing function: rate cut must land before November elections to matter. Hard deadline = September action at latest.

**Task:**
1. Pull current GLD price and September options chain (strikes, premiums, IV). Use yfinance or Alpaca data.
2. Model three scenarios for deep OTM September calls (strikes ~10-20% OTM from current suppressed price):
   - Scenario A: Hormuz reopens only (partial catalyst)
   - Scenario B: Warsh trimmed-mean announcement only (partial catalyst)
   - Scenario C: Both simultaneously (maximum violence — gap move)
3. For each scenario: estimate gold price target, resulting call value, payoff multiple vs premium paid.
4. Recommend: strike, expiry, position size relative to account equity, max premium to pay.
5. Note IV context: is current IV elevated (war premium) or suppressed (downtrend)? This affects entry timing.

**Output:** Options structure recommendation to agent_night_queue.md with quant justification.
**Acceptance gate:**
---

<!-- P0_URGENT | 2026-06-12 -->
## N-033 — P0 URGENT — XAU_USD second-touch bypass during geo_spike (quant-analyst)
**Priority:** P0 — deploy tonight if backtest passes
**Context:** The DXY filter bypass during geo_spike (N-027) is live and working. The remaining blocker is `has_second_touch()` in forex_bot.py line 736: `if not has_second_touch(sigs, i, sig): return "no second touch (first approach)"`. During an active geo_spike_window, this filter blocks entry even when gold is in a strong directional move — which is exactly when a momentum entry is correct.
**Task:**
1. Backtest XAU_USD with second_touch bypass active during geo_spike_window (same _in_spike_window() check already in the scan path). Use existing forex_backtester.py walk-forward infrastructure. WF_SPLIT_DATE = 2014-01-01.
2. If OOS Sharpe improvement >= 5% vs current (3.586 baseline from N-027): deploy immediately, log as DEPLOYED, restart forex bot via poison pill.
3. If improvement < 5%: log as COORDINATOR_REJECTED with alternative recommendation.
**Pre-approved deploy mandate:** Coordinator authorizes direct deploy if gate passes. Do not wait for human review.

---

<!-- P0_URGENT | 2026-06-12 -->
## N-034 — P0 URGENT — macro_risk calibration for futures layer signal (quant-analyst)
**Priority:** P0 — deploy tonight if backtest passes
**Context:** On 2026-06-12 the futures layer entered SSO (2x long S&P, 70 shares) and TQQQ (3x long QQQ, 60 shares) with rationale "Low macro risk (0)" and "Very low macro risk (0)". This occurred during active Iran/Middle East tensions, an intraday market reversal, and a +2% gold spike — none of which registered as macro risk > 0. The macro_risk = 0 reading is clearly miscalibrated for the current geopolitical environment.
**Task:**
1. Read futures_layer.py and trade_decider.py — find the macro_risk scoring function/path.
2. Identify why Iran tensions + gold spike + Middle East risk are scoring 0.
3. Propose a fix: geopolitical events with score >= 5 in macro_sentinel should add +30-50 to macro_risk, blocking leveraged long ETF entries (SSO, TQQQ, UPRO) when macro_risk > 40.
4. Backtest the proposed threshold against the futures layer signals. If OOS Sharpe stable or improved: deploy with pre-approved mandate.
5. If backtest shows degradation: log alternative and escalate.
**Pre-approved deploy mandate:** Coordinator authorizes direct deploy if gate passes.
