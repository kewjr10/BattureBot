# Agent HOLD Queue
## Task H-001: Baseline metrics snapshot — COMPLETED 2026-05-28
Run backtester.py and record HOLD layer baseline metrics.
Propose one trailing-stop curve variation.
Follow KAIZEN.md promotion protocol exactly.
RESULT: REJECTED — see agent_hold_log.md 2026-05-28 entry.
BASELINE: Sharpe=0.2008 CAGR=901.94% DD=28.7% WR=55.9% HOLD_WR=86.3%

## Task H-002: HOLD_MIN_SCORE gate — COMPLETED 2026-05-28
RESULT: REJECTED — Sharpe -13.1%, CAGR -21.1%, DD +5.7pp. Score gate removes early
inflection-point entries (the generational compounders). Wrong lever. See log.

## Task H-003: HOLD_SPY_BEAR tightening — COMPLETED 2026-05-28
RESULT: REJECTED — Sharpe -13.0%, DD +18.0pp, CAGR -0.6%. Tighter macro exit triggers
10 fewer HOLD_TRAIL exits (cuts winners early) and floods system with +232 SWING trades.
The HOLD layer's long-duration profile IS the DD control. See log.

## Task H-004: ATH_BREAKOUT vol_ratio gate tightening — COMPLETED 2026-05-29
RESULT: REJECTED — Sharpe +6.2% but CAGR -5.2%, DD +3.6pp, HOLD WR -7.9pp, TRAIL WR -9.2pp.
vol_ratio is a lousy filter: low vol (1.8x) = EARLY breakout (better entry); high vol (2.0x+) =
CONFIRMED breakout (chased, more overhang). The 1.8 gate should remain. See log.

## Task H-005: ATH_BREAKOUT RSI ceiling tightening — COMPLETED 2026-05-29
RESULT: REJECTED — Sharpe -7.0%, CAGR -3.7%, DD unchanged. RSI 78-85 band entries are
STRONGER signals (confirmed momentum), not weaker. Pre-check caught RSI discrepancy:
TSLA backtester RSI=76.1 vs hold_classifier RSI=72.4 — tested ceiling 78 instead of 76.
Same structural pattern as H-002/H-003/H-004: filtering any gate removes early winners.

## Task H-006: HOLD_MAX 3 -> 4 — COMPLETED 2026-05-29
RESULT: REJECTED — Sharpe +20.5% (largest improvement seen) but CAGR -14.7%.
Diluting per-position allocation (10%->7.5%) and admitting weaker 4th-best signals
degrades absolute compounding even as risk-adjusted returns improve. HOLD_MAX=3 is
correct for a CAGR-first strategy. See log for full structural analysis.

## Task H-007: HOLD trailing stop width 20% -> 25% — COMPLETED 2026-05-31
RESULT: REJECTED — Sharpe +18.8% (PASS) but CAGR -15.4%, DD +34.6pp (WORST ACROSS ALL TESTS).
Wider stop is NOT an exit improvement — it is a capital-blocking mechanism: positions
stay alive through 20-24% corrections, occupying equity slots and blocking 36 new entries
(124->88 HOLD trades). Freed calendar capacity floods with +233 SWING trades → DD catastrophe.
Trailing stop at 20% is dual-purpose: exit mechanism AND capital recycling mechanism.
Both H-001 (tighten) and H-007 (widen) fail — 20% is the confirmed optimum. See log.

## Task H-008: HOLD_ALLOC 0.30 -> 0.35 — COMPLETED 2026-05-30
RESULT: REJECTED — Sharpe -13.3%, CAGR -17.9%, DD +25.2pp.
Raising HOLD_ALLOC makes MAX_EQUITY_USE more binding, blocking 20 HOLD entries (124→104).
Freed capital floods into 263 SWING trades → DD catastrophe. Same structural pattern
as H-002/H-003. Key insight: at 0.30, MAX_EQUITY_USE is already an active constraint.
BASELINE: Sharpe=0.2008 CAGR=956.08% DD=28.7% WR=56.2% HOLD_WR=85.5% TRAIL_WR=82.4%

