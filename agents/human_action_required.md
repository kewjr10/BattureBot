# Human Action Required — blockers only a human can clear

**Purpose.** A single, loud channel for things the agent fleet *cannot* fix on
its own: missing API keys / secrets, tasks that require UAC / Administrator
elevation, broker-dashboard actions, scheduled-task (de)registration, watchlist
proposals awaiting coordinator review, and any external-account work. The
coordinator and other agents log these here instead of burying them in
`work_queue_log.md` where no human looks.

> If you are a human reading this: each **OPEN** item below needs you. Clear the
> action, then change `Status` to `RESOLVED ✓` (or delete the row) and note the
> date. Items are ordered by severity.

---

## How agents use this file

When you (any agent) discover a blocker only a human can resolve, **append** a
block under "Open items" using the format below. Do not delete or rewrite other
agents' entries. If an item you find is already listed, update its `Last seen`
date rather than adding a duplicate.

```
### <SHORT TITLE>
- **Status:** OPEN
- **Severity:** CRITICAL | HIGH | MEDIUM
- **Category:** secret/api-key | UAC/elevation | broker-dashboard | scheduled-task | watchlist | external-account | decision
- **Discovered by:** <agent name>   **First seen:** <YYYY-MM-DD>   **Last seen:** <YYYY-MM-DD>
- **Blocks:** <what is broken/blocked because of this>
- **Action required (human):** <exact command / dashboard step / decision needed>
```

Qualifying blockers (human-only): missing/expired secrets and API keys,
anything needing Administrator/UAC, Alpaca dashboard order actions, Windows Task
Scheduler add/remove/enable, NSSM service control, watchlist.json changes
(propose; coordinator approves), and any account/billing/credential task. Do
**not** put routine code proposals here — those go to your `agent_*_log.md` or
the codebase queue.

---

## Open items

### 1. ANTHROPIC_API_KEY — false alarm
- **Status:** RESOLVED ✓ 2026-06-03
- **Severity:** N/A
- **Note:** Key is set in `config.py` line 17. Diagnosis incorrectly checked `os.environ` instead of config import. No action needed.

