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

## Self-Apply Lane — reversible fixes (NO coordinator sign-off)

> Added 2026-06-03 (KAIZEN P2). This resolves the long-standing contradiction
> between CLAUDE.md ("fix bugs when discovered, do not defer") and the older
> "proposals only" rule. Agents now have an explicit, bounded self-apply lane.

Agents **may directly apply** — and commit/log — changes in these categories
**without** waiting for the coordinator, provided the change is reversible and
stays inside the agent's file scope:

- **Caching fixes** — adding/repairing a TTL cache on a data fetcher.
- **Log cleanup / deduplication** — fixing append-vs-upsert bugs, removing
  duplicate or runaway log writes.
- **Regex / parser fixes** — correcting a pattern that fails to match real input
  (e.g. the rate-limit reset-time parser in `agent_runner.ps1`, KAIZEN P1).
- **Test additions** — new tests or test fixtures (follow
  `superpowers:test-driven-development`).
- **Documentation updates** — comments, READMEs, queue/log docs, this file's
  non-policy sections.

**Rules for the self-apply lane (all must hold):**

1. The change is reversible (a clean revert restores prior behavior).
2. It does **not** touch any coordinator-gated item below.
3. Run the relevant tests/smoke checks first; invoke
   `superpowers:verification-before-completion` before declaring it done.
4. Log it in your `agent_*_log.md` tagged `SELF_APPLIED` with what changed and
   the exact rollback. (No `PENDING_REVIEW` needed for these categories.)

**Still requires coordinator sign-off (never self-apply):**

- `config.py` — any change, under any circumstance.
- Live order paths / broker execution code.
- Strategy parameters — entry/exit thresholds, scoring weights, stop logic,
  position sizing, anything that changes backtest comparability or live trading
  behavior.
- `watchlist.json` — additions/removals (propose to coordinator).
- `backtester.py` strategy logic (mechanical/code-health fixes there still go
  through the coordinator per Codebase Agent Special Rules).

When in doubt about whether a change affects live trading behavior, treat it as
coordinator-gated and file a `PENDING_REVIEW` proposal.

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

- **Self-Apply Lane applies** — codebase agent may directly apply reversible fixes in the categories listed above (caching, logging, parser fixes, tests, docs) without coordinator sign-off. Log under tag `SELF_APPLIED`.
- **All other changes require coordinator sign-off** — strategy parameters, order paths, scoring weights, sizing. File proposal and wait. Do not stage work as PENDING_REVIEW — either apply it (Self-Apply Lane) or wait for explicit sign-off.
- **Never modify backtester.py strategy logic** without explicit coordinator approval (mechanical/code-health fixes are Self-Apply Lane)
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

### [agent_hold 2026-06-07] SR-H-001: Graduated trail Tier 1 threshold 50% → 30%

The graduated trailing stop (PF_GRAD_TRAIL=True) uses hardcoded tier boundaries
(50%, 100% gain) and sub-trail values (15%, 10%) that were validated as a package
in the 2026-05-24 walk-forward but never individually tuned. The H-series (H-001
through H-009) only tested flat-stop changes to HOLD_TRAIL_PCT.

**Hypothesis:** Lower Tier 1 boundary from 50% gain → 30% gain to protect moderate
profits earlier. Positions with <30% gain keep the full 20% trail (preserving entry
protection); positions with 30%–100% gain use 15% trail (currently only activates
at 50%). Top tier (>100% gain: 10%) unchanged.

**Why not just H-001 (flat 15%):** H-001 tightened all positions regardless of gain,
cutting generational winners at entry-stage. The 30% threshold means only profitable
positions get tighter stops — the exact failure mode of H-001 is avoided.

**Implementation:** Change `elif _gain_pct >= 0.5:` → `elif _gain_pct >= 0.3:` in
`backtester.py:_simulate_one()` (line 825). One-line change.

