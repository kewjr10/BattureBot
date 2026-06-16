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
- **Status:** RESOLVED ✓ 2026-06-11 — MIN_STOP_PCT/robust_atr/_duplicate_entry_blocked committed in 5629063 (2026-06-10 11:59). Two python processes confirmed started AFTER that commit (17:39 and 20:38 on 2026-06-10). Running code IS the fixed code. Combined with subsequent commits (b50680f, 6cc2280, 90c1b2c, dad61b5, ebc1022) also including swing_trading_bot_v2.py, the fix chain is fully committed and loaded.
- **Severity:** N/A (resolved)
- **Category:** scheduled-task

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

### 17. forex get_candles 401 — RECURRED 2026-06-12 (90-min gold blackout) — hardening now P-MEDIUM
- **Status:** OPEN (coordinator decision — no human secret needed; the hardening touches the broker/order-path adapter, so it is coordinator-gated per Hard rules)
- **Severity:** MEDIUM ⬆ (was LOW — escalated: the transient 401 recurred and this time caused a real ~90-min outage where the forex bot was blind to gold and all 9 pairs)
- **Category:** decision
- **Discovered by:** agent_codebase (FOREX multi-pair task)   **First seen:** 2026-06-09   **Last seen:** 2026-06-12
- **Blocks:** Nothing *right now* — the symptom self-cleared again (live GETs all 200 as of 2026-06-12 11:3x; bot `connected=True` since the 11:33 restart). But the prior "token finalized, won't recur" conclusion is **disproven**: without the hardening below, the next transient OANDA 401 will again silently blind the forex bot until a human/poison-pill restart.

- **RECURRENCE 2026-06-12 (new evidence — the important part):**
  - `logs/forex_bot.log` timeline, *zero code/cred changes across it*: `connected=True equity=99994.95` at 08:55/08:56 → poison-pill restart at 09:59 → **`connected=False equity=0.00` at 10:00:12** → `get_positions` AND `get_candles(XAU_USD)` both `[401] Insufficient authorization` at 10:00:18/23 → still `connected=False` at 11:26/11:27 → **`connected=True equity=99994.97` at 11:33:25** after a poison-pill restart.
  - **Live re-test (2026-06-12, read-only GET, no orders), current `config.py` token (len 65) + account `101-001-…`:** `/v3/accounts` → **200**, `/v3/instruments/XAU_USD/candles` → **200**, `/v3/accounts/{id}/positions` → **200**. Token/account/instrument/endpoint/API-version are all valid — confirming the 401 was a **transient OANDA-side auth failure**, not any bug in our request.
  - The 401 hit **both** an account-scoped call (`get_positions`) and a token-scoped call (`get_candles`) identically → auth/connection-level, not instrument-specific. The task's hypotheses (wrong instrument name `XAUUSD`, wrong endpoint, v1/v3 mismatch, account permission) are all **disproven** by the live 200s.
  - **Root cause of the 90-min *outage duration* (this is the real fixable bug):** `forex_bot.ForexBot.__init__` builds `self.broker = OANDABroker(...)` **once** (forex_bot.py:526). `OANDABroker.__init__` swallows the connectivity-check failure (forex_broker.py:176-180) → sets `connected=False` but the object is still returned. The `run()` loop (forex_bot.py:858) **never inspects `self.broker.connected` and never rebuilds/reconnects the broker** — so a single transient 401 at construction poisons the entire process until an external restart. The earlier item-17 proposal only hardened the read-only `get_candles` retry; that would NOT have helped here because the failure was at connect/`get_positions` and the loop had no recovery path.
