# KAIZEN — Continuous Improvement Protocol
# BattureBot · All Agents Must Read This Before Making Any Change

---

## Philosophy

Kaizen: small, validated, compounding improvements. No agent ships a guess.
Every change must demonstrably improve the bot before it reaches the coordinator.
The cost of a bad change is not just one bad trade — it's degraded signal across every
future trade until caught. Test first, always.

---

## Agent Roster

| Agent | Layer Owned | Schedule | Queue File | Log File |
|---|---|---|---|---|
| agent_swing | SWING parameters | Daily post-market | agent_swing_queue.md | agent_swing_log.md |
| agent_hold | HOLD parameters | Daily post-market | agent_hold_queue.md | agent_hold_log.md |
| agent_moonshot | MOONSHOT options params | Daily post-market | agent_moonshot_queue.md | agent_moonshot_log.md |
| agent_wheel | WHEEL CSP/CC params | Daily post-market | agent_wheel_queue.md | agent_wheel_log.md |
| agent_edgar | SEC EDGAR filings (8-K, Form 4, 13F) + Google Trends anomalies | Daily 17:30 | agent_edgar_queue.md | agent_edgar_log.md |
| agent_macro | Cross-asset strategy research, trade setups, win rate improvement | Daily 20:00 | agent_macro_queue.md | agent_macro_log.md |
| agent_codebase | Code health, tests, deps, task monitoring | Daily 19:00 | agent_codebase_queue.md | agent_codebase_log.md |
| coordinator | Review + deploy | On demand / nightly | work_queue.md | work_queue_log.md |

---

## Superpowers Skills — Required Invocations

All agents run inside Claude Code with Superpowers installed. Use these skills:

| Skill | When |
|---|---|
| `superpowers:verification-before-completion` | **ALL agents** — invoke before flagging any result READY_FOR_REVIEW or REJECTED |
| `superpowers:systematic-debugging` | **ALL agents** — any time a backtest regresses, import fails, or unexpected output appears |
| `superpowers:test-driven-development` | **agent_codebase** — before writing any new test file or test function |
| `superpowers:dispatching-parallel-agents` | **coordinator** — when 2+ agent improvements can be evaluated independently |
| `superpowers:executing-plans` | **coordinator** — when executing a multi-step improvement plan from a log entry |
| `superpowers:brainstorming` | **agent_macro** — before adding any new data source or signal type |
| `superpowers:requesting-code-review` | **coordinator** — after deploying any change, before marking DEPLOYED |

These are not optional. If a skill applies, invoke it.

---

## Mandatory Promotion Protocol

Every agent, every proposed change, no exceptions:

### Step 1 — Baseline
Run backtester.py with current production parameters. Record:
```
BASELINE_SHARPE   = <value>
BASELINE_CAGR     = <value>
BASELINE_DRAWDOWN = <value>
BASELINE_WIN_RATE = <value>
```
Write these to the agent's log file before touching any code.

### Step 2 — Propose
State the hypothesis in the log:
```
HYPOTHESIS: Changing BB_PERIOD from 20 to 18 will improve mean-reversion
entry timing by capturing faster pullbacks. Expected: Sharpe +3-8%.
```

### Step 3 — Isolate
Apply the change to a clearly marked param block. Do NOT modify production
constants directly. Use a test variable:
```python
# KAIZEN TEST — agent_swing 2026-05-26
BB_PERIOD_TEST = 18   # was 20
```

### Step 4 — Retest
Run identical backtest with test param. Record:
```
TEST_SHARPE   = <value>
TEST_CAGR     = <value>
TEST_DRAWDOWN = <value>
TEST_WIN_RATE = <value>
```

### Step 5 — Gate Check
Invoke `superpowers:verification-before-completion` now. Do not flag any status without running verification first.

Change is READY_FOR_REVIEW only if ALL of:
- [ ] TEST_SHARPE >= BASELINE_SHARPE * 1.05   (≥5% improvement)
- [ ] TEST_DRAWDOWN <= BASELINE_DRAWDOWN       (no regression)
- [ ] TEST_CAGR >= BASELINE_CAGR * 0.98       (CAGR not sacrificed)
- [ ] All smoke tests pass (see Step 6)

If any check fails: flag REJECTED, document why, revert test param.
No "should pass", no "looks correct" — only verified output counts.

