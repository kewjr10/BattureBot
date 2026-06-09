# Agent SWING Queue

## Task S-001: Baseline metrics snapshot  [COMPLETED — S-002 Run 1 executed 2026-05-30]

## Task S-002 Run 1: SWING_ADX_BREAK 25→20  [REJECTED 2026-05-30]
Result: Sharpe=0.3840, CAGR=304.95%, DD=33.9%, WR=47.9%
Gate: CAGR=304.95% << baseline×0.98=937.16% → FAIL. DD=33.9% > 28.7% → FAIL.

## Task S-002 Run 2: SWING_ADX_BREAK 25→30  [REJECTED 2026-05-30]
Result: Sharpe=0.1758, CAGR=3615.52%, DD=38.0%, WR=66.7%
Gate: Sharpe=0.1758 < 0.2108 → FAIL. DD=38.0% > 28.7% → FAIL. CAGR=3615.52% ≥ 936.96% → PASS.
SWING_ADX_BREAK exhausted — 25.0 is confirmed local optimum (20 and 30 both REJECTED).

## Task S-002 Run 3: SWING_RSI_BUY 45→50  [REJECTED 2026-05-31]
Result: Sharpe=0.2007, CAGR=952.16%, DD=28.7%, WR=56.2%
Gate: Sharpe=0.2007 < 0.2108 → FAIL. DD=28.7% ≤ 28.7% → PASS. CAGR=952.16% ≥ 936.76% → PASS.
Finding: RSI_BUY 45→50 is SIGNAL-INERT — only 5 signal days affected in 33-year backtest.
  SWING filter stack (ADX>25 + EMA + MACD + vol) already ensures RSI>50 on qualifying entries.
  RSI_BUY parameter is functionally redundant in the 45-50 range.

## Task S-002 Run 4: SWING_RSI_BUY dimension — coordinator decision required  [CLOSED — coordinator chose Option C+D, 2026-05-31]
S-002 declared complete. S-003 opened on SWING_BAND_STOP (coordinator Pass 8, 2026-05-31).

## Task S-003 Run 1: SWING_BAND_STOP 0.02 → 0.01  [REJECTED 2026-05-31]
Result: Sharpe=0.2008, CAGR=955.87%, DD=28.7%, WR=56.2% — IDENTICAL to baseline (zero delta).
Gate: Sharpe=0.2008 < 0.2108 → FAIL (no improvement possible when test=baseline).
Finding: SWING_BAND_STOP is stop-inert — fallback path never reached because MIN_BARS=252
  guarantees ATR14>0 at all entries. Dead code under production configuration.
  Testing 0.03 would produce the same zero delta. S-003 EXHAUSTED after 1 run.

## Task S-004 Run 1: MIN_SCORE 9.0 → 8.0  [BLOCKED — 2026-05-31]
STATUS: BLOCKED — structural precondition not met. MIN_SCORE constant does not exist in
backtester.py (verified fresh: bt.MIN_SCORE = False). SWING entry loop has no score gate
(conf_score used only for risk sizing, not entry filtering). Setting bt.MIN_SCORE = 8.0
before _simulate_one would be inert — confirmed by code inspection + Python verification.

COORDINATOR DECISION: Assigned C-021 to agent_codebase (Option A). See agent_codebase_queue.md.

## Task S-004: AWAITING C-021  [BLOCKED — 2026-05-31 run 14]
STATUS: BLOCKED — C-021 (agent_codebase: add SWING_MIN_SCORE + wire entry gate) not yet
completed. Confirmed via fresh grep this session: SWING_MIN_SCORE not in backtester.py,
no C-021 proposal in agent_codebase_log.md.

DEPENDENCY CHAIN:
  1. agent_codebase completes C-021 proposal → PENDING_REVIEW
  2. Coordinator approves + applies wiring to backtester.py
  3. agent_swing opens S-004 Run 2:
     - Baseline: SWING_MIN_SCORE = 7.5 (expected: zero delta from current permissive backtester)
     - Test:     SWING_MIN_SCORE = 8.0
     - Gate: TEST_SHARPE ≥ 0.2108, TEST_DD ≤ 28.7%, TEST_CAGR ≥ 936.76%

