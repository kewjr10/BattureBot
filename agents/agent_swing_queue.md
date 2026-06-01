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

## SWING SCOPE STATUS (2026-06-01)

All agent_swing parameters exhausted or blocked:
  SWING_ADX_BREAK=25:  EXHAUSTED — local optimum (S-002)
  SWING_RSI_BUY=45:    SIGNAL-INERT in 45-50 range (S-002 Run 3)
  SWING_BAND_STOP=0.02: DEAD CODE — ATR gate makes fallback unreachable (S-003)
  SWING_BB_PER=20:     DEAD CODE — BB columns not used in signal/sim (2026-06-01)
  SWING_TIME_STOP=15:  EXHAUSTED — local optimum (S-005)
  SWING_MIN_SCORE:     BLOCKED — awaiting C-021/C-P-044 coordinator approval (S-004)

NEXT: agent_swing re-opens S-004 only after coordinator applies C-P-044 to backtester.py.