### Step 6 — Smoke Tests
Run this exact command and paste output into log:
```bash
cd C:\Users\kewjr\BattureBot && python -c "
from swing_trading_bot_v2 import SwingTradingBot
b = SwingTradingBot('_SMOKE_', '_SMOKE_', '_SMOKE_')
layers = {
    'moonshot': hasattr(b, 'moonshot'),
    'wheel':    hasattr(b, 'wheel'),
    'forex':    hasattr(b, 'forex'),
    'futures':  hasattr(b, 'futures'),
}
print('SMOKE TEST:', layers)
assert all(layers.values()), 'Layer missing'
print('ALL SMOKE TESTS PASSED')
" 2>&1
```

### Step 7 — Log Entry
Write a structured entry to agent_<name>_log.md:
```
## [DATE] — [PARAM CHANGED]
STATUS: READY_FOR_REVIEW | REJECTED
HYPOTHESIS: ...
BASELINE: Sharpe=X CAGR=X% DD=X% WR=X%
TEST:      Sharpe=X CAGR=X% DD=X% WR=X%
DELTA:     Sharpe +X% / CAGR +X% / DD +X%
GATE: Sharpe✓ Drawdown✓ CAGR✓ Smoke✓
PROPOSED CHANGE: [exact param name and new value]
ROLLBACK: [exact param name and original value]
```

---

## Coordinator Protocol

The coordinator (smart-resume default session) runs after all agents complete.

1. Read all agent log files
2. For each READY_FOR_REVIEW entry:
   a. Apply the proposed change to production constant (replace TEST_ var)
   b. Run full backtest one more time to confirm
   c. If confirmed: commit change, log to work_queue_log.md as DEPLOYED
   d. If regressed: revert, log as COORDINATOR_REJECTED with reason
3. Never apply more than one parameter change per coordinator run
   (isolate causality — only one variable changes at a time)
4. After deploying, notify via existing self.logger in swing_trading_bot_v2.py

### Assigning Tasks to agent_codebase

The coordinator MAY write new tasks to `C:\Users\kewjr\BattureBot\agents\agent_codebase_queue.md`
when it identifies any of the following during a run:

- An import error, broken dependency, or smoke test failure
- A build task (Tasks 1–6) that left dead code, stubs, or TODOs
- A layer agent log entry flagged REJECTED due to a suspected code bug (not just a bad param)
- A pattern of repeated failures across agents pointing to a shared utility function
- Any security, correctness, or performance issue surfaced during backtest review

**Assignment format** — append to agent_codebase_queue.md:
```
## Task C-<NNN>: <short title>  [ASSIGNED BY COORDINATOR <date>]
PRIORITY: CRITICAL | HIGH | LOW
DESCRIPTION: <what was observed and why it needs attention>
CONTEXT: <which file/function/line, what error message or log output triggered this>
EXPECTED OUTCOME: <what a successful fix looks like>
CONSTRAINT: Proposals only — follow KAIZEN.md Codebase Agent Special Rules.
```

Use sequential task IDs (C-002, C-003, …). Never skip the PRIORITY field.
The coordinator must NOT attempt to fix codebase issues itself — assign and move on.

---

## Codebase Agent Special Rules

agent_codebase has elevated scope (all files) and elevated caution:

- **NEVER auto-apply any change** — proposals only, always flagged PENDING_REVIEW
- **Never modify backtester.py** without explicit coordinator approval
- **Never modify config.py** under any circumstances
- Smoke tests must include: full import chain, bot init, all layer hasattr checks,
  and a 10-iteration dry-run of the scan loop
- Technical debt proposals must classify severity: CRITICAL / HIGH / LOW
- Dependency updates: propose only if current version has a known CVE or
  the update adds a capability the bot specifically needs

---

## Scope Boundaries (hard limits)

Each agent owns exactly one layer. Cross-layer changes go through coordinator.

| Agent | May modify | May NOT modify |
|---|---|---|
| agent_swing | swing_trading_bot_v2.py (SWING section only) | hold_classifier.py, moonshot_layer.py, wheel_layer.py |
| agent_hold | hold_classifier.py, swing_trading_bot_v2.py (HOLD section) | SWING/MOONSHOT/WHEEL sections |
| agent_moonshot | moonshot_layer.py, options_broker.py (moonshot methods) | wheel_layer.py, swing sections |
| agent_wheel | wheel_layer.py, options_broker.py (wheel methods) | moonshot_layer.py |
| agent_macro | macro_sentinel.py, trade_decider.py | Any execution layer |
| agent_codebase | Proposals only — no direct edits | config.py (never) |

---

## Improvement Idea Backlog

Agents append new ideas here when they don't have enough data to test yet.
Coordinator reviews monthly.

<!-- agents append below this line -->