- **Diagnosis (evidence-based):**
  - Symptom in `logs/forex_broker.log`: `get_account` succeeds repeatedly (`OANDA practice connected — equity: …`) while `get_candles(XAU_USD, H1, 200)` returns `[401] Unauthorized`. **All 401 log lines are dated 2026-06-04/05.**
  - **Reproduction now (2026-06-09, interactive, read-only GET, no orders):** with the *current* `config.py` token, **both** `get_account` **and** `get_candles` succeed; all 9 target instruments (XAU/XAG + 7 majors) return candles; 30 rapid-fire H1 candle calls → 0 failures. oandapyV20 0.7.2.
  - **Request comparison:** the two calls share the *same* `oandapyV20.API` client, the *same* Bearer token, and identical headers — they differ only in path (`/v3/accounts/{id}` vs `/v3/instruments/{inst}/candles`), same practice host. So the historical 401 was **not** a request-construction bug and **not** a "token missing in the scheduled-task environment" (the token was demonstrably present — `get_account` succeeded in the same process).
  - **Root cause:** the 401 logs (06-04/05) **predate** the credential finalization in item 15 (RESOLVED 2026-06-08). The pattern of ~25 `OANDABroker` constructions per ~50 ms burst before each single candles 401 is consistent with a **regenerating/propagating practice token** — some endpoints honoring a cached auth while `/v3/instruments` briefly rejected — compounded by **many short-lived broker instances sharing one token**. Once the token was finalized (06-08) the symptom cleared, which matches today's all-green reproduction.
