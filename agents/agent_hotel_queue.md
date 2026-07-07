# Agent HOTEL Queue

Created 2026-07-07 by Agent Kilo from a project-wide roadmap scan. Items are
ordered by priority. Follow KAIZEN.md gates for anything touching strategy
parameters; follow the Codebase Agent Special Rules for anything touching the
live order path. Update status in place ([OPEN] → [IN_PROGRESS] → [DONE] /
[REJECTED]) and log details to `agents/agent_hotel_log.md`.

---

## Task H-001: Re-verify open CRITICAL blockers in human_action_required.md  [OPEN]
PRIORITY: CRITICAL
DESCRIPTION: Three CRITICAL items (StartWhenAvailable on monitor tasks, DDOG
  orphan option order, zombie claude.exe backlog) have `Last seen: 2026-06-03`
  — over a month stale. Verify each is still live (check alerts.log, broker
  open orders via read-only /v2/orders, process list) and update `Last seen`
  or mark RESOLVED. Also verify the Schwab token expiry (2026-06-12) and the
  risk_score=100 halt state noted in Coordinator Pass 34 — confirm whether the
  halt was lifted; a forgotten halt_trading=True costs every trading day.
CONSTRAINT: Read-only verification. No order actions — human-only items stay
  in human_action_required.md.

## Task H-002: Reconcile GLD direction conflict  [OPEN]
PRIORITY: CRITICAL
DESCRIPTION: Coordinator Pass 34 (2026-06-13) carries forward an unresolved
  conflict: live GLD SHORT position vs. gold_bull macro signal. Determine
  current position state (read /v2/positions), current macro_scorer gold
  signal, and surface a recommendation to Dispatch. Do not modify the
  position from this queue.

## Task H-003: Verify C-051 (kpler_blog DARK) and C-052 (edgar_sentinel date filter) landed  [OPEN]
PRIORITY: HIGH
DESCRIPTION: Both were ASSIGNED 2026-06-13 in agent_codebase_queue.md with no
  closure entry visible. Run signal_health for kpler_blog; if still DARK,
  repair per C-051 (signal sources must be live at all times — standing rule).
  Confirm edgar_sentinel first-run lookback defaults to yesterday/7d, not
  epoch; if not, apply per C-052 (Self-Apply Lane).

## Task H-004: Unblock S-004 — SWING_MIN_SCORE entry gate (C-021)  [OPEN]
PRIORITY: HIGH
DESCRIPTION: agent_swing S-004 has been BLOCKED since 2026-05-31 waiting on
  C-021 (add SWING_MIN_SCORE constant + wire entry gate in backtester.py).
  Verify with fresh grep whether C-021 shipped; if not, implement it so
  agent_swing can run S-004 Run 2 (baseline 7.5 vs test 8.0, gates:
  Sharpe ≥ 0.2108, DD ≤ 28.7%, CAGR ≥ 936.76%).

## Task H-005: Run full test suite and report health  [OPEN]
PRIORITY: HIGH
DESCRIPTION: tests/ has 100+ test modules but no recent green-run record in
  the queues. Run pytest from fresh state, log pass/fail counts, and open
  follow-up items for any failures (broken test suite = fix immediately per
  standing rules).

## Task H-006: Root-directory hygiene sweep  [OPEN]
PRIORITY: MEDIUM
DESCRIPTION: The repo root holds ~60 underscore-prefixed scratch scripts
  (_wf_*.py, _diag_*.py, _exec_*.py, _exit_*.py), one-off kaizen_* run
  scripts, and raw research fixtures (_obai*.htm, pltr*.htm, _pairs_pdf_text.txt).
  Move completed one-offs to archive/ (or agents/scratch/), keep results .txt
  files indexed in a single RESULTS_INDEX.md, and propose a convention:
  scratch scripts live under agents/scratch/, never at root. Do NOT touch
  live-path files (backtester.py, swing_trading_bot_v2.py, trade_decider.py,
  morning_scan.py, layers, brokers, monitors).
CONSTRAINT: git mv only, no deletions; verify nothing imports a moved module
  (grep imports) before moving it.

## Task H-007: Audit duplicate/overlapping monitor modules  [OPEN]
PRIORITY: MEDIUM
DESCRIPTION: Both position_monitor.py and positions_monitor.py exist, plus
  bot_watchdog.py and service_watchdog.py. Map which are wired into scheduled
  tasks/NSSM services, flag the dead one(s), and propose consolidation to the
  codebase queue. A stale duplicate invites edits to the wrong file.

## Task H-008: Secrets hygiene — confirm keyring migration complete  [OPEN]
PRIORITY: MEDIUM
DESCRIPTION: human_action_required.md notes the Anthropic key lives in
  config.py line 17, and _migrate_to_keyring.py exists at root. Verify all
  secrets (Alpaca, Anthropic, Schwab) are sourced from keyring/env rather
  than committed config, that config.py is gitignored (config.template.py is
  the committed artifact), and that the 2026-05-28 security-audit scrub
  (commit 492236f) left no residual keys in tracked files or history-visible
  paths. Log findings; escalate anything requiring key rotation to
  human_action_required.md.

## Task H-009: Consolidate stale root work_queue.md  [OPEN]
PRIORITY: LOW
DESCRIPTION: Root work_queue.md was cleared 2026-05-25 and is now dead vs.
  the per-agent queues in agents/. Either mark it deprecated with a pointer
  to agents/agent_*_queue.md or repurpose it as the fleet-level index, so new
  agents don't post tasks into a file nobody reads.

---

# Added 2026-07-07 — Agent Kilo gap & risk analysis
# Source: agents/agent_kilo_analysis_2026-07-07.md (read it first — full
# evidence and rationale). Execution order: H-010 → H-011 → H-012 → H-013 →
# H-014/H-015 → H-016. H-010 supersedes the verification half of H-001.

