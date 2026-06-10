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
- **Status:** RESOLVED ✓ 2026-06-09 — Already implemented as C-P-077. `_build_wheel_calendar` and full WHEEL simulation logic exist in `backtester.py` (lines 102–111, 713–767, 791, 956–965, 1075–1107). WHEEL trades appear in `backtest_results.txt`. Coordinator approved 2026-06-09.
- **Note:** Astronomical P&L overflow in backtest output is a MOONSHOT bug (MOON_LEVERAGE=25× uncapped), NOT a WHEEL bug — tracked separately.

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
- **Status:** RESOLVED ✓ 2026-06-08 — both OANDA_API_KEY and OANDA_ACCOUNT_ID confirmed present in config.py by coordinator.
- **Severity:** N/A
- **Category:** secret/api-key
- **Discovered by:** agent_kaizen (FOREX-002 build)   **First seen:** 2026-06-04   **Last seen:** 2026-06-08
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
- **Status:** RESOLVED ✓ 2026-06-08 — CANCELLED (not feasible)
- **Severity:** N/A
- **Category:** decision + config
- **Discovered by:** agent_kaizen (SCHWAB-002)   **First seen:** 2026-06-04   **Last seen:** 2026-06-08
- **Resolution:** Schwab paperMoney does NOT support API access. Cannot be used as a paper trading broker for the bot. Bot remains on Alpaca paper until live Schwab migration is ready.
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

### 17. forex get_candles 401 — diagnosed (stale-token artifact, now clear) + hardening proposal
- **Status:** OPEN (coordinator decision — no human secret needed; flagged per task instruction "do NOT modify config.py or credentials")
- **Severity:** LOW
- **Category:** decision
- **Discovered by:** agent_codebase (FOREX multi-pair task)   **First seen:** 2026-06-09   **Last seen:** 2026-06-09
- **Blocks:** Nothing currently — the symptom no longer reproduces. Logged so the coordinator can decide on the optional hardening below and confirm the token.
- **Diagnosis (evidence-based):**
  - Symptom in `logs/forex_broker.log`: `get_account` succeeds repeatedly (`OANDA practice connected — equity: …`) while `get_candles(XAU_USD, H1, 200)` returns `[401] Unauthorized`. **All 401 log lines are dated 2026-06-04/05.**
  - **Reproduction now (2026-06-09, interactive, read-only GET, no orders):** with the *current* `config.py` token, **both** `get_account` **and** `get_candles` succeed; all 9 target instruments (XAU/XAG + 7 majors) return candles; 30 rapid-fire H1 candle calls → 0 failures. oandapyV20 0.7.2.
  - **Request comparison:** the two calls share the *same* `oandapyV20.API` client, the *same* Bearer token, and identical headers — they differ only in path (`/v3/accounts/{id}` vs `/v3/instruments/{inst}/candles`), same practice host. So the historical 401 was **not** a request-construction bug and **not** a "token missing in the scheduled-task environment" (the token was demonstrably present — `get_account` succeeded in the same process).
  - **Root cause:** the 401 logs (06-04/05) **predate** the credential finalization in item 15 (RESOLVED 2026-06-08). The pattern of ~25 `OANDABroker` constructions per ~50 ms burst before each single candles 401 is consistent with a **regenerating/propagating practice token** — some endpoints honoring a cached auth while `/v3/instruments` briefly rejected — compounded by **many short-lived broker instances sharing one token**. Once the token was finalized (06-08) the symptom cleared, which matches today's all-green reproduction.