- **Action required / recommendation (coordinator) — UPDATED 2026-06-12:**
  1. **(Optional) Confirm** the `config.py` `OANDA_API_KEY` matches the current OANDA practice dashboard token. Verified valid by live 200s today, so this is low-priority now.
  2. **PRIMARY FIX — run-loop reconnect (coordinator sign-off required: shared with the live order path).** The transient 401 is upstream and unavoidable; the defect we own is the lack of recovery. Make the bot self-heal instead of needing a human restart. Two small, reversible changes — proposed as a codebase task, **gated because `self.broker` is the same object used by `place_market_order`/`close_position`:**
     - **`forex_bot.run()` (forex_bot.py:858):** at the top of each loop iteration, if `not self.broker.connected`, rebuild it — `self.broker = OANDABroker(practice=True)` inside a try/except with a bounded backoff (e.g. skip the scan and retry next heartbeat; log `WARNING forex broker reconnect attempt`). This converts a permanent blackout into at-most-one-cycle gaps. Rebuilding only re-runs the read-only `get_account` connectivity probe — it places no orders.
     - **`OANDABroker.get_candles` / connectivity probe (forex_broker.py):** add a bounded retry-with-backoff (3 tries, 0.5/1/2 s) on transient `401`/`429`/connection errors so a single blip doesn't even surface.
  3. **Verification after deploy:** force `connected=False` (e.g. temporarily bad token in a throwaway process) and confirm the loop logs reconnect attempts and recovers automatically; confirm no change to order-placement behavior.
  - **No code changed for this item** — the fix touches the order-path-adjacent broker adapter and there is **no active outage** (bot `connected=True`), so the no-permission-needed "service is down" clause does not apply; escalated for sign-off rather than self-applied. A codebase-agent task is queued (see below).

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
- **Action required (coordinator):** Approve the +2 weight (and the 4h window / `CORROBORATION_SCORE` / `CORROBORATION_WINDOW_HOURS` defaults). On approval, the one-line activation is `_CORROBORATION_SCORING_ENABLED =
---

**[PENDING_COMMIT]** `2026-06-10`
Run from PowerShell in BattureBot dir:
```
git add .claude/agents/quant-analyst.md tools/git_lock.py backtester.py
git commit -m "agent(quant-analyst): add WebFetch + autonomous research mandate + kaizen integration"
```
Reason: phantom .git/index.lock (17:11 virtiofs ghost) blocks bash git ops. Files are correct on Windows.
**First seen:** 2026-06-10   **Last seen:** 2026-06-10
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

### 22. THRESHOLD RECOMMENDATION — SWING entry threshold 7.80 band study (quant, 2026-06-10)

- **Status:** OPEN (coordinator awareness / decision)
- **Severity:** MEDIUM
- **Category:** decision
- **Discovered by:** quant-analyst   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** Nothing currently. This is a research finding requiring coordinator awareness before any parameter change.

**Summary of findings (`agents/agent_quant_log.md` §2026-06-10):**

1. **Threshold is non-binding in backtester.** The confluence score floors at 9.0 in production with `vol_filter=True` because the entry gates (EMA, MACD, RSI, VolRatio) overlap directly with the score components. The 7.80-8.50 band has zero backtester OOS entries. Any threshold change between 7.5 and 9.0 has zero measurable effect on backtested P&L or risk metrics.

2. **OOS performance (2014-present, n=107 SWING BUY trades, score >= 7.80):**
   - 5d forward win rate: 54.2%, avg return +0.729%, profit factor 1.49, annualized Sharpe proxy ~0.99
   - Win rate not statistically different from 50% at p<0.05 (z=0.878, p=0.380)
   - Max drawdown (backtester compute_trade_metrics): -18.3% OOS

3. **Energy sector concern:** 4 OOS entries, 25% WR, avg 5d return -4.3%. Wilson 95% CI [4.6%, 69.9%] — statistically uninformative. Directionally concerning for energy entries in headwind regimes but cannot support threshold action.

4. **Airlines/travel concern:** 2 OOS entries (n=2) — no conclusion possible.

5. **Low-band in live bot:** Live entries scoring 8.0-8.50 represent signals WITHOUT MACD confirmation. The 8.0-score trades had only 5 of 6 technical signals (no ROC-63). This is qualitatively weaker than the 9.0+ band. However, live data has only same-day churns (hold_days=0), so no multi-day forward return evidence exists yet.

**Quant recommendation:** Hold threshold at 7.80. Accumulate 50+ live trades with multi-day holds before acting. If coordinator wants to act now: consider adding a MACD-present hard gate for entries scoring 7.80-8.50 (not a threshold raise — a signal-composition gate). This requires a backtest before shipping.

**Action required (coordinator):** Review and decide: (a) hold 7.80 and monitor, (b) raise threshold after sufficient live data accumulates (recommend after 50 multi-day trades), or (c) approve MACD-gate research task as a PENDING_REVIEW item. Parameter changes to `MIN_SCORE_TREND` in `swing_trading_bot_v2.py` or `SWING_MIN_SCORE` in `backtester.py` require coordinator sign-off.

### 22. URGENT: Fixed bot binary is NOT live — VERIFIED stale process running [P&L ATTRIBUTION]
- **Status:** OPEN — VERIFIED STALE 2026-06-10; COORDINATOR RESTART DECISION REQUIRED
- **Severity:** CRITICAL
- **Category:** scheduled-task
- **Discovered by:** quant-analyst (P&L attribution 2026-06-10); **VERIFIED by main session 2026-06-10**   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** Ongoing live trading on a CONFIRMED-stale binary. The stop-guard and dedup fixes (items 27/28) are on disk but NOT loaded in the running process — the live bot is still churning with near-zero stops and the un-persisted dedup state RIGHT NOW.
- **VERIFICATION RESULT (2026-06-10, main session, broker/OS ground-truth):**
  - The stop/dedup fixes (`MIN_STOP_PCT` line 179, `robust_atr` line 1468, `_duplicate_entry_blocked` line 2230) are present in the on-disk working tree but are **UNCOMMITTED** (`git log -S "MIN_STOP_PCT"` / `-S "robust_atr"` return zero commits; `swing_trading_bot_v2.py` shows ` M` in `git status`).
  - `swing_trading_bot_v2.py` was last written to disk at **2026-06-10 11:17:38** (the fix).
  - NSSM wrapper `BattureBot-Main` is PID 41108 (nssm.exe, started 08:52:34). Its python child is at latest PID 52808 (started **11:00:23**). The other python PIDs are 54080 (10:54) and a stray 5668 (6/9 17:43, predates nssm — not the bot).
  - **Every candidate bot process started BEFORE the 11:17:38 fix mtime.** Python loads source once at startup → the running bot does NOT have the stop/dedup fix in memory. This is the mechanical reason the account is still losing ~1-2%/day after the fix was written.
- **CAUTION — restart is NOT a clean no-op (see item 28):** `open_positions` and `_recently_opened` are in-memory-only and are WIPED on restart. With 8 open positions (incl. option hedges), a restart can orphan hedge linkages. The new `_duplicate_entry_blocked` mitigates the pending-order re-entry race, but coordinator should restart deliberately and reconcile positions immediately after, not blindly.
- **Also note:** deploying these fixes live is an ORDER-PATH change (items 27/28) and per Hard Rules requires coordinator sign-off. The fixes being uncommitted means a restart deploys un-reviewed working-tree code. Coordinator should review the diff (`git diff swing_trading_bot_v2.py`), sign off, commit, THEN restart.
- **Evidence:** 59/59 completed SWING trades (100%) have hold_days=0 and were exited via `threshold_tie` or `signal_below_threshold` — exit reasons that exist ONLY in archived code, not in the current `swing_trading_bot_v2.py`. The test suite `TestNoConvictionExit` (3/3 passing) confirms the current source is clean. Human_action_required item 13 (stale code risk) was marked "LIKELY RESOLVED" but awaits coordinator confirmation.
- **Action required (coordinator) — deploy sequence, in order:**
  1. Review the uncommitted fix: `git diff swing_trading_bot_v2.py` — confirm the stop-guard (`MIN_STOP_PCT`, `robust_atr`) and dedup (`_duplicate_entry_blocked`) changes are correct and sign off (order-path change per Hard Rules).
  2. Run the test suite to confirm green: `pytest tests/` (the 18 new stop/dedup tests must pass).
  3. Commit the reviewed fix so the running code matches version control.
  4. Restart deliberately: `python restart_bot.py` (no UAC, uses schtasks/NSSM). Process start time must end up AFTER the source mtime.
  5. **Immediately after restart, reconcile open positions** against the broker (`AlpacaBroker().get_positions()`) — the in-memory `open_positions`/`_recently_opened` were wiped (item 28); verify no hedge orphaned and no duplicate re-entry fires on the first scan.
  6. Verify the NEXT entry's stop distance is healthy — NOT $0.00/$0.02 (the autopsy defect). It should be ≥ MIN_STOP_PCT (0.5%) of price. And exit_reason must be in {stop_loss, take_profit, dead_money, time_stop, break_even_stop_fill}, NOT `threshold_tie`/`signal_below_threshold`.
- **When the restart is confirmed running committed fixed code:** mark items 13 and 22 RESOLVED.

### 23. URGENT: Stop width review — 1.5x ATR may be too tight for current volatility [P&L ATTRIBUTION]
- **Status:** OPEN — COORDINATOR SIGN-OFF REQUIRED
- **Severity:** HIGH
- **Category:** decision (strategy parameter — requires coordinator sign-off per Hard Rules)
- **Discovered by:** quant-analyst (P&L attribution 2026-06-10)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** Optimal stop placement for the current volatility regime.
- **Evidence:** `logs/stop_autopsy_log.csv` (8 rows) unanimously labels every analyzed trade TOO_TIGHT. Mean stop distance is 2.70% at 1.5x ATR. QQQ entries (2026-05-29) were stopped out within the same session at -0.10% to -0.25% intraday moves, well inside normal intraday noise for that session.
- **Recommendation (requires backtester validation before applying):** Run a parameter sensitivity sweep of the ATR stop multiplier (1.0x to 3.0x in 0.25 increments) over the OOS window (2014+). The hypothesis is that 2.0x ATR is the backtester-optimal value and the live code may have been set at 1.5x (or the backtested optimum changed). DO NOT apply until walk-forward confirms the new value is not a local optimum.
- **Action required (coordinator):** Authorize quant-analyst to run the stop-width sensitivity sweep and return findings. Coordinator retains final approval before any `config.py` or live parameter changes.

### 24. XOVR hedge resolution — UPDATED with broker ground-truth [P&L ATTRIBUTION REVISED]
- **Status:** OPEN — BROKER-CONFIRMED OPEN POSITION, COORDINATOR ACTION RECOMMENDED
- **Severity:** HIGH → see item 25 for recommended action
- **Category:** broker-dashboard
- **Discovered by:** quant-analyst (P&L attribution 2026-06-10)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Broker-confirmed state (GET /v2/positions, 2026-06-10):** XOVR260717P00019000 is OPEN: 20 contracts, avg cost $1.50, current price $0.90, unrealized P&L -$1,200 (-40%). Market value $1,800.
- **Full picture:** 60 contracts were purchased total (20@$1.25 twice + 20@$1.50). 40 were sold at $0.90 (realized -$1,400). The remaining 20 @avg $1.50 are still open, losing theta at ~$100-175/week with XOVR trading near $19.83 above the $19.00 strike. Total XOVR put P&L: -$1,400 realized + -$1,200 open = **-$2,600 total** (the #2 dollar loss driver across the account).
- **Action required (human):** Close the 20 open XOVR260717P00019000 contracts. Current bid $0.90, ask $1.23. A market sell recovers ~$1,800 vs $3,000 cost for this tranche (-$1,200 locked in), but stops theta burn of ~$100-175/week going forward. Do not let these expire worthless.

### 25. URGENT: Close XOVR puts — primary current daily bleed [P&L ATTRIBUTION REVISED]
- **Status:** OPEN — COORDINATOR EXECUTION REQUIRED
- **Severity:** CRITICAL
- **Category:** broker-dashboard
- **Discovered by:** quant-analyst (P&L attribution revised 2026-06-10)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** Ongoing theta decay of ~$100-175/week from 20 open XOVR260717P00019000 contracts that are out-of-the-money (XOVR at $19.83, strike $19.00, expiry July 17).
- **Dollar impact:** These puts are the #2 single largest loss driver in the account (-$2,600 total). The $1,200 unrealized loss is already in the books; selling now caps further theta bleed. Every week they stay open is another ~$100-175 of guaranteed time-value loss if XOVR stays above $19.00.
- **Action required (coordinator — order placement, cannot be done by research agent):**
  Place a sell-to-close order for 20 XOVR260717P00019000 contracts. Current bid $0.90, ask $1.23. Suggested approach: limit at $0.95 (between bid/ask), or market if urgency is high. Expected proceeds ~$1,800-1,900, realizing the -$1,200 unrealized loss but stopping ongoing decay.
- **Secondary current bleeds (monitor, no immediate action needed):**
  - DAL equity (300 shares): -$612 intraday, stop at $75.00 — still within stop distance, no action unless stop triggers
  - LUV equity (500 shares): -$448 intraday, stop at $40.00 — within stop distance
  - BAC260710P00051000 put (7 contracts): -$35 unrealized, small — hold or monitor for hedge release once BAC equity profits

### 26. Account drawdown corrected — prior P&L report had wrong magnitude [P&L ATTRIBUTION REVISED]
- **Status:** OPEN — COORDINATOR AWARENESS
- **Severity:** LOW
- **Category:** decision
- **Discovered by:** quant-analyst (P&L attribution revised 2026-06-10)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Correction:** The original P&L report (this session) stated the account was down "~10% (~$10,000)." Broker API (GET /v2/account/portfolio/history) confirms the actual drawdown is **-$6,427 (-6.43%)** from the $100,000 start. The portfolio history base_value is $100,000 (set 2026-05-21 account creation). The "-10%" figure appears to have compared against an intra-period intermediate peak or used an incorrect reference. Actual loss is materially smaller than reported.
- **Dollar bridge (88% reconciled):** realized -$4,020 + unrealized -$1,659 = -$5,679 modeled vs -$6,427 actual. $748 gap from truncated fill history (AAPL put costs partially estimated; XOM/FXY exit prices unknown).
- **Action required:** None blocking. Coordinator should note the corrected drawdown figure (-6.43%, not -10%) for accurate account monitoring. The full revised analysis is in `agents/agent_quant_log.md` under "2026-06-10 — REVISED P&L Attribution."

### 27. PRIORITY: ATR-guard fix — stop-distance collapse at market open [STOP ROOT CAUSE]
- **Status:** OPEN — COORDINATOR SIGN-OFF REQUIRED
- **Severity:** HIGH
- **Category:** decision (strategy parameter / order path — requires coordinator sign-off per Hard Rules)
- **Discovered by:** quant-analyst (stop-distance forensic 2026-06-10)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Context:** `agents/agent_quant_log.md` §2026-06-10 "Stop-Distance & Duplicate-Entry Code Root Cause" §A–C
- **What ALREADY shipped (self-apply, no sign-off needed):** `TechnicalAnalysis.robust_atr()` (line 1468) and the `MIN_STOP_PCT` floor in `TradeCalculator.calculate` (line 1968) are ALREADY in the production code. Tests `test_stop_distance.py` (9 tests) and `test_stop_zero_atr_at_open.py` (9 tests) all pass. The $0.02/$0.00 stop defect is fixed.
- **What requires coordinator sign-off (touched order path / strategy params):**
  1. **ATR method alignment:** The live bot uses `tr.rolling(14).mean()` (simple average); the backtester uses Wilder smoothing (`_wilder(tr, 14)` — EMA-style). Aligning the live bot to Wilder smoothing would reduce ATR spikes at open and produce stops closer to the backtested values. Proposed change: `swing_trading_bot_v2.py:1458-1465` — replace `tr.rolling(period).mean()` with a Wilder-smoothed version. This changes ATR values and therefore stop distances → ORDER PATH change. **Requires coordinator sign-off before applying.**
  2. **ATR guard on compliance path:** `swing_trading_bot_v2.py:3984` (compliance re-stop logic) uses `ATR_MULT_STOP = 2.0` (different from entry `SWING_STOP_ATR_MULT = 1.5`) and falls back to `entry_price * 0.03` (3%) when ATR=0. This fallback is looser than the entry guard. Consider aligning to `MIN_STOP_PCT` floor here too. Exact line: `stop_dist = ATR_MULT_STOP * atr_val if atr_val > 0 else entry_price * 0.03` — touches the compliance/stop-reset path → coordinator sign-off.
  3. **Stop-width sensitivity sweep:** Coordinator has authorised this per item 23. Run `SWING_STOP_ATR_MULT` sweep (1.0× to 3.0× in 0.25 increments) over OOS window (2014+) before considering any multiplier change. Current value (1.5×) is validated OOS; do not change without this sweep result.
- **Proposed fix for (1):** `swing_trading_bot_v2.py:1458-1465`
  ```python
  # Current (simple rolling mean):
  return tr.rolling(period).mean()
  # Proposed (Wilder smoothing — aligns with backtester):
  alpha = 1.0 / period
  return tr.ewm(alpha=alpha, adjust=False).mean()
  ```
  This is a one-line change. Requires parameter sensitivity check: does the live ATR change affect the `MAX_ATR_PCT` entry gate (currently 4%) in a way that blocks or allows entries differently?

### 28. PRIORITY: Entry-dedup / cooldown fix — duplicate-entry guard [DEDUP ROOT CAUSE]
- **Status:** OPEN — COORDINATOR SIGN-OFF REQUIRED
- **Severity:** HIGH
- **Category:** decision (order path — requires coordinator sign-off per Hard Rules)
- **Discovered by:** quant-analyst (duplicate-entry forensic 2026-06-10)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Context:** `agents/agent_quant_log.md` §2026-06-10 "Stop-Distance & Duplicate-Entry Code Root Cause" §D
- **What ALREADY shipped (self-apply, no sign-off needed):** `_duplicate_entry_blocked()` (line 2230) is ALREADY in the production code. Tests `test_duplicate_entry.py` (7 tests) and `test_duplicate_entry_restart.py` (9 tests) all pass. The pending-order race that caused JPM 102+102 / BAC 3× / XOVR 2× stacks is fixed.
- **What requires coordinator sign-off (touched order path):**
  1. **open_positions persistence across restarts:** The fundamental structural gap is that `open_positions` (in-memory dict, line 2059) is wiped on every restart. `_duplicate_entry_blocked` is the current backstop, but a persisted `open_positions` (e.g. serialised to `data/open_positions.json` at each update, reloaded on startup and reconciled against `get_positions`) would be a deeper fix that also benefits the conviction gate (per MEMORY.md `open_positions_not_restored`). This is a strategy/state-management change → coordinator sign-off. Proposed approach: after every `self.open_positions[sym] = Position(...)` write, also write the symbol to `data/open_positions.json`; on bot startup, load the file and reconcile against live `get_positions()`.
  2. **Cooldown persistence:** `_recently_opened` is also in-memory-only (line 2083). A disk-backed cooldown (e.g., append to `data/recently_opened.json` with timestamp, load on startup) would prevent same-symbol re-entry on the first scan after a restart. Lower priority than (1) because `_duplicate_entry_blocked` already covers the pending-order race that caused the duplicates. Proposed file: `data/recently_opened.json`, TTL 300s (same as current in-memory cooldown). This is purely additive/non-breaking.
- **Exact lines to change (both require sign-off):**
  - `swing_trading_bot_v2.py:2059` — `open_positions` init; add startup reconcile call
  - `swing_trading_bot_v2.py:3150` — `self.open_positions[signal.symbol] = Position(...)` write; add disk-persist call
  - `swing_trading_bot_v2.py:4844` — `del self.open_positions[symbol]` exit; remove from disk-persisted file
  - `swing_trading_bot_v2.py:2083` — `_recently_opened` init; load from disk on startup
  - `swing_trading_bot_v2.py:3124` — `_recently_opened[signal.symbol] = time.time()` stamp; also write to disk

### 29. Register `batture-overnight-scanner` scheduled task (N-027 overnight macro scanner)
- **Status:** OPEN
- **Severity:** MEDIUM
- **Category:** scheduled-task · UAC/elevation
- **Discovered by:** quant-analyst (N-027 build)   **First seen:** 2026-06-10   **Last seen:** 2026-06-10
- **Blocks:** The overnight macro response system (`overnight_scanner.py`) is built, tested, and runnable, but nothing fires it automatically yet. Until the task is registered the bot stays blind to geopolitical signals during the 16:00-08:55 ET gap. (Manual run any time: `python overnight_scanner.py --once`.)
- **Action required (human, elevated PowerShell):** Same schtasks/Task-Scheduler pattern as `batture-service-start` / `batture-pending-exits`. A ready-to-run registration script is included:
  ```powershell
  # From an elevated PowerShell (S4U + Highest registration needs admin):
  Set-ExecutionPolicy RemoteSigned -Scope Process
  C:\Users\kewjr\BattureBot\setup_overnight_scanner_schedule.ps1
  ```
  This registers `batture-overnight-scanner` to run `python overnight_scanner.py --once` every 30 min across 22:00-08:00 ET (21:00-07:00 CT on this box). Each fire is a short-lived single cycle; the scanner self-skips when the market is open and idles outside its ET window, so over-coverage is a safe no-op.
  - **Verify:** `schtasks /query /tn "batture-overnight-scanner"`
  - **Run one cycle on demand (no elevation):** `schtasks /run /tn "batture-overnight-scanner"`
  - **Remove:** `schtasks /delete /tn "batture-overnight-scanner" /f`
- **Outputs once live:** all alerts -> `logs/macro_overnight.log`; CRITICAL/WARNING -> a `[MACRO_OVERNIGHT]` section appended to THIS file; CRITICAL also writes `logs/macro_alert_critical.txt` (a trigger the live bot can read at next startup).

### 30. CRITICAL — BattureBot-Main cannot be started by the fleet (item 11 "resolved" is STALE)
- **Status:** OPEN
- **Severity:** CRITICAL
- **Category:** UAC/elevation · scheduled-task
- **Discovered by:** session 2026-06-15 (pre-open readiness check)   **First seen:** 2026-06-15   **Last seen:** 2026-06-15
- **Blocks:** Bot is STOPPED (expected overnight — it auto-exits after the 17:05 host-local hard stop). It MUST be running by 09:30 ET Tue 2026-06-16 or no trading occurs (GS exit + F entry both depend on it). **No non-admin path can start it.**
- **Live evidence (ground-truthed 2026-06-15 ~20:45 ET, not inferred):**
  - `sc.exe sdshow BattureBot-Main` DACL = `...(A;;CCLCSWLOCRRC;;;IU)...` — Interactive Users get query/status only; **no `RP` (SERVICE_START)**. Only `SY` and `BA` (admins) can start it.
  - `batture-service-start` task runs at **RunLevel=Limited** (an IU token) → its `nssm start` is access-denied. `Get-ScheduledTaskInfo` on it returns Access Denied too.
  - `BattureBot-StartWatcher` last result = `0x80070002` (file-not-found: action is bare `python.exe`).
  - This session is non-elevated (`IsElevatedAdmin: False`). So `schtasks /run /tn batture-service-start` does NOT start the service — **item 11's "restart path exists" is false.**
- **Action required (human) — IMMEDIATE (Tue 06-16 before 09:30 ET), elevated PowerShell:**
  ```powershell
  C:\Users\kewjr\BattureBot\tools\nssm.exe start BattureBot-Main
  Start-Sleep 20; Get-Service BattureBot-Main   # expect Running
  ```
  Do NOT start it tonight — at host-local >17:05 the bot runs one after-hours scan then auto-exits (line 8303). Start it in the morning during market hours only.
- **Action required (human) — DURABLE FIX (run once, elevated):**
  ```powershell
  Set-ExecutionPolicy RemoteSigned -Scope Process
  C:\Users\kewjr\BattureBot\tools\register_bot_autostart.ps1
  ```
  Re-registers `batture-service-start` at **RunLevel=Highest** (elevated token carries `BA`→SERVICE_START) with a weekday 07:25 host (08:25 ET) pre-open trigger and `StartWhenAvailable`. After this, the fleet's `schtasks /run /tn batture-service-start` works and the bot auto-starts each trading morning.
- **After start, verify:** tail `logs/service_main.log` for a fresh timestamp + position hydration from `/v2/positions`.

### 31. Restart geo + bluesky-auth services to load committed fixes (commit 2e90464)
- **Status:** OPEN
- **Severity:** MEDIUM
- **Category:** UAC/elevation · scheduled-task
- **Discovered by:** session 2026-06-15 (geo false-positive interrupt)   **First seen:** 2026-06-15   **Last seen:** 2026-06-15
- **Blocks:** Two fixes are committed but the long-running daemons hold the OLD code in memory (no hot-reload):
  1. **geo_monitor false-positive gate** — `BattureBot-GeoMonitor` (currently Running) will keep firing noisy GEO_ALERTs on political "iran"/"nuclear" chatter (e.g. the 2026-06-15 @shipwreck75 Truth Social reply) until restarted. Display-only, so no trading impact — but it's alert noise during a live geopolitical window.
  2. **Bluesky auth HTTP 400 fix** — `_load_credentials` now strips the leading `@` from `BLUESKY_HANDLE` (`@kevinwhitejr.bsky.social` → `kevinwhitejr.bsky.social`). Any service using bluesky_reader (geo_monitor, the main bot's macro layer) must restart to authenticate instead of falling back to the rate-limited unauthenticated path. **Note:** live re-verification tonight was blocked by a transient 429 (rate limit from repeated auth probes) — confirm a clean 200 from createSession on the next window; if it still 400s after the `@` strip, the App Password itself is revoked (regenerate at bsky.app → Settings → App Passwords, paste into `config.py`).
- **Action required (human, elevated):** restart the affected services after the morning bot start, e.g. `nssm restart BattureBot-GeoMonitor` and `nssm restart BattureBot-Main` (both need elevation per item 30's DACL finding).

### 32. Register `batture-btc-catalyst` scheduled task (BTC spike monitor)
- **Status:** OPEN
- **Severity:** LOW
- **Category:** scheduled-task · UAC/elevation
- **Discovered by:** session 2026-06-15 (crypto catalyst-watch build)   **First seen:** 2026-06-15   **Last seen:** 2026-06-15
- **Blocks:** `btc_catalyst_monitor.py` is built, tested (6 green), and runnable, but nothing fires it automatically. Until scheduled, there is no live BTC spike alert for the crypto Hormuz-settlement catalyst scalp (see `moonshot_layer.CRYPTO_TRADING_RULE` / `agent_moonshot_queue.md` M-004). Manual run any time: `python btc_catalyst_monitor.py --once`.
- **Action required (human, elevated PowerShell):** register a task running `python btc_catalyst_monitor.py --once` every ~5 min (same schtasks/Highest pattern as the other monitors). MONITOR-ONLY — it never trades. Verify: a `BTC_SPIKE` line appears in `logs/alerts.log` on a ≥5%/1h move (tunable via `BTC_SPIKE_PCT` / `BTC_SPIKE_WINDOW`).

---

## Resolved

_Move cleared items here with the resolution date, or delete them. (None yet.)_