## Task H-009: HOLD_ALLOC 0.30 -> 0.25 — COMPLETED 2026-05-30
RESULT: REJECTED — Sharpe -9.4%, CAGR -4.1%, DD +30.7pp.
Confirmed: lowering to 0.25 does admit 20 more HOLD trades (124->144) via capital relief,
but quality degrades (HOLD WR -4.9pp, TRAIL WR -5.0pp) and DD explodes (+30.7pp) from
+397 total trades. HOLD_ALLOC=0.30 is a confirmed local optimum; both ±1 directions fail.
BASELINE: Sharpe=0.2008 CAGR=956.08% DD=28.7% WR=56.2% HOLD_WR=85.5% TRAIL_WR=82.4%

## Task H-011: Graduated trail Tier 2 threshold 100% → 150% — COMPLETED 2026-06-12 (REJECTED)

RESULT: REJECTED. Isolated PRIMARY gate: Sharpe 0.2033→0.1983 (FAIL, −2.4%), CAGR
1172.11%→1127.24% (FAIL, −3.8%), DD 11.2%→11.2% (PASS). HOLD_TRAIL exits dropped
−11 (100→89) with TRAIL WR −2.7pp: positions at 100-150% gain that survive the
wider 15% trail do NOT recover — they continue falling (the 10% trail was correctly
catching rollovers). Full-system reference showed near-pass (+4.1% Sharpe, +3.8%
CAGR) because moonshot/wheel revenue masks HOLD degradation; isolated gate correctly
captures pure HOLD effect. HOLD_TRAIL_TIER2_PCT=1.0 (100%) confirmed optimal.

SELF_APPLIED: HOLD_TRAIL_TIER2_PCT=1.00 named constant (commit 2600506).
Run log: logs/h011_run_2026-06-12.txt.

All graduated trail tier parameters now confirmed optimal (H-SR-001 + H-011).
Full graduated trail parameter space exhausted.

## HOLD Layer Status — 2026-05-31 (updated 2026-06-12)
H-001 through H-009, H-SR-001, H-010, H-011: ALL 12 EXPERIMENTS REJECTED.

HOLD layer is at a CONFIRMED COMPREHENSIVE LOCAL OPTIMUM.
Every parameter dimension tested has failed:
  - Signal filters: H-002 (score gate), H-004 (vol_ratio), H-005 (RSI ceiling)
  - Macro exit: H-003 (SPY_BEAR tighten)
  - Slot count: H-006 (HOLD_MAX 3->4)
  - Trail curve: H-001 (tighten 20->15%), H-007 (widen 20->25%)
  - Capital allocation: H-008 (raise 30->35%), H-009 (lower 30->25%)

NO FURTHER HOLD EXPERIMENTS ARE WARRANTED.
The HOLD layer's full parameter space is confirmed at local optimum:
  - Signal filters: H-002 (score gate), H-004 (vol_ratio), H-005 (RSI ceiling)
  - ADX gates: H-010 (upper 50→55), hold_classifier.py ADX 25-50 range
  - Macro exit: H-003 (SPY_BEAR tighten)
  - Slot count: H-006 (HOLD_MAX 3→4)
  - Trail base: H-001 (tighten 20→15%), H-007 (widen 20→25%)
  - Trail Tier 1 threshold: H-SR-001 (50%→30%)
  - Trail Tier 2 threshold: H-011 (100%→150%)
  - Capital allocation: H-008 (raise 30→35%), H-009 (lower 30→25%)

COORDINATOR ACTION NEEDED: Mark HOLD KAIZEN COMPLETE — all parameter
dimensions including graduated trail tiers are exhausted.
Future improvement requires: new pattern types, external signal integration
(earnings calendar, sector rotation), or cross-layer architectural changes.

## Task H-SR-001: Test graduated trail Tier 1 threshold 50% → 30%  — COMPLETED 2026-06-10 (REJECTED)

RESULT: REJECTED. Isolated PRIMARY gate (MOON_MAX=0 + no-WHEEL): Sharpe 0.2033→0.2165 (PASS,
+6.5%), DD 11.2%→11.2% (PASS), CAGR 1172.64%→1081.98% (**FAIL**, −7.7%, need ≥1149.19%). Lowering
Tier 1 50%→30% smooths returns (Sharpe up) but sacrifices CAGR beyond the 2% tolerance. Full-system
cross-check REJECTED harder (Sharpe 0.43→0.17, DD 4.2%→29.2% — freed-capital cascade, same as
H-007/H-008/H-009). Production HOLD_TRAIL_TIER1_PCT=0.50 confirmed optimal. No production change.
See agent_hold_log.md 2026-06-10 for the full run. Run log: logs/hsr001_run_2026-06-10.txt.