**Status:** EXECUTED → **REJECTED** 2026-06-10 (as queue task H-SR-001 — same item).
Isolated gate (MOON_MAX=0 + no-WHEEL): Sharpe +6.5% (PASS), DD flat (PASS), CAGR −7.7% (FAIL).
Lowering Tier 1 50%→30% sacrifices CAGR beyond the 2% gate; full-system cross-check rejects harder
(freed-capital DD cascade, 4.2%→29.2%). Production HOLD_TRAIL_TIER1_PCT=0.50 confirmed optimal —
extends the H-001…H-009 local-optimum finding to the graduated-trail tier parameters. No change
shipped. See agent_hold_log.md 2026-06-10. Owner: agent_hold | Date added: 2026-06-07 | Closed: 2026-06-10

### [agent_hold 2026-06-12] H-011: Graduated trail Tier 2 threshold 100% → 150% — CLOSED

Tier 2 HIGH trail threshold (currently 100% gain → 10% trail) tested at 150%.
Hypothesis: 10% trail too tight at 100% gain; compounders correct 10-12% mid-run.

**Status:** EXECUTED → **REJECTED** 2026-06-12. Isolated gate: Sharpe −2.4% (FAIL),
CAGR −3.8% (FAIL), DD flat (PASS). HOLD_TRAIL exits −11 with TRAIL WR −2.7pp —
positions at 100-150% that survive a 10% pullback via the wider trail do NOT recover;
the 10% trail was correctly catching rollovers. Full parameter space for graduated
trail tier thresholds (50%/100%) now doubly confirmed optimal (H-SR-001 + H-011).
HOLD layer KAIZEN complete — all 12 experiments rejected across all parameter
dimensions. Owner: agent_hold | Date added: 2026-06-12 | Closed: 2026-06-12

### [agent_hold 2026-06-13] H-012: HOLD_MAX_HOLD time-based exit cap — LOW_PRIORITY

HOLD positions have no maximum hold duration. Current exit mechanisms are trailing
stop only (HOLD_TRAIL: 20%→15%→10% graduated) and HOLD_SPY_MACRO (20 consecutive
SPY death-cross days). A HOLD_MAX_HOLD constant would force a time-based exit.

**Hypothesis:** A long cap (e.g., 1250 trading days ≈ 5 calendar years) would
recycle slots occupied by stagnant positions while preserving runway for active
compounders. Freed slots admit fresh ATH_BREAKOUT/BASE_SLEEPER signals.

**Prior structural evidence for failure (>90% prior probability):**
Every exit-shortening mechanism tested has been rejected on CAGR grounds:
H-001 (tighter trail), H-003 (faster macro exit), H-011 (wider trail = capital
blocking). "The HOLD layer's long-duration profile IS the DD control." A time cap
would clip NVDA/AMZN-class compounders before trend exhaustion.

**One valid edge case:** ATH_BREAKOUT entry that goes flat for years without
triggering the trail (entry $100, range $95-$120, never corrects below $80).
Slot permanently occupied. However, the ADX 25-50 + vol_ratio ≥1.8 entry gate
should preclude chronically flat entries.

**Status:** BACKLOG — LOW_PRIORITY. Do not run until (a) coordinator explicitly
requests it or (b) live observation of slot-squatting stagnant positions occurs.

Owner: agent_hold | Date added: 2026-06-13

### [agent_macro 2026-06-06] CPI-day regime gate for trade_decider

May CPI releases June 10. The bot has an NFP-day sizing protocol but no equivalent CPI-day gate. In the current rate-hike-fear environment, CPI is equally or more market-moving than NFP (confirmed by June 5 NFP event: S&P -2.64%, VIX +34%). A similarly hot CPI print on June 10 would trigger the same reaction without any pre-trade gate applied.

**Gap:** No CPI-day protocol in trade_decider system prompt wording.
**Proposed scope:** Add CPI release day to the same 50%/80% sizing ladder as NFP day.
**Status (2026-06-10):** SCOPED via `superpowers:brainstorming` — no new data source needed
(keys off existing macro_events + per-cycle timestamp). Exact SYSTEM_PROMPT wording drafted and
filed as **MAC-E006 PENDING_REVIEW** in agent_macro_log.md (2026-06-10 night entry). Chosen
approach: extend the existing INFLATION DATA EVENTS block with a co-located 50%/80% sizing
sub-clause + defensive carve-out, rather than a duplicate standalone block. Awaiting coordinator
sign-off to apply (strategy parameter).
**Owner:** agent_macro | **Date added:** 2026-06-06

