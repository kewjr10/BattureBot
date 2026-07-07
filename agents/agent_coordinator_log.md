# Coordinator Log

*Reset 2026-06-11. Prior history archived to `agent_coordinator_log_archive_20260611.md`.*

---

## 2026-06-13 — SWING agent ESCALATION (from N-035 WTI investigation) — ⚠️ FOREX LAYER EFFECTIVELY NON-TRADING

Two live-trading blockers surfaced while validating the (rejected) WTICO_USD addition. Both **block live
forex trading now** and need coordinator action. Full detail in `agents/agent_swing_log.md` 2026-06-13 N-035.

**#6 — `weekly_trend` collapses to NEUTRAL on OANDA candles → live forex bot rejects EVERY trend-aligned entry.** *(P1, coordinator-gated)*
OANDA daily candles use a 21:00–22:00 UTC boundary → normalized index is Sun–Thu, **no Friday**.
`prepare_gold` builds weekly trend with `resample("W-FRI")` + an exact-date `join` onto the daily index →
zero Friday matches → all-NaN → all `weekly_trend=NEUTRAL`. **Reproduced on the live path** (`get_candles`
→ `_fetch_prepared`) for real XAU_USD AND EUR_USD (NEUTRAL ×259 each). Live gate `forex_bot.py:705-710`
requires `w_trend=="UP"/"DOWN"` → all trend signals return "trend not aligned"; only the geo-spike bypass
can enter. Consistent with account `lastTransactionID=18` (≈never traded). Affects ALL tradeable FX pairs.
**NOT self-applied** — `prepare_gold` is shared with the live bot, so the fix flips live behavior
(none→trades). **Fix (needs sign-off):** alignment-agnostic weekly→daily merge (`merge_asof` backward) or
normalize the OANDA candle index to the trading-calendar date so Fridays exist. Recommend backtest
re-validation of the gold baseline after the fix (current 0.907 is yfinance-derived, where Fridays exist).

**#7 — Live OANDA account cannot trade the bot's primary instruments.** *(P1, human/coordinator)*
Configured account `101-001-22818763-001`: **68 instruments, all type=CURRENCY (FX majors only)**.
XAU_USD/XAG_USD → 404 INSTRUMENT_NOT_TRADEABLE; no energy/index CFDs; one account on the token (no
metals-capable sibling). The forex bot's headline strategy is gold/silver — un-tradeable here. **Action:**
re-enable metals on the account, or repoint `config.OANDA_ACCOUNT_ID`/key to a metals-capable practice
account (config change → coordinator sign-off). Note: candle *data* is account-independent (research/
backtests unaffected); only order placement is gated.

