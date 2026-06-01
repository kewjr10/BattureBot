# Weekend Brief — Sunday 2026-05-31

**For:** market open Monday 2026-06-01
**Compiled from:** `agent_quant_log.md` (5 WEEKEND_RESEARCH runs) + `agent_night_queue.md` (macro, SpaceX, Canada, Monday setups) + verified code in `macro_sentinel.py`.
**Status of everything below:** PENDING_REVIEW. No live files, config, orders, or watchlist were changed. Nothing here is approved to act on.

---

## TL;DR (read this, then the sections that matter)

- **No actionable entry Monday.** Canonical scorer shows **nothing ≥ 7.80**; no SWING/HOLD trigger fired. Binding constraint is the VolRatio ≥ 1.5 volume gate — nothing had a volume surge.
- **Whole book is at/near ATHs into a NFP + AVGO-earnings week with weak midterm-June seasonality.** Disciplined posture: smaller size, let Friday's NFP clear before adding. **Zero HIGH_CONVICTION entries** across all weekend research.
- **Biggest finding is not a trade — it's a defect:** two contradictory "SWING" definitions live in the repo (trend-following vs BB mean-reversion). The validated edge is the *momentum* one; CLAUDE.md describes the *other*. **Needs coordinator decision before any SWING work ships.**
- **Confirmed edge:** the SWING volume-confirmation filter is real and large OOS (PF 1.23 → 5.89, Sharpe 0.45 → 2.27). It validates the *existing* `SWING_VOL_FILTER = True` default — **no change required.**
- **5 new institutional data sources shipped** to `macro_sentinel.py` and already feed the trade_decider LLM prompt. A yfinance cache fix also silently restored two broken production fetchers.

---

## 1. Monday trade setups

**Canonical scorer (the one that gates entries): nothing actionable.**
- As of the 5/22 close (data ~1 week stale), **nothing scored ≥ 7.80** and **no SWING or HOLD trigger fired.**
- Watch tier 6.0–7.79: GS 7.0, LLY 7.0, DAL 7.0, AAPL 6.5, GOOGL/AMZN/UNH/MU 6.0.
- **Why nothing clears:** the **VolRatio ≥ 1.5 volume gate** is binding. GS/LLY/DAL each earned the bull stack + MACD + RSI band but had no volume surge on the 5/22 bar (max VolRatio in the whole watchlist was ADSK 1.33). The +2.0 volume component is the difference between 7.0 and 7.8+.
- Market is in **trend mode** (ADX>30 / RSI>65 on many names) — structurally incompatible with BB-mean-reversion SWING entries, consistent with zero triggers.

**Macro-scan technical candidates (yfinance pull, NOT the canonical scorer — treat as watch-only):**
| Name | Setup | Note |
|---|---|---|
| **GOOGL** | RSI 35 dip-in-uptrend (+9% above MA50, +27% above MA200) | Strongest of the three; thematic SpaceX footnote. **But canonical scorer has it at only 6.0** — reconcile before believing the RSI read. |
| **SBUX** | RSI 30.2, oversold bounce on rising MA50 — textbook BB mean-reversion | **Downgraded:** only setup with a real Canada/consumer headwind. Smaller size, tighter invalidation. |
| **GEV** | RSI 38.8, AI-power continuation; watch MA50 reclaim ~$1,001 | Insulated from Canada; HOLD layer. |

> **Tension to resolve:** the canonical scorer (stale to 5/22, nothing ≥ 7.80) and the macro scan's oversold RSI flags disagree. The data is stale and the two engines use different logic — **do not size off the RSI scan until refreshed data runs through the canonical scorer.**

**Sizing guidance:** if anything triggers intra-week, half-size into the NFP/AVGO gauntlet. No name is a green light pre-Friday.

---

## 2. Key macro context — week of Jun 1–5

| Day | Event | Relevance |
|---|---|---|
| Mon Jun 1 | ISM Manufacturing PMI (May) | Soft print pressures cyclicals/energy |
| Tue Jun 2 | JOLTS (Apr) | Labor-demand tell ahead of NFP |
| **Wed Jun 3** | **AVGO earnings AFTER CLOSE** | ⭐ On watchlist, at ATH. Binary. **AI-capex bellwether for the whole semi sleeve (NVDA/AMD/SMH/MU).** Do NOT initiate ahead of the print; re-evaluate the reaction for a SWING fade or HOLD continuation. |
| Fri Jun 5 | **Nonfarm Payrolls, 8:30 ET** | ⭐⭐ Week's dominant catalyst; sets rate-cut odds into mid-June FOMC. |