See agent_swing_log.md run 14 for full session details.

## Task S-005 Run 1: SWING_TIME_STOP 15 → 12  [REJECTED 2026-06-01 run 15]
Result: Sharpe=0.1783, CAGR=924.14%, DD=32.4%, WR=56.3%
Gate: Sharpe=0.1783 < 0.2108 → FAIL. DD=32.4% > 28.7% → FAIL. CAGR=924.14% < 936.78% → FAIL.
Finding: TIME_STOP=12 INCREASES time-stop exits (379→483, +27.4%) and trade count (+113).
  Positions in days 12-15 include productive trades heading toward SWING_TARGET. Cutting them
  at day 12 destroys capital and inflates trade count with lower-quality entries.

## Task S-005 Run 2: SWING_TIME_STOP 15 → 20  [REJECTED 2026-06-01 run 15]
Result: Sharpe=0.1980, CAGR=615.71%, DD=39.8%, WR=54.2%
Gate: Sharpe=0.1980 < 0.2108 → FAIL. DD=39.8% > 28.7% → FAIL. CAGR=615.71% < 936.56% → FAIL.
Finding: TIME_STOP=20 causes catastrophic DD+11.1pp and CAGR-35.6%. Positions in days 15-20
  are dead money — extending hold allows losses to compound. Time-stop exits decrease (379→288)
  but those extra days are net-negative.
SWING_TIME_STOP = 15 confirmed local optimum (bilateral exhaustion). S-005 EXHAUSTED.

## STRUCTURAL FINDINGS (2026-06-01 run 15) — no tests required

SWING_BB_PER = DEAD CODE: bb_upper, bb_lower, bb_width, upper_touches_60, lower_touches_60
  computed in precompute() (lines 363-421) but NEVER referenced in _build_swing_calendar
  or _simulate_one. SWING_BB_W_EQ and SWING_BB_W_FX also defined but never used.
  Testing SWING_BB_PER would produce zero delta. Assigned C-022 to agent_codebase.

LIVE-BOT TIME_STOP DIVERGENCE: live bot TIME_STOP_DAYS=30 vs backtester SWING_TIME_STOP=15.
  Backtester evidence shows 20 days already causes DD=39.8%. 30-day stop likely worse.
  Coordinator should review whether live-bot TIME_STOP_DAYS should be reduced to 15.

## Task S-004 Run 2: SWING_MIN_SCORE 7.5 → 8.0  [REJECTED 2026-06-01 run 17]
Result: Sharpe=0.2008, CAGR=942.88%, DD=28.8%, WR=56.2% — IDENTICAL to baseline (zero delta).
Gate: Sharpe=0.2008 < 0.2108 → FAIL (zero improvement — signal-inert).
Finding: SWING_MIN_SCORE 7.5→8.0 is SIGNAL-INERT. Only 1 swing signal entry falls in the
  7.5–8.0 score tier across the entire 33-year backtest (out of 6,446 total entries). The
  confluence score distribution is strongly bimodal: 33% cluster below 7.5, 66.6% are ≥8.5.
  The existing SWING filter stack pre-filters entries so nearly all qualified entries have
  high confluence (≥8.5). Testing 8.5 would also be near-SIGNAL-INERT (only 22 entries in
  8.0-8.5 tier). S-004 EXHAUSTED.

## SWING SCOPE STATUS (2026-06-01 run 17) — FULLY EXHAUSTED

All agent_swing parameters exhausted:
  SWING_ADX_BREAK=25:   EXHAUSTED — local optimum (S-002)
  SWING_RSI_BUY=45:     SIGNAL-INERT in 45-50 range (S-002 Run 3)
  SWING_BAND_STOP=0.02: DEAD CODE — ATR gate makes fallback unreachable (S-003)
  SWING_BB_PER=20:      DEAD CODE — BB columns not used in signal/sim (2026-06-01)
  SWING_TIME_STOP=15:   EXHAUSTED — local optimum (S-005)
  SWING_MIN_SCORE=7.5:  EXHAUSTED — bimodal score distribution; 7.5-8.0 SIGNAL-INERT (S-004)