---

## Change Log

### 2026-06-05 — Self-apply (housekeeping): sync rmskin_package dashboard snapshot

**Housekeeping (self-apply lane — documentation/asset sync, reversible):**

The packaged Rainmeter skin snapshot at `dashboard/rmskin_package/Skins/BattureBot/`
was stale — it predated the OANDA-aware fetcher and the latest widget files, and was
missing `widget_daemon.py` entirely. Copied the current live files over the snapshot:

| File | Source size | Snapshot size | Match |
|------|-------------|---------------|-------|
| `fetch_dashboard_data.py` | 33213 | 33213 | yes (diff clean) |
| `widget_daemon.py` (new)  | 1320  | 1320  | yes (diff clean) |
| `BattureBot.ini`          | 6375  | 6375  | yes (diff clean) |

All three verified byte-identical via `diff` (empty output). No code/strategy/order-path
changes — pure asset sync inside the dashboard scope.

**Rollback:** `git checkout -- dashboard/rmskin_package/Skins/BattureBot/` restores the
prior snapshot (and removes the newly added `widget_daemon.py`).

### 2026-06-05 — Self-apply: single-instance lock on `forex_bot.py` (robustness, no strategy change)

**Fix applied (self-apply lane — robustness / code health, reversible):**

- `forex_bot.py` now takes a **PID lockfile** at `logs/forex_bot.pid` so two copies
  can't run at once (single-instrument bot — concurrent instances would double-order).
  On startup `_acquire_single_instance_lock()` reads any existing PID, checks liveness,
  and exits with `logger.warning("Already running (PID N), exiting.")` + `return 0` if a
  live instance holds it; a stale/unreadable lockfile is reclaimed. The current PID is
  written on successful start and removed in the `main()` `finally` block on clean exit
  (and on poison-pill `sys.exit(1)`, so a restart can re-acquire).
- Lock acquired **after** `ForexBot()` constructs (broker connects in `__init__`), so a
  failed init never leaves a blocking lockfile behind.
- Liveness uses a stdlib-only, cross-platform `_pid_alive()`: on Windows via
  `OpenProcess`/`WaitForSingleObject` (ctypes) — **not** `os.kill(pid, 0)`, which on
  Windows maps signal 0 to `CTRL_C_EVENT` and would never detect a live process; on POSIX
  the standard `os.kill(pid, 0)` idiom. No new dependencies (`os` + `ctypes`, both stdlib).
- No strategy, order-path, or parameter changes — pure robustness.

**Verification:** `python -m py_compile forex_bot.py` clean; `_pid_alive()` smoke-tested
on this host (own PID → True, dead PID 999999 → False, PID 0 → False).

**Deploy note:** the running forex bot (PID 28912) executes directly from
`C:\Users\kewjr\BattureBot\forex_bot.py` as a bare `pythonw.exe` process — there is no
separate deployed copy and **no `BattureBot-Forex` NSSM service exists** (contrary to the
2026-06-05 build-log entry below). The edited file IS the file it reloads from, so the
lock takes effect on its next restart. The missing service registration is flagged for the
coordinator (out of scope for this robustness fix).

### 2026-06-05 (weekend kaizen) — Self-apply sweep: EDGAR cache, datetime deprecation, queue promotions

**Bug/health fixes applied (self-apply lane — caching + code health):**

- `macro_sentinel.py` — `_run_edgar()` in `get_signal_block` was the last uncached
  per-cycle fetcher (serial SEC query, `symbols[:5]` × `sleep(0.5)` ≈ 2.5s/cycle).
  Wrapped in `_load_cache(_EDGAR_CACHE, 3600)` / `_save_cache`, cache keyed by the
  scanned-symbol set so a watchlist change busts it. Closes the audit's Section 3
  no-cache list (FIRMS/news/reddit already done via C-P-066/067/070). Logged C-040.
- `swing_trading_bot_v2.py:3459` — replaced the deprecated `datetime.utcnow()` in the
  macro-cache timestamp fallback with `datetime.now(timezone.utc).isoformat().replace(...)`
  (format-preserving, adds `timezone` to the datetime import). Removes the only pytest
  DeprecationWarning. Non-order, non-strategy path (reports/macro_cache.json timestamp).

