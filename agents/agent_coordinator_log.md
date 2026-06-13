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
