# CLAUDE_QUEUE.md
# Drop tasks here any time. Claude reads this at the start of every session
# and executes pending items before doing anything else.
#
# FORMAT:
#   ## Task: <short title>
#   PRIORITY: HIGH | NORMAL | LOW
#   DESCRIPTION: <what you want done>
#   ---
#
# Mark a task done by changing ## Task: to ## DONE: (or just delete it).
# Claude will append results to work_queue_log.md and mark tasks DONE.


## Task: HOLD/MOON account-Sharpe research (WINDOWS-ONLY — needs data + numpy/pandas)
PRIORITY: HIGH
QUEUED: 2026-07-07 by Agent Hotel (follows the C1 objective decision — see below)
RUN-ON: Windows trading box only. This task CANNOT run in a cloud/Linux clone —
  data/ (33yr Stooq S&P universe) is gitignored and numpy/pandas are not installed there.
DISPATCH: quant-analyst subagent, coordinating with the agent_hold and agent_moonshot
  layer owners. Log to agents/agent_quant_log.md + the respective layer logs.

WHY (context from the 2026-07-07 decision, agent_coordinator_log.md + agent_strategy_candidate.md §10):
  The C1 deploy objective was resolved to ACCOUNT COMPOUNDING / terminal wealth. Under that
  metric, account Sharpe is HOLD/MOON-DOMINATED — those two layers set the ~0.7 floor that is
  CONSTANT across every SWING config tested (baseline 0.72, C1 0.29, best FX+vol-target stack 0.82).
  SWING is therefore NOT the binding lever; the largest remaining lever is HOLD/MOON. The legacy
  "≥3.0 Sharpe" mission target is retired as a phantom-baseline artifact (realistic account
  ceiling ≈0.82). This task attacks the actual lever.

DESCRIPTION:
  1. BASELINE (reproducible): run `python backtester.py --walkforward` AFTER-CLOSE on the LIVE
     production config (do NOT run mid-session — Stooq updates intraday and breaks cross-run
     reproducibility, as happened 2026-06-15). Record per-layer account-Sharpe attribution:
     isolate HOLD's and MOONSHOT's contribution to the account curve (not sleeve/trade-level).
     Confirm the ~0.7 account-Sharpe floor and quantify how much each layer contributes.
  2. HYPOTHESIZE + ISOLATE (KAIZEN protocol, per KAIZEN.md): propose account-Sharpe-improving
     changes to the HOLD and/or MOONSHOT layers. Candidate levers to consider (not exhaustive):
     HOLD entry/exit timing and trailing-stop interaction with capital recycling; MOONSHOT
     score gate / sizing / DTE where backtestable; HOLD↔MOON capital-allocation split under the
     20%-alloc governor. Each proposal = ONE isolated flag, added default-OFF, prod path unchanged.
  3. GATE every proposal on the ACCOUNT metric (this is the whole point — sleeve Sharpe is NOT
     the objective anymore). Report account Sharpe, account CAGR, and account MDD vs the fresh
     baseline. Follow KAIZEN promotion gates; implement the HIGHER-TESTED result only.
  4. DO NOT flip any live flag. Live-wiring any winner stays GATED behind (a) a second stable
     after-close reproducibility confirm and (b) the standing strategy-threshold sign-off rule.
     This task is backtest research + written proposals only.
  5. Also revisit MOONSHOT M-003 opportunistically: if ANTHROPIC_API_KEY is now set and ≥10 live
     paper moonshot fills exist, run the target_delta / DTE / IV-rank review that has been blocked.
DELIVERABLE: findings + scored proposals in agents/agent_quant_log.md (cross-tagged to
  agent_hold_log.md / agent_moonshot_log.md), and a one-line status appended to work_queue_log.md.
---
