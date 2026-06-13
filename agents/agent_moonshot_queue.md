# Agent MOONSHOT Queue

## Task M-001: Baseline metrics snapshot  [COMPLETED 2026-05-28 — REJECTED]
Run backtester.py and record MOONSHOT layer baseline metrics.
Test: MOON_SCORE_MIN at 8.0 vs 8.5 (current) vs 9.0.
RESULT: All variants rejected. 8.0 — Sharpe/CAGR/DD all fail. 9.0 — Sharpe and DD fail (CAGR +25%).
BLOCKED_ON: C-006 (report writer crash), C-007 (4x signal inflation). Re-test when both resolved.

## Task M-002: Re-test MOON_SCORE_MIN=9.0  [CLOSED 2026-05-30 — REJECTED]
Completed in session 10 (2026-05-30 post-market). MOON_SCORE_MIN=9.0 REJECTED.
  Sharpe=0.1988 (required ≥0.2108) — FAIL
  CAGR=1195.77% (required ≥937.16%) — PASS
  DD=55.84% (required ≤28.7%) — FAIL
C-007-artifact hypothesis DISPROVEN: DD=55.84% identical in clean and C-007 environments.
Structural cause: fewer moonshot fills → SWING/HOLD run without 20%-alloc cap governor.
Full sweep complete: 8.0 REJECTED, 8.5 BASELINE (optimum), 9.0 REJECTED (twice).
MOON_SCORE_MIN=8.5 confirmed structural optimum. No further testing warranted.
Coordinator 7th pass (2026-05-30 23:30) confirmed CLOSED.

## Task M-003: Paper trading review — target_delta / DTE range / IV rank threshold  [PENDING]
target_delta=0.40, min_dte=30/max_dte=60, IV_rank_threshold=50% in moonshot_layer.py
cannot be validated via backtester (not modeled — backtester uses 25x synthetic leverage).
When at least 10 live paper trades have been logged via Alpaca paper account, review
win rate and avg P&L by contract type to assess whether adjusting these parameters
improves outcomes. Collect data from moonshot_positions.json and Alpaca paper trade history.
VERIFIED BLOCKED: 2026-05-29 (session 9, after-hours) — moonshot_positions.json does not
  exist, 0 paper trades. ANTHROPIC_API_KEY not set → trade_decider simulation mode.
RE-VERIFIED BLOCKED: 2026-06-12 (agent_hold cross-check per coordinator direction) —
  moonshot_positions.json exists but is empty ([]). ANTHROPIC_API_KEY still not set.
  Bot remains in simulation mode; 0 live moonshot paper trades logged as of 2026-06-12.
RE-VERIFIED BLOCKED: 2026-06-13 (session 29) — moonshot_positions.json still empty (0 entries);
  trade_log.jsonl 168 entries / 0 MOONSHOT; ANTHROPIC_API_KEY still not set.
  +7 new SWING/HOLD entries since 2026-06-11 confirm bot IS running — moonshot-only blocker is API key.
  Unblock requires: set ANTHROPIC_API_KEY in environment AND wait for ≥10 live fills.