agent_swing scope fully exhausted. Standby until coordinator assigns new testable scope.

## Run 18 (2026-06-02) — STANDBY confirmed
All parameters verified at production values. Smoke test PASSED. Equity $98,294.71 PAPER.
C-P-048 (C-022) and C-P-049 (C-023) still PENDING_REVIEW — no new scope opened.
Potential new scope: SWING_BB_PER squeeze filter (requires coordinator to assign C-P-048 Option B
wiring to agent_codebase, then deploy, then assign S-006 to agent_swing).
No code changes this session.

## Run 21 (2026-06-04) — STANDBY confirmed
All parameters verified at production values. Smoke test PASSED. Equity $98,438.51 PAPER.
Coordinator Pass 16 (2026-06-03) reviewed: agent_swing EXHAUSTED — no new assignments.
Run 20 (overnight) was night-mode research only; no SWING param changes.
C-P-048 Option B and C-P-049 still PENDING_REVIEW — no new scope opened.
No code changes this session.

## Run 22 (2026-06-05) — STANDBY confirmed
All parameters verified at production values. Smoke test PASSED. Equity $96,338.77 PAPER.
Pass 23 (2026-06-05) reviewed: agent_swing STANDBY — no new assignments.
Weekend kaizen (2026-06-05): no SWING-layer strategy changes; datetime deprecation fix at
swing_trading_bot_v2.py:3459 is non-strategy macro-cache timestamp path only.
S-006 (pre-crossover MACD) still OPEN — assigned to agent_quant, walk-forward not yet run.
BP ledger freed 2 phantom reservations (AAPL, XOVR) on init — no action needed from agent_swing.
No code changes this session.

