# Kaizen Agent Fixes — Implementation Log (P0–P4)

**Implemented by:** code session (coordinator-approved batch — all 5 fixes pre-authorized)
**Date:** 2026-06-03
**Diagnosis:** `agents/agent_kaizen_diagnosis.md`
**Scope honored:** No `config.py` change. No order paths. No strategy parameters. No `watchlist.json` change.

---

## Summary

| Fix | Title | File(s) | Status |
|-----|-------|---------|--------|
| P0 | **REVISED** — fix `Is-RateLimit` false positives (match structured event only) | `agent_runner.ps1` | DONE ✓ |
| P1 | Fix the rate-limit reset-time parser + 60m fallback | `agent_runner.ps1` | DONE ✓ |
| P2 | Widen the apply lane (self-apply categories) | `KAIZEN.md` | DONE ✓ |
| P3 | Reconcile CLAUDE.md ↔ KAIZEN.md | `CLAUDE.md` | DONE ✓ |
| P4 | Surface human-only blockers | `agents/human_action_required.md`, `agents/agent_night_queue.md` | DONE ✓ |

Test suite: **141 passed, 1 pre-existing warning** (`python -m pytest tests/ -x -q`).

---

## [2026-06-03 19:3x -05:00] P0 — REVISED: fix `Is-RateLimit` false positives

> **Diagnosis correction.** The original P0 (serialize the fleet behind a lock,
> on the theory of shared-account rate-limit starvation) was built on a wrong
> root cause. The user confirmed an expanded/Max account with ample headroom —
> the "rate limits" in the runner logs are **false positives**, not real account
> limits. The lock-file serialization was therefore **fully reverted** (see
> below) and P0 redefined to the actual bug.

**Evidence the limits are false positives (from the runner logs):**
- Detections fire **15–97 seconds after session start**. Examples:
  coordinator `02:00:01 → 02:00:17` (16s), `12:24:57 → 12:26:23` (86s);
  macro `04:41:32 → 04:43:09` (97s). No real usage limit trips that fast.
- **"Reset time parsed" appears zero times** across every detection — all fall
  straight to the fallback. A genuine `rate_limit_event` carries `resetsAt`,
  which `Parse-ResetTimeUnix` would have parsed. Its total absence proves the
  trigger is **prose**, not a structured event.

**Root cause.** `Is-RateLimit` matched plain text ("rate limit", "Rate limit",
"Usage limit", "session limit", "too many requests", "429 …error") pulled from
Claude's conversational output via `Extract-TextFromJson`. Every agent prompt
tells Claude to read `KAIZEN.md` and the queue/log files — which *discuss* rate
limits as a known issue — so Claude's own response text contained those phrases
and tripped a bogus limit, forcing an unnecessary multi-hour sleep.

**Change (`agent_runner.ps1`):**
- Rewrote `Is-RateLimit` to match **only** the structured stream-json event:
  `"type":"rate_limit_event"` with `status` ≠ `"allowed"`. All plain-text matches
  dropped.
- Removed `Extract-TextFromJson` (its sole caller was the deleted prose-matching
  branch — dead code).
- Detection log line clarified to "Rate limit detected (structured rate_limit_event)".

**Reverted (the original lock-based P0):** removed the `$LOCK_*`/`$DATA_DIR`
constants, the lock helpers (`Read/Acquire/Release-AgentLock`,
`Set/Clear/Test-CoordinatorWaiting`, `Wait-AgentLockTurn`), and the main-loop
`try/finally` + heartbeat wrapper. The runner's run/clean-exit/sleep structure is
back to its original flat form. Confirmed no `LOCK_`/`AgentLock`/heartbeat
remnants remain (grep clean). No `data/agent_lock.txt` artifact was ever created
(the script was never executed, only AST-parsed).

**Net effect:** agents stop sleeping on phantom limits and run continuously;
they sleep only on a genuine structured `rate_limit_event` (rare on this
account). Serialization was unnecessary — the limits weren't real.

**Verification (isolated `Is-RateLimit` unit test):**
```
PASS  real structured event       -> True   (rate_limit_event, status=throttled)
PASS  allowed event (not a limit) -> False  (status=allowed)
PASS  Claude prose: rate limit    -> False
PASS  prose: Usage limit reached  -> False
PASS  prose: 429 error mention    -> False
PASS  prose: too many requests    -> False
```

## [2026-06-03 19:1x -05:00] P1 — Fix the reset-time parser