- **Action required / recommendation (coordinator):**
  1. **Confirm** the `config.py` `OANDA_API_KEY` matches the *current* token on the OANDA practice dashboard (rules out a future stale-token recurrence). I cannot read/modify credentials.
  2. **Optional hardening (forex_broker.py, read-only candle path — coordinator-gated as it touches the broker adapter):** add a bounded retry-with-backoff (e.g. 3 tries, 0.5/1/2 s) on transient `401`/`429` in `get_candles`, and prefer **one shared `OANDABroker` reused across the scan** over constructing many instances (the multi-pair `forex_bot.py` refactor already uses a single shared broker, so this churn source is largely removed for the bot — the dashboard's separate `OANDABroker` per refresh remains).
  - No code changed for this item per the task's "diagnose, don't touch credentials" instruction.

### 18. forex per-trade sizing is gold-calibrated — FX majors get near-zero notional (coordinator review)
- **Status:** OPEN (coordinator decision — sizing is a strategy parameter, gated per CLAUDE.md)
- **Severity:** MEDIUM
- **Category:** decision
- **Discovered by:** agent_codebase (FOREX multi-pair task)   **First seen:** 2026-06-09   **Last seen:** 2026-06-09
- **Blocks:** The coordinator's "every dollar working" goal for the FX majors specifically. The instrument-universe + concurrency expansion shipped; sizing was deliberately **left unchanged** because per-trade risk is a coordinator-gated strategy parameter.
- **Problem:** Live sizing is `get_lot_size(equity)` → `lots_to_units(lots) = round(lots × 100)`. This is **oz-based (gold)**: at ~$100K equity, 0.50 lots → **50 units**.
  - XAU_USD: 50 units = 50 oz ≈ **$214K notional** (~2× equity; fine on a 50:1 account). ✓
  - EUR_USD / any FX major: 50 units = **50 units of base currency ≈ $50–$65 notional** — economically negligible. A meaningful OANDA FX lot is ≥1,000 units (micro), 10,000 (mini), 100,000 (standard). So FX-major entries currently put almost no capital to work.
- **Recommendation (coordinator-gated — needs sign-off + a backtest, per "implement the higher-tested result"):** introduce instrument-class-aware sizing: keep metals oz-based as today; size **FX majors by base-currency units to a target 1–2% per-trade risk of equity given the 1.5×ATR stop** (`units = risk_$ / (ATR_stop_distance_in_quote × pip_value)`). Keep per-trade risk at 1–2% (unchanged intent). This is a `forex_broker`/sizing change on the order path → coordinator queue; queued for backtest as **N-015** below.
- **Couples to the concentration cap (added 2026-06-09):** the new `CONCENTRATION_CAP_PCT = 0.33` net-directional guard in `forex_bot.py` is **notional-based**. Its *logic* (only a STACKED currency — ≥2 same-direction positions — can breach) is sizing-independent and correct now. But the *numeric threshold* is sizing-coupled: under the current oz stub, a single XAU position (~$214K) dwarfs FX positions (~$60), so the cap's effect on a mixed metals+FX book is distorted until sizing is fixed. The cap and the sizing fix must be **calibrated together** in N-015 (which sweeps `CONCENTRATION_CAP_PCT` ∈ {0.25, 0.33, 0.50} under realistic FX sizing). Do not treat 0.33 as validated until then.

### 19. FIRMS+Bluesky corroboration scoring (+2) — built, gated, awaiting sign-off
- **Status:** OPEN (coordinator decision — scoring weight, gated per CLAUDE.md)
- **Severity:** MEDIUM
- **Category:** decision
- **Discovered by:** agent_codebase (strategic-locations / signal-fusion task)   **First seen:** 2026-06-09   **Last seen:** 2026-06-09
- **Blocks:** Activating the satellite+social corroboration bonus that fuses Tier-1 (NASA FIRMS thermal) and Tier-3 (Bluesky social) signals on the same strategic location.
- **What shipped (safe, dormant):** Pure join `data_sources.strategic_targets.corroborate_signals(firms_ts_by_location, bluesky_ts_by_location, window_hours=4.0)` + wiring `macro_sentinel.analyze_strategic_corroboration()` registered in `get_signal_block` as the `corroboration` source and added to the aggregated `all_events` risk stream. Fully unit-tested (14 tests).
- **Why gated:** It adds **+2 to the conflict score** when a FIRMS detection and a Bluesky post tagged to the SAME `location_id` fall within a 4h window — a **scoring-weight / strategy-parameter** change, which is OUTSIDE the self-apply lane. Live risk feeds `MACRO_RISK_HALT`/`MACRO_RISK_CLOSE`, so this needs coordinator approval before it can move money.
- **Current live effect:** NONE. `macro_sentinel._CORROBORATION_SCORING_ENABLED = False`, so `_run_corroboration` returns `[]` and scoring is unchanged.
- **Action required (coordinator):** Approve the +2 weight (and the 4h window / `CORROBORATION_SCORE` / `CORROBORATION_WINDOW_HOURS` defaults). On approval, the one-line activation is `_CORROBORATION_SCORING_ENABLED = True` in `macro_sentinel.py`. Per "implement the higher-tested result," consider requesting a backtest of the +2 magnitude before enabling.

### 20. CDSE / Copernicus account "not fully set up" — SAR signal source down
- **Status:** OPEN
- **Severity:** HIGH
- **Category:** external-account
- **Discovered by:** agent_codebase (SAR OAuth 400 repair task)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** The entire Sentinel-1 SAR signal layer (`SignalHealth_SAR = error`). No CDSE access token can be issued, so `data_sources/sentinel_sar.py` cannot query the OData catalog or download scenes — the Tier-1 satellite corroboration behind FIRMS thermal hits is offline.
- **Root cause (proven, not a code bug):** The CDSE OAuth flow is correctly constructed. The token endpoint returns `HTTP 400 {"error":"invalid_grant","error_description":"Account is not fully set up"}`. A deliberately-wrong-password control returns a *different* error (`HTTP 401 "Invalid user credentials"`), which proves the stored credentials (`config.COPERNICUS_USER` = `Kewjr10@gmail.com`) are **valid** and the block is a server-side Keycloak **required-action** on the account (most commonly: accept updated Terms & Conditions, verify email, or complete MFA/2FA enrollment). No grant_type/endpoint/scope/encoding change can bypass an interactive required-action — and the client_credentials alternative requires logging into the same dashboard first.
- **Action required (human):** Log into <https://dataspace.copernicus.eu/> as `Kewjr10@gmail.com` and complete whatever pending account action the portal shows (accept new T&C / verify email / finish MFA setup). Then re-run `python -c "from data_sources import sentinel_sar as s; print(s.health_status())"` — it should report `status: ok/stale` instead of the `"Account is not fully set up"` error. No code change is pending on this; the fetcher now logs the precise reason so recurrence is self-diagnosing.

### 21. CrowdIntel Terminal — paid subscription decision (smart-money layer is intentionally dormant)
- **Status:** OPEN
- **Severity:** MEDIUM
- **Category:** decision · secret/api-key · external-account
- **Discovered by:** agent_codebase (CrowdIntel signal-source repair task)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** Nothing trading-critical. `data_sources/crowdintel_fetcher.py` is a **standby scaffold by design** — it self-gates to no-op until `CROWDINTEL_API_KEY` is set, so it has never written `data/crowdintel_cache.json`. It is already wired into `macro_sentinel.get_signal_block()` (pre-open `morning_scan.py` + live `swing_trading_bot_v2.py`), so the cache will populate automatically on the first successful call the moment a key exists — **no further code wiring is needed.**
- **Root cause of the "CrowdIntel = error" alarm (fixed, code-side):** the SignalHealth probe graded CrowdIntel purely by cache-file mtime, so a deliberately-dormant, never-subscribed module read as `error` (same false-alarm class as the OANDA/SAR "configured?" checks). Fixed in `dashboard/fetch_dashboard_data.py` via a new `_crowdintel_status()` helper: it now reports **`standby`** when no key is configured, and only grades by cache age once active. Live `.inc` now shows `SignalHealth_CrowdIntel=standby`. This is the honest state — nothing is broken.
- **Action required (human / coordinator — the only thing an agent cannot do):** Decide whether the smart-money positioning layer is worth $99/mo (crowdintel.xyz/pricing/terminal). If yes: subscribe, then add `CROWDINTEL_API_KEY` to `config.py` (coordinator sign-off required per Hard rules — agents must not touch `config.py`) and re-verify the REST base URL + response shapes against the live API docs (the fetcher's parsing is best-effort and untested against the real API). After the key is live, confirm with `python -c "from data_sources import crowdintel_fetcher as ci; print(ci.is_active(), ci.get_market_movers())"` and check `data/crowdintel_cache.json` appears. If no: leave dormant — `standby` is the correct, non-alarming state.

---

## Resolved

_Move cleared items here with the resolution date, or delete them. (None yet.)_