### 2. C-P-045 — StartWhenAvailable=False on monitors + batture-service-start
- **Status:** OPEN
- **Severity:** CRITICAL
- **Category:** UAC/elevation · scheduled-task
- **Discovered by:** agent_codebase   **First seen:** 2026-06-01   **Last seen:** 2026-06-03
- **Blocks:** All 5 monitor tasks + `batture-service-start` miss their fire if the machine isn't awake at the exact trigger time → zero automated monitoring (happened all day 2026-06-01).
- **Action required (human, elevated PowerShell):**
  ```powershell
  $tasks = @('batture-monitor-pre-open','batture-service-start','batture-monitor-at-open','batture-monitor-midday','batture-monitor-pre-close')
  foreach ($t in $tasks) { $s=(Get-ScheduledTask -TaskName $t).Settings; $s.StartWhenAvailable=$true; Set-ScheduledTask -TaskName $t -Settings $s }
  ```
  **Caution:** verify `position_monitor.py` has time-window guards first (so a pre-open script doesn't run at 12:30 if the machine wakes mid-afternoon).

### 3. DDOG orphan option order firing CRITICAL hourly
- **Status:** OPEN
- **Severity:** CRITICAL
- **Category:** broker-dashboard
- **Discovered by:** agent_position_monitor   **First seen:** 2026-05-31   **Last seen:** 2026-06-03
- **Blocks:** `DDOG260918P00070000` (x2) keeps triggering a CRITICAL position-monitor alert every hour.
- **Action required (human):** Cancel via the Alpaca dashboard. Order ID `464278ba-652b-43d2-9785-7e509430bf72`. (Agents must not cancel orders from a research task.)

### 4. Zombie claude.exe processes accumulating
- **Status:** OPEN
- **Severity:** CRITICAL
- **Category:** UAC/elevation
- **Discovered by:** agent_codebase   **First seen:** 2026-05-30   **Last seen:** 2026-06-03
- **Blocks:** Headless `claude.exe` processes pile up (~1/hr historically). The runner now has the C-P-039 per-attempt backstop, but the already-accumulated backlog needs a one-time sweep.
- **Action required (human):** `Get-Process claude | Where-Object {$_.MainWindowTitle -ne 'Claude'} | Stop-Process -Force`

### 5. C-P-035 — SmartResume duplicate scheduled task
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** Deleted by coordinator via `schtasks /delete /tn "BattureBot-SmartResume" /f`. Re-registration pending (low priority).

### 6. agent_wheel de-scheduling
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** Task `BattureBot-kaizen-wheel` does not exist on the machine — no action needed. C-014 (WHEEL backtester) queued to overnight agents; C-015 done. Wheel agent will run when backtester is ready.

### 7. batture-trading-bot scheduled task DISABLED
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** Coordinator decided NSSM-only model. Task deleted via `schtasks /delete /tn "batture-trading-bot" /f`. BattureBot-Main NSSM service is sole start mechanism.

### 8. moonshot_positions.json missing
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** Coordinator approved MOONSHOT live. Seeded `data/moonshot_positions.json` with empty-list state `[]` (the schema `_load_positions()` expects — a JSON array of position dicts, empty on first load). Verified: `moonshot_layer` imports clean, `MoonshotLayer` class loads, positions=0. Layer is wired into `swing_trading_bot_v2.py` (init line 1919, `check_exits` line 2885, `check_entry` line 2906).

### 9. C-014 — WHEEL layer not simulated in backtester.py
- **Status:** OPEN
- **Severity:** HIGH
- **Category:** decision
- **Discovered by:** agent_wheel   **First seen:** 2026-05-31   **Last seen:** 2026-06-03
- **Blocks:** No WHEEL simulation exists in `backtester.py`, so no KAIZEN gate is possible for the wheel layer (root cause of item 6).
- **Action required (human/coordinator):** Approve and schedule the build of WHEEL backtest support (touches `backtester.py` strategy logic → coordinator-gated, cannot be self-applied).

### 10. C-015 — target_delta is a hardcoded literal
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** `WHEEL_TARGET_DELTA = 0.25` extracted to module-level constant in `wheel_layer.py`. 3 replacements, 141 tests passing.

### 11. NSSM BattureBot-Main service control requires Admin
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** `batture-service-start` scheduled task registered today. Agents can trigger `schtasks /run /tn "batture-service-start"` without elevation. `batture-trading-bot` deleted (item 6). Restart path exists.

### 12. C-025 — BP_ENCUMBRANCE hedge rounding blocks QQQ/SMH
- **Status:** RESOLVED ✓ 2026-06-03
- **Note:** Coordinator approved overhedge policy. Rounding changed from `floor` to `ceil` in `_place_hedge()` — 77sh QQQ → 1 contract, 38sh SMH → 1 contract. 141 tests passing.

### 14. `batture-pending-exits` scheduled task never registered — 4 option exits stuck
- **Status:** OPEN
- **Severity:** HIGH
- **Category:** scheduled-task · UAC/elevation
- **Discovered by:** agent_kaizen (kaizen audit 2026-06-03)   **First seen:** 2026-06-04   **Last seen:** 2026-06-04
- **Blocks:** `data/pending_exits.json` has 4 unexecuted EXIT signals (DDOG260918P00070000 ×2, SPY260710P00722000 ×1, AAPL260717P00300000 ×1, AAPL260717P00295000 ×18) bleeding premium and tying up margin. `setup_pending_exits_schedule.ps1` was authored but never run (registration requires admin per same elevation gotcha as NSSM).
- **Action required (human, elevated shell):**
  Option A — Register the scheduled task (runs every 10 min during market hours going forward):
  ```powershell
  # From elevated PowerShell:
  Set-ExecutionPolicy RemoteSigned -Scope Process
  C:\Users\kewjr\BattureBot\setup_pending_exits_schedule.ps1
  ```
  Option B — Run execute_pending_exits.ps1 once now to drain the 4 queued exits (then register task as above):
  ```powershell
  C:\Users\kewjr\BattureBot\execute_pending_exits.ps1
  ```
  **Note:** These are orphaned option legs the bot already decided to close. Not new trades.

### 13. BattureBot-Main running stale code — service restart required
- **Status:** OPEN — LIKELY RESOLVED, COORDINATOR VERIFICATION NEEDED
- **Severity:** CRITICAL → DOWNGRADE TO LOW pending coordinator confirmation
- **Category:** scheduled-task
- **Discovered by:** agent_swing (N-002 overnight review)   **First seen:** 2026-06-04   **Last seen:** 2026-06-04 (agent_macro M-000 afternoon session)
- **Evidence of potential resolution (2026-06-04 13:18 ET):** June 4 trading_bot_v2.log shows ZERO signal_below_threshold exits. Bot opened SPY (score 8.5, TRENDING), LLY (8.5), DAL (9.0), GS (9.0 — confidence gate blocked) — all using clean STOP/TARGET/TIME exit logic per current code. No churn pattern observed. Bot appears to be running new code.
- **Action required (coordinator):** Verify via `nssm status BattureBot-Main` that the service was restarted and confirm the process start time is after the last `git status M swing_trading_bot_v2.py` modification. If confirmed, mark RESOLVED and close. If uncertain, run `schtasks /run /tn "batture-service-start"` to force a fresh start.
- **Secondary check:** `data/pending_exits.json` is now EMPTY (was 4 option legs). Verify these were executed via Alpaca dashboard and not silently cleared. DDOG260918P00070000 ×2 still listed in item 3 above — confirm status.

### 15. OANDA practice credentials — forex_broker.py blocked until set
- **Status:** OPEN
- **Severity:** HIGH
- **Category:** secret/api-key
- **Discovered by:** agent_kaizen (FOREX-002 build)   **First seen:** 2026-06-04   **Last seen:** 2026-06-04
- **Blocks:** `forex_broker.OANDABroker` raises `RuntimeError` on instantiation until both values are set. The Forex layer cannot connect to OANDA practice.
- **Action required (human):** Append the following two lines to `config.py` (do NOT regenerate the file — append only, per the header warning):
  ```python
  OANDA_API_KEY    = ""      # paste from OANDA practice account: My Account → Manage API Access
  OANDA_ACCOUNT_ID = ""      # paste from OANDA practice account: e.g. 001-001-XXXXXXX-001
  ```
  Steps:
  1. Log in at https://www.oanda.com and switch to the **Practice** account.
  2. Go to **My Account → Manage API Access** → generate a practice API token.
  3. Copy the account ID from the practice account dashboard (format: `001-001-XXXXXXX-001`).
  4. Paste both values into `config.py` between the Alpaca block and the Broker selection block.

### 16. Switch bot to Schwab paperMoney
- **Status:** OPEN
- **Severity:** HIGH
- **Category:** decision + config
- **Discovered by:** agent_kaizen (SCHWAB-002)   **First seen:** 2026-06-04   **Last seen:** 2026-06-04
- **Blocks:** Bot continues running on Alpaca paper until these steps are completed.
- **Action required (human):**

  **Step A — Get the paper account hash**
  ```powershell
  cd C:\Users\kewjr\BattureBot
  python -c "
  import sys; sys.path.insert(0,'.')
  import config, requests
  from schwab_auth import SchwabTokenManager
  tm = SchwabTokenManager(config.SCHWAB_CLIENT_ID, config.SCHWAB_CLIENT_SECRET)
  tok = tm.get_access_token()
  r = requests.get('https://api.schwabapi.com/trader/v1/accounts/accountNumbers',
                    headers={'Authorization': f'Bearer {tok}'}, timeout=10)
  import json; print(json.dumps(r.json(), indent=2))
  "
  ```
  This prints all your Schwab accounts with their `hashValue`.
  Identify which `accountNumber` is your paperMoney / practice account and note its `hashValue`.

  **Step B — Update config.py** (append only — do NOT regenerate the file):
  ```python
  SCHWAB_PAPER_ACCOUNT_HASH = "<hashValue from Step A>"
  BROKER_MODE = "SCHWAB_PAPER"
  ```

  **Step C — Run the connection test**
  ```powershell
  cd C:\Users\kewjr\BattureBot
  python schwab_connection_test.py
  ```
  All 6 checks must pass (✓). The test is read-only — no orders are placed.

  **Step D — Restart BattureBot-Main**
  ```powershell
  schtasks /run /tn "batture-service-start"
  ```
  Wait ~30 seconds, then verify: `nssm status BattureBot-Main` shows `SERVICE_RUNNING`.

- **Notes:**
  - Refresh token in `schwab_tokens.json` is valid until ~2026-06-09 (saved 2026-06-02, 7-day window).
  - After 7 days, re-run `python schwab_auth.py` to re-authenticate.
  - Schwab paperMoney does NOT support options orders — the options/wheel layer will degrade gracefully (hasattr guards in place).
  - To revert to Alpaca: change `BROKER_MODE = "PAPER"` in config.py and restart.

---

## Resolved

_Move cleared items here with the resolution date, or delete them. (None yet.)_