**Canada "recession" — premise correction (most important macro item):** The recession framing does **not** hold up. Q1 2026 GDP −0.1% annualized is a *flat QoQ* print magnified by annualization; economists call it "trade-induced" and "likely already over," with Q2 tracking a rebound **led by oil & gas activity.** BoC has **held at 2.25% for four straight meetings**; June 10 base case is **HOLD, not a cut.** USD/CAD ~1.38 is modest and range-bound, driven more by the Fed than the BoC. **This is a soft, contested growth wobble — not a risk-off regime change.** Do not trade a "BoC dovish pivot / deepening recession" narrative.
- Only clean watchlist expression: **MPC** (weak CAD → cheap WCS heavy-crude feedstock → wider crack spreads). Modest, conditional tailwind.
- **SLB** is the most *negatively* exposed (direct Canadian OFS revenue + capex-lag thesis weakens on soft oil).

**SpaceX IPO — NOT HIGH_CONVICTION.** SPCX expected ~Jun 11–12 at ~$1.75–2T. Proxies (DXYZ/XOVR) trade at premium-to-NAV and XOVR has *underperformed* despite hype — the re-rate may be partly priced. Only watchlist-eligible expression is **GOOGL** (~7% legacy stake — a headline footnote, not a sizing thesis). Source thread was unverifiable (reddit blocked). **Monitor the listing; do not chase proxies.**

---

## 3. Backtest findings

**A. Confirmed edge — SWING volume-confirmation filter (validates existing default, no change needed).**
Walk-forward, split 2014-01-01, on the now-fixed scale-invariant metrics:

| OOS metric | No filter | VolRatio ≥ 1.5 |
|---|---|---|
| Win rate | 58.3% | **71.8%** |
| Profit factor | 1.23 | **5.89** |
| Sharpe (ann.) | 0.45 | **2.27** |
| Max drawdown | −36.0% | **−18.3%** |

Removing the filter collapses OOS PF to ~1.2 (a loser after costs). OOS win rate *rises* IS→OOS — opposite of the overfit signature. **This confirms `SWING_VOL_FILTER = True` (backtester.py:69) is correct as-is.** Caveat: IS metrics are contaminated by pre-2014 Stooq split-adjustment fat tails — weight OOS only. Trade-count non-monotonicity (signal-days cut 49% but executed trades rise) is sim capital-slot path dependence — directionally supportive but treat exact magnitudes as provisional.

**B. QC parameter sweep — entry threshold is the dominant lever (PENDING_REVIEW).**
- Mean Sharpe by MIN_SCORE: **7.0 → 0.375**, 7.5 → 0.242, 8.0 → 0.221 — monotonic. The **live `MIN_SCORE = 9.0` sits above the entire tested grid and is very likely over-gating.**
- Best combo passing the overfit check: **MIN_SCORE 7.0 / ADX_TREND 25 / ATR 2.5×** (full Sharpe 0.499; OOS 0.557 ≥ IS 0.358). Most regime-stable alternative: **7.0 / 30 / 1.5**.
- **Honest limits:** absolute Sharpe is low (~0.4–0.5, ≈ buy-and-hold SPY); **PSR < 20% on every cell** — none is a high-confidence positive Sharpe. Much of the 7.0>9.0 gain is added beta, not alpha. **Must be re-validated in `backtester.py` on the Stooq feed before going near live.**

**C. Threshold confusion to flag.** Three different entry thresholds are live in the repo: **backtester 7.80**, **quantconnect_swing.py `MIN_SCORE = 9.0`**, and the task-assumed 7.5. None agree. Reconcile.

---

## 4. New data sources (SHIPPED to `macro_sentinel.py`; scoring use is PENDING_REVIEW)

Five free, no-key institutional fetchers added and **verified wired** into `get_signal_block()` (dispatch at lines 3088–3116). They JSON-serialize into the trade_decider LLM prompt, so they **already flow into Claude's decision reasoning** — no scoring-path edit was made. `signal_cache.json` now writes **25 keys (was 20)**.