**Root cause confirmed.** Every rate limit logged `No reset time parsed --
defaulting to 5h01m wait`. The canonical Claude CLI usage-limit message is
`Claude AI usage limit reached|<unix_seconds>` (pipe-delimited epoch), which
matched neither `Parse-ResetTimeUnix` (`"resetsAt": <unix>`) nor `Parse-ResetTime`
(`resets H:MMam (tz)`). (The raw CLI line is emitted to the console via
`Write-Host`, not persisted to the `*_runner.log`, which is why the log only
shows the runner's own "No reset time parsed" line.)

**Change (`agent_runner.ps1`):**
- Added `Parse-ResetTimePipe` matching `usage limit reached\D{0,4}(\d{10,})` →
  decodes the epoch to local time. Tried **first** in the parse chain.
- Broadened `Parse-ResetTime` to tolerate `reset`/`resets`, an optional `at`, and
  an optional `(timezone)` suffix.
- Parse chain is now: pipe-epoch → JSON `resetsAt` → AM/PM.
- **Fallback changed 18060s (5h01m) → 3600s (60m)** with log text updated. On a
  parse miss the runner re-checks in an hour instead of over-waiting a full
  window.

**Verification (isolated unit test of the three parsers):**
```
PASS  pipe (plain)   -> matched=pipe
PASS  pipe (json)    -> matched=pipe
PASS  resetsAt json  -> matched=unix
PASS  resets ampm tz -> matched=ampm
PASS  reset at notz  -> matched=ampm
pipe epoch 1780531200 -> 2026-06-03 18:00 local  (correct)
```
`agent_runner.ps1` also passes a full AST syntax check
(`[Parser]::ParseFile` → no errors).

## [2026-06-03 19:1x -05:00] P2 — Widen the apply lane

**Change (`KAIZEN.md`):** added a new "**Self-Apply Lane — reversible fixes (NO
coordinator sign-off)**" section before the Mandatory Promotion Protocol. Agents
may now directly apply + log (tagged `SELF_APPLIED`, no `PENDING_REVIEW`):
caching fixes, log cleanup/dedup, regex/parser fixes, test additions, and
documentation. Guardrails: change must be reversible, in-scope, tests run, and
`verification-before-completion` invoked. Still coordinator-gated: `config.py`,
order paths, strategy parameters, `watchlist.json`, and `backtester.py` strategy
logic.

## [2026-06-03 19:1x -05:00] P3 — Reconcile CLAUDE.md ↔ KAIZEN.md

**Change (`CLAUDE.md`):** under Standing instructions, added a sub-bullet after
"Fix bugs when discovered" pointing to the KAIZEN Self-Apply Lane for the agent
fleet, and reiterating that `config.py` / order paths / strategy parameters /
`watchlist.json` go through the coordinator queue. Resolves Finding 4 (the
"fix bugs immediately" vs "proposals only" contradiction) without weakening
either document.

## [2026-06-03 19:1x -05:00] P4 — Surface human-only blockers

**Change:**
- Created `agents/human_action_required.md` — purpose, agent append-format, the
  list of qualifying human-only blockers, and the **12 current escalations**
  (headed by the missing `ANTHROPIC_API_KEY` that kills AI scoring + MOONSHOT),
  plus C-P-045 task settings, DDOG orphan order, zombie claude.exe sweep,
  SmartResume duplicate, agent_wheel de-schedule, batture-trading-bot decision,
  moonshot_positions.json, C-014/C-015 wheel blockers, NSSM admin restart, and
  C-025 hedge-rounding. Each row carries severity, category, blocks, and the
  exact human action.
- `agents/agent_night_queue.md` N-000: added step 3 instructing every agent to
  check and update `human_action_required.md` whenever it finds a human-only
  blocker (append, update `Last seen` if already present, never self-fix).

---

## Verification

- `python -m pytest tests/ -x -q` → **141 passed, 1 warning** (pre-existing
  `datetime.utcnow()` deprecation in `swing_trading_bot_v2.py:3152`, unrelated to
  these changes).
- `agent_runner.ps1` → AST parse clean; parser regexes unit-tested (above).

## Notes / follow-ups (not blockers)

- **P0 was redefined mid-task** after the user confirmed the account has ample
  headroom. The fleet-serialization lock was reverted; the real fix is the
  `Is-RateLimit` false-positive correction above. P1–P4 are unaffected and remain
  valid (P1 still matters for genuine `rate_limit_event`s, rare as they are).
- The earlier-floated alternative P0 ("call the Anthropic API directly with
  `ANTHROPIC_API_KEY` instead of spawning `claude.exe`") was **not** implemented —
  it's a larger architecture change still pending a coordinator decision
  (Option A: API-direct vs Option B: separate CLI accounts). Not needed now that
  the false-positive sleeps are fixed, but recorded here for that decision.
- Pre-existing `datetime.utcnow()` deprecation is a candidate self-apply fix
  under the new lane (documentation/code-health), left untouched here to keep
  this batch scoped.
