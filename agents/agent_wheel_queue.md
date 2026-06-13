# Agent WHEEL Queue
## Task W-001: Baseline metrics snapshot — COMPLETED 2026-06-12 (REJECTED)
Run backtester.py and record WHEEL layer baseline metrics.
Test: CSP target delta 0.20 vs 0.25 (current) vs 0.30.
Follow KAIZEN.md promotion protocol exactly.

RESULT: REJECTED. Blocker A (C-014/C-P-077) resolved. First unblocked run (Run 36).
  delta=0.20: Sharpe PASS (+5.3%), CAGR PASS (+24%), DD FAIL (+8.6pp → 14.7%) → REJECTED
  delta=0.30: Sharpe FAIL (-15%), CAGR PASS (+35%), DD FAIL (+5.9pp → 12.0%) → REJECTED
BASELINE: Sharpe=0.4354 CAGR=95.03% DD=6.1% WR=67.9% WHEEL_WR=89.9% WHEEL_TRADES=766
WHEEL_SIM_DELTA=0.25 confirmed optimal. Both ±1 directions worsen DD via capital
cycling churn (more WHEEL slots → more capital rotation → DD cascade).
SIDE FINDING: WHEEL_SIM_NOTIONAL uncapped → astronomical t.pnl in trade records at
peak equity; gate metrics unaffected; filed coordinator task for WHEEL notional cap.
See agent_wheel_log.md 2026-06-12. Run log: logs/w001_run_2026-06-12.txt.

## Task W-002: WHEEL_SIM_DTE 37 → 30 or 45
PENDING. Test whether shorter (30d) or longer (45d) expiry improves Sharpe/DD.
30d: more frequent premium collection, less time risk; 45d: more time premium, fewer
transaction events. Gate: same KAIZEN criteria vs WHEEL_SIM_DTE=37 baseline.