1. **`fetch_short_interest`** — FINRA Reg SHO daily short-volume ratio + 5d trend; flags squeeze-fuel / light-shorting.
2. **`fetch_analyst_ratings`** — yfinance upgrades/downgrades + rec-momentum (the reliable leg).
3. **`fetch_credit_regime`** — HYG/LQD credit-spread proxy, VIX term structure, DXY → RISK_ON/NEUTRAL/RISK_OFF.
4. **`fetch_iv_rank`** — per-symbol IV percentile, self-bootstrapping `data/iv_history.json`. **Still BOOTSTRAPPING — needs ~20 daily runs to produce real ranks.**
5. **`fetch_fed_communications`** — federalreserve.gov RSS, hawkish/dovish lexicon, detects FOMC minutes/Beige Book.

**Bonus production fix:** `_ensure_yf_cache()` detects and wipes a corrupt yfinance sqlite cache. The cache had been silently breaking **every** yfinance fetcher — `fetch_unusual_options_flow` and `fetch_earnings_calendar` were returning empty. Fix restored both.

---

## 5. QC strategy findings (community-strategy batch)

10 strategies backtested on QC Cloud, 2015–2024. **No HIGH_CONVICTION promotions — every Sharpe ≤ 0.47, every PSR < 10%.** These are idea-screens, not validated edges (single-pass, no walk-forward, QC feed ≠ Stooq).

- **Best risk-adjusted: #7 20d-high breakout** (Sharpe 0.418, **highest PSR 9.5%, lowest MDD 12.2%**, PL 1.94) and **#10 TAA / SPY>12m-SMA→TLT** (Sharpe 0.466 — but essentially long-SPY-with-a-trend-filter, not alpha).
- #5 Sector rotation: highest CAGR (11.1%) but 35% DD and PL < 1 — beta + concentration, not robustness.
- Mean-reversion family (#2/#8/#9): high win rate (71–80%), poor-to-negative risk-adjusted return. #2 unprofitable after costs.
- **Proposed next step:** promote **#7 breakout** and **#10's trend filter** to a proper walk-forward run in `backtester.py`; drop #2 as-is; re-spec #4 (it was only a calendar proxy, no real earnings feed).

---

## 6. Open items — coordinator decisions needed before acting

1. **🔴 Reconcile the two SWING definitions** (highest priority). `_build_swing_calendar` (ADX>25, trend-following) carries the validated edge; `morning_scan._check_swing_row` (ADX<20, BB mean-reversion) is what scores live candidates, and CLAUDE.md labels SWING as mean-reversion. **Live candidates may be scored with the opposite logic to the backtested edge.** Decide which is canonical and align them.
2. **MIN_SCORE 9.0 → ~7.0?** Sweep says the live threshold over-gates, but absolute Sharpe is weak and PSR low. **Do not change off the QC run alone** — requires a confirming `backtester.py`/Stooq walk-forward + sign-off.
3. **Review the `backtester.py` harness edits.** This weekend's runs edited `backtester.py` (added `compute_trade_metrics`, wired `--walkforward` in `__main__`, fixed the `vol_filter` gate). Agent states `run_backtest()` behavior is unchanged, but these are edits to the source-of-truth backtester — coordinator should confirm/keep.
4. **Numeric weights for the 5 new signal fields** in the deterministic scorer (currently LLM-contextual only). Live scoring-path change → needs sign-off.
5. **DELL watchlist proposal** — ~40% after-hours earnings pop 5/29; proposed as a SWING post-pop-fade candidate. Caveat: re-listed 2018, so pre-2014 WF in-sample window is thin. Needs backtest validation before add.
6. **Promote QC #7 breakout / #10 trend filter** to walk-forward in `backtester.py`.
7. **Data hygiene:** CSVs stale to 5/22; 10 watchlist names (ETFs XLF/XLE/XLV/SMH/QQQ/IWM/USO + SNOW/IPAR/COTY) have no CSV and can't be scored. Refresh + add coverage.
8. **Run the macro agent daily** so `data/iv_history.json` accumulates and IV-rank leaves BOOTSTRAPPING.

**Risk-discipline flags (not entries):** hold SLB/MPC/EQT at wait-for-trigger and **strictly honor the Brent-<$80 invalidation** — the soft-oil base case (WTI ~$68) raises trip odds; SBUX carries an added Canada-consumer headwind (smaller size, tighter stop).