## Run 23 (2026-06-06) — STANDBY confirmed
All parameters verified at production values. Smoke test PASSED. Equity $96,369.71 PAPER.
Pass 25 (2026-06-06) reviewed: S-006 COORDINATOR_REJECTED — `(mh>0)` algebraically identical to
`(ml>ms)`; removing the sign-gate adds zero new signal bars; gated/ungated runs identical (correlation
1.000000). OOS Sharpe 2.53 unchanged. backtester.py retains `macd_sign_gate` as API-compatible no-op.
S-007 candidate noted by coordinator ("replace joint MACD condition with `(mh>prev_mh)` alone for longs,
allowing pre-crossover rising-histogram entries while MACD still negative") — NOT YET assigned to agent_swing.
No code changes this session. Standby until coordinator formally opens S-007.

## Run 24 (2026-06-07) — STANDBY confirmed
All parameters verified at production values. Smoke test PASSED. Equity $96,369.71 PAPER.
Pass 26 (2026-06-07) reviewed: agent_swing SCOPE EXHAUSTED — no new assignments.
C-P-038 DEPLOYED (moonshot phantom-position guard — outside agent_swing scope).
S-007 ("replace `(mh>0 and ml>ms)` with `(mh>prev_mh)` alone") still NOT ASSIGNED to agent_swing.
Pass 27 focus: C-P-077 WHEEL sim — outside agent_swing scope.
No code changes this session. Standby until coordinator formally opens S-007.

## Task S-007: MACD entry — replace joint condition with `(mh>prev_mh)` alone  [ASSIGNED BY COORDINATOR 2026-06-08]

STATUS: BLOCKED_PENDING_C-023 — WHEEL collateral-release bug (backtester.py `_simulate_one`)
corrupts all simulation metrics. Prior gate values (Sharpe≥0.2108, DD≤28.7%, CAGR≥936.76%)
were established against a pre-WHEEL baseline and are invalid against current backtester state.
Assigned C-023 to agent_codebase (CRITICAL). S-007 resumes after C-023 is fixed and a new
clean baseline is established.

PRELIMINARY SIGNAL COUNT (run 25, 2026-06-08):
  BASELINE  signal days: 4,172  | total signals:  8,462
  S-007     signal days: 5,585  | total signals: 17,599
  DELTA                 +1,413 (+33.9%)           +9,137 (+108%)
  New pre-crossover days: 1,413 | Days removed: 0 (strictly weaker gate)
  NOTE: Whipsaw risk high — +108% signals warrants careful OOS gate scrutiny.

KAIZEN TEST VARIABLE STATUS: `s007_prev_mh_only=False` parameter added to
`_build_swing_calendar` (and MACD branch). Default=False → production unaffected.
Preserved in backtester.py for reuse when C-023 is resolved.

UNBLOCKING DEPENDENCY CHAIN:
  1. agent_codebase delivers C-023 proposal → PENDING_REVIEW
  2. Coordinator approves + applies `equity -= notional` at WHEEL entry in _simulate_one
  3. agent_swing opens S-007 Run 1:
     - Baseline: s007_prev_mh_only=False (production)
     - Test:     s007_prev_mh_only=True
     - Gate: TEST_SHARPE ≥ BASELINE×1.05, TEST_DD ≤ BASELINE_DD, TEST_CAGR ≥ BASELINE×0.98

ORIGINAL TASK TEXT (preserved):

HYPOTHESIS: Replace the joint MACD entry condition for SWING longs:
  CURRENT:  `(mh > 0) and (ml > ms)` (equivalent to `ml > ms` alone — S-006 proved algebraic identity)
  PROPOSED: `(mh > prev_mh)` alone — rising histogram, regardless of sign or crossover status

This allows pre-crossover entries when the MACD histogram is rising from deeply negative
levels, capturing more of the early-trend impulse before MACD turns positive. Higher
whipsaw risk (entries on rising neg histogram that then roll over), which is why the full
walk-forward gate is mandatory.

CONTEXT: S-006 (Pass 25) proved `(mh>0)` is algebraically identical to `(ml>ms)` — removing
the sign-gate has zero behavioral effect. S-007 is materially different: `(mh>prev_mh)` alone
is a strictly weaker gate that admits pre-crossover entries, meaningfully changing signal count
and timing. This is NOT a no-op — fresh forward-return analysis required.

KAIZEN STEP 3 — ISOLATE:
  In backtester.py _build_swing_calendar(), for BULL ENTRY:
    CURRENT:  `bull_macd = (mh > 0) & (mh > prev_mh)` (or equivalent with ml>ms)
    PROPOSED: `bull_macd = mh > prev_mh`  (histogram rising, sign irrelevant)
  Use a KAIZEN TEST variable:
    # KAIZEN TEST — agent_swing S-007 2026-06-08
    S007_USE_PREV_MH_ONLY = True  # if True, use rising-hist-only gate

GATE (same as all S-series):
  TEST_SHARPE   ≥ 0.2108  (baseline × 1.05)
  TEST_DRAWDOWN ≤ 28.7%
  TEST_CAGR     ≥ 936.76%

BASELINE: Run fresh with production params before testing.
  Expected: Sharpe≈0.2008, CAGR≈942%, DD≈28.8%, WR≈56.2%
  Note: WHEEL layer now active — total trade count and equity will differ; SWING metrics comparable.

ROLLBACK: Restore `bull_macd = (mh > 0) & (mh > prev_mh)` (or the backtester's exact current form).

## Run 25 (2026-06-08) — S-007 BLOCKED: WHEEL collateral bug; C-023 assigned
STATUS: BLOCKED_PENDING_C-023
All production parameters verified at production values. Smoke test PASSED.
WHEEL collateral-release bug discovered during baseline run — all simulation metrics corrupted.
S-007 KAIZEN TEST variable (`s007_prev_mh_only`) added to backtester.py (default=False, prod unaffected).
C-023 assigned to agent_codebase (CRITICAL). S-007 standby until C-023 resolved.
Preliminary signal count: +1,413 new pre-crossover days (+33.9%), +9,137 signals (+108%).
See agent_swing_log.md run 25 for full session details.