## Task H-010: Fleet-dark diagnosis + resume protocol  [OPEN]
PRIORITY: CRITICAL
DESCRIPTION: Last fleet commit was 2026-06-15 22:28 ET — 22 days of silence
  against a daily-schedule roster. Steps:
  1. Diagnose why the fleet stopped: agent_runner.ps1 state, scheduled tasks
     (batture-* triggers), NSSM services, machine uptime, API budget
     exhaustion, smart_resume stuck on logs/reset_time.txt.
  2. Restore the runner (restart_bot.py / schtasks path — no GUI, no UAC;
     anything needing elevation goes to human_action_required.md).
  3. READ-ONLY book reconciliation before any write action: /v2/positions,
     /v2/orders, halt_trading flag state, C1 flag state (SWING_VOL_FILTER/PF),
     hedge coverage per concentration_guard policy, monitor task last-run times.
  4. Publish a state-of-book snapshot to agents/agent_hotel_log.md and update
     human_action_required.md Last-seen dates (folds in H-001).
CONSTRAINT: No order actions. Surface everything requiring sign-off or a
  human to Dispatch / human_action_required.md immediately.

## Task H-011: Off-machine deadman switch  [OPEN]
PRIORITY: CRITICAL
DESCRIPTION: The 22-day outage was silent because every watchdog runs on the
  machine it watches. Add .github/workflows/deadman.yml: scheduled (cron,
  weekday hours), checks hours since last commit AND since last
  agents/*_log.md change; if >24h, open a GitHub issue (labeled
  fleet-dark, CRITICAL) so the operator is notified off-box. Must not share
  fate with the trading machine. Include a suppression file
  (.deadman_snooze) for planned downtime.

## Task H-012: Execute June 15 remediation backlog (N-036 items)  [OPEN]
PRIORITY: HIGH
DESCRIPTION: Three diagnosed live-book issues have been pending since
  2026-06-15. In order:
  (a) TP compliance self-heal — implement fix (b) at
      swing_trading_bot_v2.py:4842-4860 so existing positions with TP below
      entry×FULL_TARGET are corrected on scan, not only new entries. Write
      the test first, prepare patch; DEPLOYMENT under coordinator sign-off
      (order-path rule). Fixes the 5 winner-capped positions (JPM/BAC/SBUX/
      GS/SSO per N-036) if still open.
  (b) Financials concentration 54.1% > 40% cap — verify current book; if
      still breached, propose GS rotation (also unblocks armed F entry) to
      Dispatch. No self-directed position changes.
  (c) N-016 rvol gate — after-close stable re-run of _wf_rvol.py on the live
      config; if rvol<0.25 still lifts ACCOUNT Sharpe without unacceptable
      MDD, submit SPY_RVOL_GATE=0.25 + morning_scan mirror for sign-off.
CONSTRAINT: Verify each precondition fresh — the book has had 3 unobserved
  weeks; June 15 facts may no longer hold.

## Task H-013: Resolve C1 objective decision  [OPEN]
PRIORITY: HIGH
DESCRIPTION: Coordinator log 2026-06-15 left "DECISION NEEDED" open: C1
  scores sleeve Sharpe 2.38 but ACCOUNT Sharpe 0.29 vs baseline 0.72.
  Standing rule: implement the higher-tested result; the system's stated
  purpose is account compounding, so account Sharpe is the score. Steps:
  1. Determine whether C1 flags are live-wired (from H-010 reconciliation).
  2. If live: propose rollback to baseline entries + the tested better stack
     (forex own-regime gate + vol-target sizing, account Sharpe 0.80–0.82)
     for coordinator sign-off. If not live: record DO-NOT-FLIP.
  3. Log the decision + evidence chain to agent_strategy_candidate.md.

## Task H-014: KAIZEN amendment — account-level north-star gates  [OPEN]
PRIORITY: HIGH
DESCRIPTION: Propose (coordinator sign-off — policy change) a KAIZEN.md
  amendment: every strategy proposal must report account-curve Sharpe, CAGR,
  and MDD from the portfolio backtest (_wf_portfolio.py machinery) alongside
  sleeve metrics; acceptance gates move to the account curve, sleeve metrics
  become advisory. Prevents the C1 class of error (optimizing a proxy that
  diverges from the compounding objective).

## Task H-015: Recurring live-vs-backtest attribution job  [OPEN]
PRIORITY: HIGH
DESCRIPTION: LIVE_ATTR_2026-06-15 (one-off) caught the churn bug and the
  inverted win/loss asymmetry (avg win $57 vs avg loss −$229) — nothing runs
  it continuously. Build live_attribution.py (or extend daily_review.py):
  weekly scheduled decomposition of data/trade_log.jsonl — exit reasons,
  win/loss asymmetry, slippage vs backtest expectation, layer P&L — append
  to agents/agent_live_attribution_log.md and write an alerts.log
  ATTRIBUTION_DIVERGENCE warning when asymmetry inverts or hit-rate leaves
  the backtest band. Include tests with a fixture trade log.

## Task H-016: Decision SLA + compliance-restore self-apply lane  [OPEN]
PRIORITY: MEDIUM
DESCRIPTION: Two-part KAIZEN/process proposal (coordinator sign-off):
  1. Decision SLA — any awaiting-sign-off item older than 3 trading days is
     auto-escalated to human_action_required.md with severity and a one-line
     cost-of-delay estimate (enforce via a check in the coordinator pass or
     a small script the runner invokes).
  2. New self-apply lane category: compliance-restoring changes — actions
     that bring the live book back INTO already-approved policy (TP =
     entry×1.12, 40% sector cap, hedge rule) are not policy changes and
     should not queue behind sign-off. Bounded, reversible, logged.
