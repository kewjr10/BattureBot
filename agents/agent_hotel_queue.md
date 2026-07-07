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