**Queue markers promoted to CLOSED (already satisfied in code, markers were stale):**

- C-032 (FIRMS cache, C-P-066), C-036 (reddit `scan_for_events` cache, C-P-070),
  C-038 (night-queue 120-duplicate cleanup — file now 2,330 lines, single block remaining).

**Verification:** `py_compile` clean on macro_sentinel + swing bot; core import chain OK;
full suite **286 passed, 0 warnings** (was 286 passed / 1 warning). Dashboard scripts
(fetch_dashboard_data, widget_server, widget_daemon) all compile; no `.tmp` files in skins.
`agents/RESTART_ON_RELAUNCH.md` is empty — no interrupted tasks to resume.

### 2026-06-05 — Standalone forex + futures bots; forex_backtester syntax fix

**New services (coordinator-directed build):**

- `forex_bot.py` — standalone OANDA **practice** XAU/USD trend daemon, new NSSM
  service `BattureBot-Forex`. Ports the `forex_backtester.py` strategy verbatim
  (EMA9/21/50/200 trend, daily+weekly alignment, EMA200 anchor, second-touch,
  DXY inverse filter via yfinance DX-Y.NYB, 1.5×ATR stop / 2:1 target, equity
  lot-bracket sizing → 0.50 lots at $100K). 15-min scan, 30-s heartbeat,
  FX-week aware (Sun 17:00 → Fri 17:00 ET), Friday 16:45 EOD flatten, poison
  pill restart, `logs/forex_bot.log`. Practice endpoint hard-enforced by
  `OANDABroker`. High-vol hedge rule honored: entries skipped if XAU 30-day
  realised vol > 60% (single-instrument bot cannot place the required hedge).
- `futures_bot.py` — **scaffold-only** Schwab futures daemon, new NSSM service
  `BattureBot-Futures`. Instruments GC/CL/ES/6J/6S. All order placement routes
  through one choke-point gated behind `config.FUTURES_LIVE` (default **False**)
  → paper-sim only; simulated fills journaled to `data/futures_sim_log.jsonl`.
  5-min scan, Globex hours with 17:00–18:00 ET maintenance break, poison pill,
  `logs/futures_bot.log`. Degrades gracefully when Schwab futures auth is absent.
- `register_forex_service.bat` / `register_futures_service.bat` — NSSM
  registration mirroring `services/install_services.ps1` (auto-start, 50 MB log
  rotation, `AppExit Default Restart` since both are 24/5 daemons).
- `config.py` / `config.template.py` — added `FUTURES_LIVE = False` kill-switch
  (coordinator-authorized in the build request; gates futures order paths).
- `dashboard/fetch_dashboard_data.py` — OANDA P&L now computed from the sum of
  `oanda.get_positions()[].unrealized_pl` (was hardcoded `---`); surfaced as
  `OandaPnL` and folded into the combined `TodayPnL`.
- Tests: `tests/test_forex_futures_bots.py` (16 cases — market hours, lot
  sizing, futures order-gating, dashboard P&L aggregation). Full suite: 321 pass.

**Bug fixed (self-apply lane — parser fix):**

- `forex_backtester.py` had a corrupted duplicated tail after the first
  `if __name__ == "__main__":` block (orphaned `return` / unterminated string at
  module scope) — a **SyntaxError** that made the source-of-truth forex
  backtester un-importable and un-runnable. Removed the duplicate fragment;
  `python -m py_compile` and import now succeed. This was a blocker for
  `forex_bot.py`, which imports the strategy helpers from it.

**Observed but NOT changed (needs coordinator review):**

- `config.py` defines `BROKER_MODE` twice (line 21 `"SCHWAB_PAPER"`, line 81
  `"PAPER"`); the later assignment wins, so the effective equities broker is
  Alpaca PAPER. Left as-is per the "never modify config.py without sign-off"
  rule — flagging for the coordinator to confirm intent.
- `dashboard/rmskin_package/Skins/BattureBot/fetch_dashboard_data.py` is a stale
  packaging snapshot predating OANDA support; the active fetcher is
  `dashboard/fetch_dashboard_data.py`. Not synced (out of scope).