BLOCKER RESOLVED: C-041/C-023 committed by agent_codebase this session (b44fd58 / fa00bdb,
closes C-046). Isolation achieved without code changes (module-global toggles in
kaizen_hold_hsr001.py). KAIZEN TEST reverted to inert in working copy; production value unchanged.

## Task H-010: HOLD ADX upper gate relaxation 50 → 55 — COMPLETED 2026-06-11 (REJECTED)

RESULT: REJECTED. Isolated PRIMARY gate: Sharpe 0.1998→0.2065 (FAIL, +3.4% < +5%),
DD 11.2%→11.2% (PASS), CAGR 1177.49%→1137.77% (FAIL, −3.3% > −2% tolerance).
Full-system reference REJECTED harder (Sharpe −5.5%, DD +9.3pp freed-capital cascade).

Signal days added: +100 (6,019→6,119). HOLD trades decreased 141→138 — ADX 50-55
signals fire on days slots are already filled with higher-scored ADX<50 entries.
HOLD WR improved +1pp, TRAIL WR +2.4pp (ADX>50 entries are individually better
quality), but CAGR cost shows peak-trend entries have less remaining runway — the
compounders enter at ADX 40-50, not ADX 50-55. Mirrors H-004 vol_ratio finding.
HOLD_ADX_MAX=50 confirmed optimal. No production change.

SELF_APPLIED: Added HOLD_ADX_MAX named constant to backtester.py (code health,
behavior-neutral, Self-Apply Lane). Run log: logs/h010_run_2026-06-11.txt.

--- historical (pre-resolution) note retained below ---
STATUS (superseded): BLOCKED_PENDING_C-041 — C-023 DEPLOYED (2026-06-09, coordinator), but MOONSHOT 25×
leverage (MOON_LEVERAGE=25.0) still dominates all backtest metrics (CAGR 7820%, DD 0.0%).
A fresh valid baseline cannot be established until C-041 (MOONSHOT overflow fix) is resolved.
H-SR-001 resumes after C-041 is fixed and deployed. Prior gate values (Sharpe≥0.2108,
DD≤28.7%, CAGR≥936.76%) are PRE-WHEEL and invalid — agent_hold must re-run a fresh baseline
once C-041 is deployed to establish new gate values.

KAIZEN TEST comment added to backtester.py line 89 (not active -- commented out).
HOLD_TRAIL_TIER1_PCT = 0.50 production value unchanged. py_compile PASS. Smoke PASS.
See agent_hold_log.md 2026-06-08 for full session details.

HYPOTHESIS (SR-H-001 from KAIZEN.md backlog): Lowering the Tier 1 gain threshold from
50% → 30% in the graduated trail block protects moderate profits earlier, without the
"cuts winners early" failure mode of H-001 (flat 15% stop). The asymmetric structure
preserves entry protection for positions with <30% gain.

GATE (same as all H-series tests):
  TEST_SHARPE   ≥ 0.2108  (baseline × 1.05)
  TEST_DRAWDOWN ≤ 28.7%
  TEST_CAGR     ≥ 936.76%

KAIZEN STEP 3 — ISOLATE:
  In backtester.py _simulate_one(), change:
    elif _gain_pct >= 0.5:   →   elif _gain_pct >= 0.3:
  This is the ONLY change. HOLD_TRAIL_PCT_MID value (0.15) and HOLD_TRAIL_PCT_HIGH
  value (0.10) are unchanged. C-P-033 constants are now deployed — use them in
  the test variable block (# KAIZEN TEST tag required).

CONTEXT: C-P-033 was deployed this session (2026-06-08). HOLD_TRAIL_PCT_MID and
HOLD_TRAIL_PCT_HIGH are now named constants in backtester.py. The test changes
only the threshold at which HOLD_TRAIL_PCT_MID kicks in (0.5 → 0.3), not the
trail percentage value itself.

BASELINE TARGET (use fresh run — code was changed this session):
  Re-run backtester.py with current production params to establish fresh baseline.
  Expected: Sharpe≈0.2008, CAGR≈942%, DD≈28.7%, WR≈56.2% (WHEEL layer now included).
  Note: WHEEL simulation is now active. Absolute equity values may differ from prior
  H-series baseline runs but the SWING+HOLD metrics should be comparable.

EXPECTED OUTCOME: Proposal flagged READY_FOR_REVIEW or REJECTED per KAIZEN gate.
ROLLBACK: `elif _gain_pct >= 0.5:` — one-character change reversal.