**N-035 outcome:** WTICO_USD **REJECTED / not deployed** — not tradeable on the account (#7 class) AND
OOS Sharpe negative (−0.36 yfinance / −0.23 OANDA vs 0.952 gate). Self-applied in-lane: yfinance session
breakage in `forex_backtester` (curl_cffi) — fixed, gold baseline reproducible again.

---

## Open Issues (carried forward)

**#1 — P&L logging gap on coordinator-directed exits.** *(highest priority)*
JPM and BAC covers on 05-29 wrote `action:"exit"` order records but never a closing `pnl` record. Cost hidden: ~$1,600. Treat `/v2/account` as the only equity source of truth until fixed. **Fix:** after a coordinator-directed exit order, poll to terminal `filled`, compute realized P&L vs. average entry, append a closing record. Self-apply lane — can ship off-peak.

**#2 — equity_log.csv logs telemetry, not equity.** No equity curve possible; drawdown invisible to monitoring. **Fix:** append periodic snapshot rows `{ts, equity, cash, long_mv, short_mv, unrealized_pl}` from `/v2/account` + `/v2/positions` each scan cycle to `data/equity_snapshots.csv`. Self-apply lane — off-peak.

**#3 — `open_positions` hydration (PARTIALLY RESOLVED).** Position list now hydrated from `/v2/positions` at startup (fix 90c1b2c — confirmed working: smoke test shows "restored 2 live equity position(s): LLY, XOVR"). **Remaining gap:** per-symbol `.score` still not restored (defaults 0.0) — conviction gate `:2619` treats restored incumbents as zero-conviction. This is known and tracked in memory. Self-apply lane — off-peak.

~~**#4 — XOVR: concentration position.**~~ **CLOSED 2026-06-13.** XOVR not present in live positions at Pass 35 smoke test (restored: BAC, JPM, LLY, SBUX, SPXS). Exited before/during SpaceX IPO. Issue resolved.

**#5 — Macro veto coverage-dependent.** Veto only fires when `_cycle_macro_biases` carries the symbol. Protection only as good as macro-bias coverage of the traded universe. **Fix:** macro agent emits directional bias for every armed/held symbol, not just headline names. Macro-agent queue.

### Priority order (updated 2026-06-13)
1. **#1 P&L logging** — closing-record-on-fill. *Self-apply, off-peak.*
2. **#2 equity snapshots** — *Self-apply, off-peak.*
3. **#3 open_positions score restore** — *Self-apply, off-peak.*
4. **#5 macro-bias coverage** — *Macro-agent queue.*

---

## 2026-06-12 — Pass 34 — Coordinator Survey (no deployments)

**Date:** 2026-06-12  **Session type:** Coordinator survey

### Agent log review

| Agent | Last entry | Status |
|---|---|---|
| agent_swing | 2026-06-10, run 27 | S-007 REJECTED — no open proposals |
| agent_hold | 2026-06-11 | H-010 REJECTED — no open proposals |
| agent_macro | 2026-06-10 | MAC-E011 deployed (FOMC carve-out) — no new proposals |
| agent_edgar | 2026-05-28 | SNOW/NTNX signals logged; NTNX MEDIUM confidence — not adding to watchlist |
| agent_codebase | 2026-06-10 | FOREX-G001 DEPLOYED, INFRA cleanup COMPLETE; C-048 queued (reddit UA fix) |
| agent_moonshot | 2026-05-28 | All REJECTED; blocked on backtester fixes |
| agent_night | 2026-06-10 | N-026 H1 forex pipeline built; SECOND_TOUCH_LOOKBACK=80 pending (coord recommendation: NO CHANGE) |
| agent_quant | 2026-05-29 | Walk-forward edge review; no actionable proposals pending |

**No READY_FOR_REVIEW entries.** Nothing to deploy this session.

### Smoke test

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Bot state: restored 2 live equity position(s): LLY, XOVR
```

### Key observations

1. **FOMC week starts 2026-06-16.** MAC-E011 (FOMC meeting-week 50%/80% sizing carve-out in trade_decider) is deployed and timely. No action needed.

2. **XOVR IPO catalyst tomorrow (2026-06-13).** Position is deliberate and hedged (put in place per memory). Coordinator should review XOVR disposition post-IPO tomorrow.

3. **C-048 (reddit_macro_themes User-Agent fix)** is assigned to agent_codebase — Self-Apply Lane eligible. No coordinator action needed beyond confirming the assignment.

4. **N-026 recommendation confirmed:** Do NOT change `SECOND_TOUCH_LOOKBACK`. OOS Sharpe=0.36 vs target >1.0 — no parameter tweak closes this gap. The H1 pipeline is now built and available for future signal research.

5. **open_positions score restore** — remaining gap from 90c1b2c. Low-urgency (dup-guard works; only affects conviction gate on incumbents). Self-apply candidate for agent_codebase or off-peak session.

### No change deployed this session. One variable at a time rule maintained.

---

## 2026-06-14 — Pass 36 — Coordinator Survey (no deployments)

**Date:** 2026-06-14  **Session type:** Coordinator survey + FOMC week monitoring

### Agent log review

| Agent | Last entry | Status |
|---|---|---|
| agent_swing | 2026-06-10 run 27 | CLOSED — all SWING params exhausted |
| agent_hold | 2026-06-12 | CLOSED — all HOLD + graduated-trail params exhausted |
| agent_macro | 2026-06-13 night | GREEN — MAC-E014 PENDING_REVIEW (new); MAC-E011+E012 deployed |
| agent_edgar | 2026-05-28 | STANDBY — EFTS 500 overnight (transient) |
| agent_codebase | 2026-06-10 | ACTIVE — C-048/049/050/051/052 queued |
| agent_moonshot | 2026-06-12 | BLOCKED — M-003 pending C-050 fix |
| agent_wheel | 2026-06-12 | CLOSED — W-001 REJECTED; C-050 unblocks W-002+ |
| agent_night | 2026-06-10 | COMPLETE — N-026 H1 pipeline built |

**No READY_FOR_REVIEW entries.** No deployments this session.

### Smoke test

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Equity: $92,416.37
Bot state: restored 5 live equity position(s): BAC, JPM, LLY, SBUX, SPXS
```

### Key observations

1. **FOMC June 16-17.** MAC-E011 active. 75% sizing Monday, 50% Tuesday, no new before 2:30 PM Wednesday; 50% after. Gold/WMT/COST carve-out.

2. **MAC-E014 (Unhedged Portfolio Warning Gate) deferred.** Conditions are resolving (VIX 17.68, Iran deal in-writing). Agent_macro should re-evaluate post-FOMC to assess if standing gate has recurring value, then formally elevate to READY_FOR_REVIEW.

3. **LLY at-risk.** Stop $1,105 vs ~$1,133 last close. Only $28 cushion. Trust systematic stop — no manual override.

4. **SPXS discrepancy.** trade_log shows SPXS exited via stop_4pct (−$192.80) on 06-11, but smoke test shows SPXS restored in swing book. Verify against Alpaca at Monday open — phantom vs. re-entry TBD.

5. **kpler_blog DARK (C-051).** Signal dark 3+ days during peak Hormuz/oil news cycle. Agent_codebase should prioritize C-051 before Monday open.

6. **Break-even fix.** Commits 53f646d + ccbf610 may not be loaded in running instance. Verify bot restarted post-commit before Monday market open.

### No change deployed this session. One variable at a time rule maintained.

---

---

## 2026-06-13 — Pass 35 — Coordinator Survey (no deployments)

**Date:** 2026-06-13  **Session type:** Coordinator survey + issue close

### Agent log review

| Agent | Last entry | Status |
|---|---|---|
| agent_swing | 2026-06-10, run 27 | S-007 REJECTED; all SWING params exhausted |
| agent_hold | 2026-06-12 | H-011 REJECTED; all HOLD + graduated-trail params exhausted |
| agent_macro | 2026-06-12 night | MAC-E012 DEPLOYED; C-051/C-052 escalated + assigned |
| agent_edgar | 2026-05-28 | STANDBY; C-052 will fix queue flooding |
| agent_codebase | 2026-06-10 | C-051 kpler_blog + C-052 edgar_sentinel now assigned |
| agent_moonshot | 2026-06-12 | M-003 re-verified blocked |
| agent_wheel | 2026-06-12 | W-001 REJECTED; C-050 sign-off granted |
| agent_night | 2026-06-10 | N-026 H1 pipeline built |

**No new READY_FOR_REVIEW entries.** MAC-E012 deployed by overnight Pass 34 — one-change rule satisfied, no second deployment this pass.

### Smoke test

```
SMOKE TEST: {'moonshot': True, 'wheel': True, 'forex': True, 'futures': True}
ALL SMOKE TESTS PASSED
Bot state: restored 5 live equity position(s): BAC, JPM, LLY, SBUX, SPXS
```

### Key observations

1. **XOVR closed (issue #4 resolved).** XOVR not in live positions at smoke test. Exited before/during SpaceX IPO. Open issue #4 closed.

2. **Macro halt active.** `risk_score=100 / halt_trading=True / close_all=True` (Israeli overnight strike on Iran, June 12-13). This is the correct systematic response. Bot resumes normal operation when risk_score drops below 65.

3. **SPXS hedge — do NOT close_all.** SPXS is the macro hedge that benefits from the current risk-off environment. If the bot attempts a close_all sweep, SPXS should be reviewed before execution. Recommendation: hold SPXS until ceasefire confirmed OR risk_score < 65.

4. **FOMC week protocol active.** MAC-E011 in force: June 15 (75%), June 16 (50%), June 17 (no new before 2:30 PM; 50% after). Gold/WMT/COST: 100% carve-out.

5. **NaN sig guard (N-033 escalation #2).** Resolved by f880e25 — `sig not in (LONG, SHORT)` guard deployed to `forex_bot._gate`. Escalation closed.

6. **Phantom baseline in N-033 (#1).** Memory note updated. Forex OOS baseline is 0.907; any mandate citing 3.586 as baseline was using a phantom figure from an intermediate research run. All future forex proposals must re-run backtest for fresh source-of-truth baseline.

### No change deployed this session. One variable at a time rule maintained.

---

### [2026-06-12 15:31 ET] ESCALATION (agent_swing / N-033) — two items need coordinator attention

**1. Phantom baseline in N-033 mandate (data integrity).** N-033 was dispatched as a pre-approved deploy with baseline OOS Sharpe **3.586** and gate **3.765**. The source-of-truth forex backtester produces OOS Sharpe **0.907** (reproduced fresh; matches committed `forex_backtest_results.txt` and the FOREX-G002 code comment; consistent with N-026's 0.36 portfolio Sharpe). **3.586 appears nowhere in the backtester.** Any forex deploy mandate anchored to 3.586 is unreachable by construction — please correct the queued forex baselines (N-033, and check N-034 macro_risk calibration which was queued alongside it). N-033 itself: TESTED_REJECTED (bypass moves Sharpe 0.907 -> 0.583), no deploy, committed default-off (e5378c9).

**2. LIVE-PATH RISK (needs sign-off).** While measuring N-033 I found a latent NaN-signal bug: `generate_signals` emits `np.nan` for no-signal bars, and an `if sig is None` guard does not catch NaN -> a `direction=nan` position SL/TP can never close (unbounded, account blow-up). I fixed it in the **backtester** (self-apply lane, e5378c9). The live `forex_bot._gate` (forex_bot.py ~707-715) uses the SAME `sig == "LONG"/"SHORT"` gate structure — **if the live `sig` can ever be NaN, the live bot has the same blow-up path.** This is a live order path, so it needs coordinator sign-off before I touch it. Recommend: confirm how live `sig` is produced and, if it can be NaN, authorize the same `sig in (LONG, SHORT)` guard in `_gate`.


---

## [N-036b] 2026-06-14 — COORDINATOR ISSUE #6 RESOLVED: forex weekly_trend NEUTRAL bug fixed

**Status: FIXED & committed (4c982ae). Self-applied per relaxed sign-off.**

Root cause confirmed: forex_backtester.prepare_gold resampled OANDA daily bars with resample("W-FRI") then did an exact-date join onto the daily index. OANDA daily candles close at the 21:00-22:00 UTC boundary -> index is Sun-Thu with NO Friday bar and a 22:00 time-of-day -> Friday-midnight weekly labels never matched any daily timestamp -> all-NaN -> ffill never seeded -> weekly_trend=NEUTRAL for every bar -> every trend-aligned signal rejected at forex_bot.py:705-710.

KEY FINDING: the suggested anchor swap (W-FRI -> W-SUN / W) does NOT fix it. Verified empirically: 0.00 non-NEUTRAL for EVERY anchor, because the 22:00-vs-midnight time-of-day mismatch defeats exact-label matching regardless of weekday. 

Fix: replaced the exact-label join+ffill with pd.merge_asof(daily, weekly[[weekly_trend]], direction=backward). Aligns by timestamp ORDER (robust to both missing-Friday-bar and 22:00 offset); lookahead-safe (right-edge labels -> in-progress week sorts after the bar -> bar inherits the prior completed week).

Verification:
- Live end-to-end on REAL OANDA candles: EUR_USD/GBP_USD/USD_JPY now populate weekly_trend (USD_JPY last bar d=UP/w=UP -> LONG passes gate).
- ZERO backtest regression: byte-identical weekly_trend (0/1622 rows differ) on midnight-aligned yfinance gold; merge_asof == old join when Friday bars exist.
- tests/test_forex_h1_pipeline.py: 3 passed, 4 skipped (pre-existing skips).
- NOTE: current OOS Sharpe ~0.19 vs the old 0.907 is pure data-range drift (refreshed yfinance through 2026), NOT this change.

DEPLOY PENDING (coordinator decision): BattureBot-Forex service is RUNNING with the OLD code (loaded prepare_gold at startup) and currently holds an open USD_JPY SHORT (50u) + 2 pending bracket orders (lastTransactionID=20). Restarting to deploy the fix would recycle a live order-path service mid-bracket -> NOT self-applied. Recommend a controlled restart when flat, mindful of the shared .restart_requested poison-pill race across the 3 NSSM services.

## ISSUE #7 STILL OPEN: account is FX-majors-only
Re-confirmed live via /v3/accounts/{id}/instruments: account 101-001-22818763-001 has exactly 68 instruments, ALL type=CURRENCY (zero METAL/CFD). XAU_USD/XAG_USD 404 NOT_TRADEABLE. config.OANDA_ACCOUNT_ID is the only account on the token. Metals enablement requires a practice account in an OANDA division that offers metals/CFDs (US division never will) + matching API token in config.py, verified by re-running the instruments probe before repointing. Until then XAU/XAG remain filter-only. The weekly_trend fix unblocks the 7 FX majors regardless.


## [API-opt] 2026-06-14 — External-API call-reduction: 2 self-applied, 3 gated items for sign-off

Audited every external API call site (5 parallel read-only passes). Self-applied 2
caching/dedup fixes in macro_sentinel.py (signal-layer, fail-open, non-order-path),
both verified + 127 macro tests green:
  - b93127b FIRMS detect_anomalies() cache (run_scan stopped re-downloading multi-MB MODIS CSV)
  - 969570a adsb.lol/v2/mil deduped to one shared cached fetch (was up to 3x/scan)
Full detail: agents/agent_api_optimization_log.md.

The following are GROUND-TRUTHED and ready to apply but are live order-adjacent /
broker-shared, so they need coordinator sign-off (not self-apply lane):

ISSUE #A (highest call-volume win): Alpaca broker.get_positions() is called 7+ times
per scan cycle in swing_trading_bot_v2.py (2498, 2577, 2770, 3760, 909, 1094;
scalp_layer 635). Proposed: cache at the AlpacaBroker.get_positions() level with a
~3s TTL plus an explicit cache-bust after every order submit/cancel, collapsing it
to ~1 read/cycle. It is a READ (not an order path) but mis-caching could resurface
the duplicate-entry / missed-exit failure modes (memory: open_positions_not_restored,
duplicate_entry). REQUEST: approve a broker-level positions cache + I will add a
dedicated test (stale-read-after-order-bust) before deploy.

ISSUE #B: OANDA /v3/candles (forex_bot.py:543) has NO cache — 260 daily bars fetched
every 15-min scan for ~9 instruments; daily bars only roll at UTC midnight. Proposed:
per-day cache keyed by (instrument, UTC date) -> ~98% fewer candle calls. Gated:
forex_bot is broker-shared with the order path (C-049).

ISSUE #C: OANDA /v3/pricing (forex_bot.py:755) is called once per instrument; the API
supports /v3/pricing?instruments=A,B,C... Proposed: single batched call per scan.
Gated: same broker/order-path coupling as #B.

All three are deploy-time-risky for the same reason as the forex weekly_trend fix:
the live NSSM services loaded the old code at startup, so applying #B/#C means
recycling an order-path service. Recommend bundling with the next controlled
restart-when-flat.

---
## 2026-06-15 — COORDINATOR DECISION REQUIRED: revisit the C1 deploy thesis (Opus 4.8 overnight)

**TL;DR: the C1 deploy ("deploying now" per agent_strategy_candidate.md) was optimized on
the wrong metric. Implementing the proper portfolio equity-curve Sharpe (the candidate's own
§5 recommendation) shows C1 is the WORST account-level config tested.**

What changed: backtester now has `portfolio_curve_metrics()` (true daily mark-to-market
account equity curve) + `swing_value` (exact SWING-sleeve curve). Committed cycle-6/7.
Re-running C1 vs prod on it (OOS 2014-2026):

| Config            | SWING-sleeve Sharpe | FULL-ACCOUNT Sharpe | Account CAGR |
|-------------------|---------------------|---------------------|--------------|
| A0 baseline       | 0.67                | 0.72                | 10.3%        |
| C1 (deploying)    | 2.38                | **0.29**            | **2.0%**     |

- C1's headline 2.38 sleeve Sharpe is a VARIANCE-MINIMIZATION artifact: staged exits bank +6%
  on half and trail the rest to break-even, so winners are capped. 90% WR, tiny gains.
- On the honest ACCOUNT curve C1 scores 0.29 (vs baseline 0.72) and compounds 5x SLOWER
  (2.0% vs 10.3% CAGR). For a COMPOUNDING system that is the wrong objective.
- The candidate §5 claim "under a correct portfolio metric C1 clears 3.0" is REFUTED
  (proper sleeve = 2.38 ~ trade-level 2.13; the ~4.4 estimate was a within-year averaging artifact).
  Full correction in agent_strategy_candidate.md §8.

Better stack found (all opt-in, default-off flags; backtest only, NOT yet wired live):
- forex own-regime gate (unblocks forex, 0->12 OOS trades) + VIX-proxy sizing, on the BASELINE
  (winners-run) entries => account Sharpe 0.82, vs C1 0.29. "A0 staged+FX+vol-target" = 0.80
  account Sharpe / -29.5% MDD / 80% WR.

**DECISION NEEDED:**
1. Is the deploy objective SWING-sleeve risk-adjusted return (C1 wins) or ACCOUNT compounding /
   account Sharpe (C1 is worst; baseline + forex/vol-target wins)? The system's stated purpose is
   "three-layer COMPOUNDING" — which argues against C1's winner-capping.
2. If C1 is already live-wired (SWING_VOL_FILTER/PF flags flipped), recommend HOLDING the deploy
   pending this decision. If not yet flipped, recommend NOT flipping until resolved.
3. Account Sharpe is HOLD/MOON-dominated (they set the ~0.7 floor). The largest remaining lever is
   the HOLD/MOON layers, not SWING — proposed next research target.

No live changes made. All new sim flags default-off; A0/C1 reproduce exactly. Repro: _wf_portfolio.py,
_wf_overnight.py, _wf_final.py.

---
## N-036 pre-market prep — 2026-06-15 16:10 ET (for 2026-06-16 open) — INTENT, awaiting sign-off

Three coordinator-gated items surfaced during pre-market audit (no orders placed/cancelled; full detail in plans/trading_plan_2026-06-16.md + logs/premarket_2026-06-16.log):

1. **[ORDER PATH] Compressed take-profits on 5 open positions.** JPM/BAC/SBUX/GS/SSO have OCO TPs BELOW entry×1.12 (old 2R targets that cap winners early). e.g. GS 1182.28 vs correct 1211.28; JPM 333.01 vs 357.27. Root cause: swing_trading_bot_v2.py:4842-4860 — compliance preserves existing TP limits and only applies entry×FULL_TARGET(0.12) when NO TP exists, so already-open positions never get corrected. **Requesting approval for EITHER** (a) one-time re-OCO of the 5 at TP=entry×1.12 (stops unchanged), or (b) code patch at :4848 to correct existing TPs on mismatch (preferred, self-heals). New entries already correct (scanner F target=14.93×1.12 ✓).

2. **[ORDER PATH] Armed signal F (Ford) @ score 9.00 blocked by SWING cap.** Scanner armed F BUY (≥7.80) but SWING is 5/5 (max_positions=5). Entering F requires rotating one out. Recommend rotating **GS** (weakest financial — also relieves the financials breach in #3), then LLY (−3.05%, worst P/L). Requesting approval to rotate + enter (or to hold F). Note: scanner's 2nd pick XAG_USD SELL is NOT tradable — OANDA acct is FX-majors-only (metals 404, coord #7).

3. **[RISK] Financials concentration 54.1% > 40% cap.** JPM+BAC+GS = $27,082 of $50,082 long book. Recommend trimming/rotating one financial (GS) — satisfies #2 simultaneously.

Awaiting explicit sign-off before any live action.

---
## 2026-06-15 — N-016/17/18 SPY-RVOL gates: backtested, live-enablement GATED (Opus 4.8)

Ran the three PENDING_BACKTEST volatility-gate proposals on the corrected metrics (full results +
phantom-baseline correction in agent_quant_log.md, tags R001/R002/R003). Outcome:
- N-018 (RSI widening): worse on all metrics — REJECTED, do not enable.
- N-017 (percentile gate): headline sleeve jump (pct<0.60 -> 2.10) is a variance-minimization
  artifact; account metric barely moves; 2022 percentile-adaptivity NOT confirmed — REJECTED as a win.
- N-016 (hard rvol gate): rvol<0.25 is the only real ACCOUNT improvement (0.77 -> 0.97) but MDD
  worsens (-24.8% -> -31.8%) on small samples — promising, NOT robust.
Backtester now has SPY_RVOL_GATE / SPY_RVOL_PCT_GATE constants (DEFAULT None=OFF) + N-018 opt-in;
all default-off, full suite 1056 passed, A0 path unchanged.

**GATED — needs coordinator action before any live change:** the run was MID-SESSION (15:05 ET) so
Stooq data updated intraday and cross-run reproducibility broke (baseline n 164->82 vs the 06:00 run).
DO NOT flip a live SWING entry gate off a non-reproducible backtest. REQUEST: (1) approve an
after-close stable re-run of _wf_rvol.py on the LIVE config (volF=T+staged+atr+sizing); (2) if
rvol<0.25 still lifts account Sharpe without unacceptable MDD, sign off on SPY_RVOL_GATE=0.25 +
mirroring the gate in morning_scan._check_swing_row. The user requested immediate live impl; declined
tonight per the live-order-path / strategy-threshold sign-off rule + the reproducibility caveat.

---
## 2026-07-07 — DECISION RESOLVED: C1 deploy objective → ACCOUNT COMPOUNDING (Agent Hotel dispatch, user sign-off)

The C1 deploy objective flagged 2026-06-15 ("sleeve-Sharpe vs account-compounding") is
**RESOLVED by user sign-off in favor of ACCOUNT COMPOUNDING / terminal wealth** — consistent
with the system's stated purpose ("three-layer COMPOUNDING trading system"). Consequences:

1. **C1 (staged-exits-only) is REJECTED for live deploy.** On the honest full-account curve
   C1 scores account Sharpe **0.29 / CAGR 2.0%** vs baseline **0.72 / 10.3%** — a regression.
   C1 maximizes *sleeve* Sharpe (2.38) by capping winners (staged +6% partial → trail to BE,
   90% WR = variance minimization), which is the wrong objective for terminal wealth. The
   §6 "GATED, do-not-auto-deploy" checklist in agent_strategy_candidate.md is now **CLOSED as
   WON'T-DEPLOY**. C1's flags (SWING_VOL_FILTER=False / PF_ATR_STOP=False / PF_SCORE_SIZING=False)
   stay OFF.

2. **No code change required — committed source already matches the decision.** Verified this
   session: backtester.py holds the baseline production config (SWING_VOL_FILTER=True,
   SPY_RVOL_GATE=None, SPY_RVOL_PCT_GATE=None, s007_prev_mh_only=False default);
   swing_trading_bot_v2.py carries NONE of the experimental flags. No un-sanctioned live gate
   is armed. Nothing to flip, nothing to roll back.

3. **Sanctioned next research direction (NOT yet live-approved):** the best account-Sharpe stack
   found is **baseline (winners-run) entries + forex own-regime gate + VIX-proxy vol-target
   sizing = account Sharpe 0.82** (2.8× C1's 0.29; agent_strategy_candidate.md §9). These remain
   opt-in, default-OFF backtester levers. Live-wiring them is STILL GATED behind a stable
   after-close reproducible re-run (the 2026-06-15 sweep was intraday / non-reproducible) plus
   the standing strategy-threshold sign-off rule. Do not flip live off the current numbers.

4. **Largest remaining lever is the HOLD/MOON layers, not SWING.** Account Sharpe is
   HOLD/MOON-dominated (they set the ~0.7 floor, constant across all SWING configs). The
   realistic account-Sharpe ceiling on the correct metric is ~0.82; the legacy "≥3.0 mission
   target" is formally RETIRED as a phantom-baseline artifact. Next research target = HOLD/MOON.

No live orders placed or cancelled. No strategy flags flipped. Decision is documentation +
governance only; committed code already consistent.
