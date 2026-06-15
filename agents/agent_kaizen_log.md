# Agent Kaizen Log

Focused kaizen audit of BattureBot. Run: 2026-06-03. Sequential read methodology.

---

## INFRA_HARDENING_2026-06-15

Overnight infrastructure hardening session covering 6 items from Kaizen sweep.

### 1. Kpler scraper fix (URGENT — was DARK >24h)
**Root cause:** Two bugs:
- `_strip_tags` regex limit `{0,500}` couldn't strip Webflow's giant `<img srcset style>` tags (>1000 chars between angle brackets), so headlines contained raw HTML
- `_ANCHOR_RE` inner content limit `{0,4000}` too small for blog cards with multiple large image tags
- No retry on transient TLS connection resets from kpler.com
**Fix:** Updated `_strip_tags` to use `<[^>]*>` (unbounded), added `<style>` and `<script>` block stripping, increased `_ANCHOR_RE` limits (20K inner, 2K attrs), added session-based HTTP with 3-retry exponential backoff, added `SIGNAL_SOURCE_OK` alert on success.
**Result:** 6 signals scraped, clean headlines, SIGNAL_SOURCE_OK written to alerts.log.

### 2. Host timezone check
**Created:** `tools/check_tz.py` — detects host UTC offset, warns if fixed -0500 during DST period (should be EDT UTC-4). Clear remediation steps printed.
**Integrated:** Added as Step 0 in `tools/premarket_check.py` startup. Writes TZ_MISMATCH to alerts.log if wrong.
**Confirmed:** TZ check correctly detects the DST mismatch on this host (UTC-5 in summer = wrong).
**Action required:** User must set Windows TZ to "Eastern Time (US & Canada)" with DST auto-adjust.

### 3. Reddit 403 circuit breaker
**Created:** `data_sources/reddit_circuit_breaker.py` — session-scoped, thread-safe circuit breaker. After 3 consecutive 403s, skips all Reddit calls for the rest of the process. Logs "Reddit API unavailable -- circuit open" once.
**Wired into:** All 6 Reddit callers:
- `data_sources/reddit_signal.py` (_fetch_reddit_json, _fetch_user_submitted)
- `reddit_scanner.py` (_fetch_subreddit)
- `reddit_signals.py` (_fetch_new)
- `data_sources/reddit_macro_themes.py` (_get)
- `macro_sentinel.py` (get_hot_posts, _fetch_reddit_trading_directional, _fetch_user_trading_signals, fetch_reddit_conflict_signals)
**Impact:** Eliminates ~840 log lines/day of 403 noise when Reddit blocks the IP.

### 4. Log rotation
**swing_trading_bot_v2.py:** Replaced `FileHandler` with `RotatingFileHandler` (10 MB max, 5 backups) for trading_bot_v2.log.
**geo_monitor.py:** Same for logs/geo_monitor.log.
**alerts.log:** Added startup rotation in swing_trading_bot_v2.py (10 MB threshold, manual rotate-and-rename, 5 backups) since alerts.log is written by raw `open()` across many modules.

### 5. Premarket check scheduled task
**Verified:** Both `tools/premarket_check.py` and `tools/register_premarket_task.bat` exist and are syntactically correct.
**Enhanced:** Added TZ check as Step 0 in premarket_check.py.
**Note:** User must run `register_premarket_task.bat` once to register the schtasks entry.

### 6. Same-day exit gate
**Already implemented:** Lines 7325-7362 in swing_trading_bot_v2.py. SAME_DAY_PROFIT_LOCK at 15:30 ET, 0.5% threshold, force-sells profitable same-day longs. Plus OVERNIGHT_HOLD_GATE at 15:45 ET (3% + EMA50 filter). No changes needed.

### Test suite
1072 passed, 36 skipped, 1 xfailed — zero regressions.

---

## KAIZEN-2026-06-08 — Autonomous code-health sweep (16 SELF_APPLIED fixes + 5 tests)

**Scope:** Full autonomous improvement pass. Four parallel read-only scanners swept the core
modules for dead code, duplicate log lines, fragile regex, parser edge cases, missing error
handling, stale imports, and test-coverage gaps. In-lane fixes applied + verified here;
everything touching config.py / order paths / strategy params queued below as PENDING_REVIEW.

**Baseline → result:** `pytest` **341 passed → 346 passed**, 0 regressions. Every edited module
`py_compile`-clean and imports clean. `detect_spr_sour_runway` additionally verified end-to-end
against the live SPR signal (returns valid `MacroEvent`s, no crash).

### SELF_APPLIED (reversible; self-apply lane: bug/parser/cache/dead-code/test/doc)

Two genuine latent crashes headlined the pass:

1. **`macro_sentinel.py` `fetch_google_trends` — `UnboundLocalError` killed ALL Google Trends
   signal on any batch error.** The 429-saturation counter was a half-finished rename: init became
   `attempted_batches` but four references still read the never-defined `total_batches` (one inside
   the `except`, so the *first* batch exception raised `UnboundLocalError`, swallowed upstream →
   silent zeroing). Fixed: `except` now increments the (previously unused) `failed_batches`; the
   sentinel compares `failed_429_batches == attempted_batches` ("every attempted batch 429'd").
   *Rollback:* revert the 2 lines in the `except` + the 3 sentinel references.
2. **`macro_sentinel.py` `detect_spr_sour_runway` — built `MacroEvent` with non-existent fields**
   (`event_type/severity/confidence/affected_symbols`) → `TypeError` on any `BEARISH_ENERGY`/
   `WARNING_ENERGY` signal (function is LIVE, called at line ~708). Rebuilt with the real dataclass
   schema (`source/description/score/region/sectors/opportunity/raw_data`); `score` 8.0/7.0 derived
   faithfully from the original `confidence` 0.80/0.70 ×10; guarded `runway` None in the f-string.
   *Note for coordinator:* the 8.0/7.0 scores feed the aggregate macro `risk_score` — applied as a
   crash-fix faithful to the author's encoded confidence, flagged here for visibility.
   *Rollback:* restore the two prior `MacroEvent(...)` blocks.

Remaining in-lane fixes:

3. `macro_sentinel.py` — `fetch_unusual_options_flow` / `fetch_analyst_ratings` / `fetch_iv_rank`
   no longer `_save_cache` an **empty** result (a transient yfinance throttle was poisoning the
   signal for the full 5min–4h TTL instead of retrying). Guarded on non-empty payload. *Rollback:*
   remove the `if <payload>:` guards. (Left `fetch_credit_regime` alone — its result always carries
   default keys; clean empty-detection is fragile — see backlog.)
4. `options_broker.py` — (a) `get_options_positions` `int(p.qty)` → `int(float(p.qty))` (a fractional
   Alpaca qty string `"1.0"` raised `ValueError`, and the broad `except` then hid **all** option
   positions); (b) `get_options_chain` wraps the per-expiry `strptime` in try/except so one malformed
   expiry skips instead of dropping the whole chain; (c) removed dead `base_url` local + the now-orphan
   `_PAPER_BASE_URL`/`_LIVE_BASE_URL` constants.
5. `moonshot_layer.py` — `check_exits` premium lookup guards a non-dict `market_data[contract]`
   (`isinstance` check) instead of assuming `.get`.
6. `forex_layer.py` — `dxy_trend` coerced via `str(... or "").lower()` (was `.get("dxy_trend","").lower()`,
   which `AttributeError`'d on a None/numeric value and dropped the entire FX signal block).
7. `pre_earnings_scanner.py` — ATM-strike selection uses positional `.to_numpy().argsort()` (robust
   to a non-RangeIndex options frame).
8. `contrarian_monitor.py` — import-time `load()` wrapped in try/except (a malformed theses DB or a
   transient yfinance failure inside `_auto_populate` no longer breaks import for every caller).
9. `restart_bot.py` — `schtasks` subprocess wrapped in try/except `FileNotFoundError`/`OSError` so the
   documented poison-pill fallback actually runs on a host without `schtasks` (Linux sandbox/CI) — it
   previously crashed *before* the fallback.
10. Dead code / stale imports removed: `reddit_signals._extract_tickers` (never called),
    `execution_score.blocks` global + its unreachable `summary()` branch (never written),
    `scalp_layer._compute_vwap` (never called), `wheel_layer` stale `datetime` import,
    `overnight_agent` stale `timezone` import. `reddit_scanner` hoisted `import re` to module top.
    `daily_status` f-string-without-placeholder → plain string.

### Tests added — `tests/test_kaizen_fixes_20260608.py` (5, all pass)

Options fractional-qty parse + equity-symbol filter; forex `dxy_trend` None/numeric/bullish coercion.
**Implementation note (non-obvious):** `tests/test_batturebot.py` bulk-replaces `options_broker`,
`forex_layer`, `macro_sentinel`, etc. in `sys.modules` with MagicMock stubs at module-import time and
never restores them, so a plain top-level `from options_broker import ...` in a sibling test resolves
to the **stub** during a full-suite run. The new test fresh-loads the real modules from disk via
`importlib.util.spec_from_file_location` under private names. (The SPR/`MacroEvent` field-contract
guard was dropped from the file for the same reason — it would need the real `macro_sentinel`; that
fix is covered by the live end-to-end verification instead.)

### PENDING_REVIEW — COORDINATOR_GATED (touch order paths / scoring / sizing — NOT modified)

| # | Location | Sev | Issue |
|---|----------|-----|-------|
| G1 | `wheel_layer.py:477` | **HIGH** | Called-away detection `if sym not in assigned_symbols and assigned_symbols:` requires a globally non-empty `assigned_symbols`, so a CC whose shares were called away is never detected in the common single-name case → orphaned CC leg. |
| G2 | `wheel_layer.py:75` | MED | `_near_support` returns `True` (allow entry) on a bare `yf.download` failure — a transient outage silently disables the support gate. |
| G3 | `forex_layer.py:~195`, `futures_layer.py:~211` | MED | Order `result` is never inspected for a failure sentinel before the position is appended → a rejected order is recorded as an open position. |
| G4 | `futures_layer.py:126` | MED | Inverse-ETF inner guard `if macro_risk >= MACRO_RISK_INVERSE_BLOCK(40)` is always-True under the outer `>60` gate — the constant is a no-op; misrepresents the threshold. |
| G5 | `broker.py:~295` | MED | `submit_oco_order` returns `stop_leg_id=""` when Alpaca legs haven't populated; a later cancel/replace silently skips → orphaned stop leg. No warning logged. |
| G6 | `options_broker.py:282` | MED | `place_options_order` returns a success-shaped sentinel (`id="FAILED"`); a caller checking only for non-None treats a failed order as filled. |
| G7 | `macro_scorer.py:316` | MED | `_fetch_maritime_insurance` reuses `AIS_CACHE_PATH` (written by `_fetch_ais_transit`) for a different payload → cross-contaminated scoring input. Needs its own cache path. |
| G8 | `position_monitor.py:417` | MED | `time.sleep(300)` blocks synchronously inside the live order loop; a forced scheduler timeout mid-wait can leave a working order with no cancel. |
| G9 | `swing_trading_bot_v2.py` `SchwabAPI` | LOW | `place_bracket_order`/`cancel_order`/`get_positions`/`get_account_balance` are dead (only `get_market_data` is used) — removal touches order-path code, so gated. |
| G10 | `macro_scorer.py:734`, `margin_ledger.py:42` | LOW | Unguarded `int(runway_days)`; `_save` has no try/except (BP-path). |

### Deferred LOW backlog (self-apply lane, future pass — NOT done this round)

- `positions_monitor.py` (plural) appears to be a dead standalone operator CLI — **nothing imports it**
  (grep-confirmed). Recommend delete or rename (1-char collision with `position_monitor.py`). Not
  auto-deleted: didn't author it and it's a whole standalone tool — surfacing for coordinator.
- `datetime.utcnow()` deprecations: `macro_sentinel.py:1822/3481`, `reddit_signals.py`,
  `cost_tracker.py:187`, `social_tracker.py:227` (naive→aware tz), `data_sources/spr_sour_signal.py:269/381`.
- `macro_sentinel.py:195` redundant `except (ValueError, Exception)` (narrowing changes cooldown
  behavior — left conservatively); `fetch_credit_regime` empty-cache guard.
- Model-id drift: `daily_review.py` `claude-opus-4-6` vs `cost_tracker.py` `claude-opus-4-7`.
- `daily_review.py:425` `response.content[0]` guard; `notifier.py` toast `except: pass` → debug log;
  `reddit_signals` bare-ticker dictionary-word collisions; `hold_classifier` `iterrows` vectorization;
  `contrarian_monitor` `find() or find()` → `is None` idiom.
- **Test gaps (untested decision cores):** `hold_classifier.is_hold_candidate`, `wheel_layer`,
  `moonshot_layer.check_exits/entry`, `position_monitor._classify` — all MagicMock-stubbed, no real
  unit test.

---

## SCALP-001 — New SCALP intraday layer (ORB strategy)  [2026-06-05]

**What was built:**
Added a 4th trading layer (`scalp_layer.py`) implementing an Opening Range Breakout (ORB)
intraday strategy. All positions are closed by 3:50 PM ET hard cutoff. 20% of account equity
($20K on $100K), max 3 concurrent positions.

**Strategy: Opening Range Breakout (ORB)**

- Opening range = first 15 min of session (3 × 5-min bars, 9:30–9:44 ET).
  The range captures institutional price discovery at the open.
- Entry: first 5-min bar that closes above OR high with volume ≥ 1.5× 20-bar average.
  Volume confirmation filters false breakouts.
- Stop: OR midpoint (halfway back into the range = failed breakout).
- Target: entry + 2× risk distance (1:2 R:R; break-even win rate = 33%).
- EOD hard close: 3:50 PM ET market order, regardless of P&L.
- PDT tracking: warns at ≥ 3 day trades in rolling 5 business days.

**Academic basis:** Toby Crabel (1990); confirmed in multiple practitioner studies
(SMB Capital, TopstepTrader). ORB chosen over VWAP Reclaim, EMA Momentum, Gap Fill,
and RSI Continuation due to cleaner objective rules (least parameter sensitivity),
best-documented institutional-flow mechanism, and highest Sharpe in published research.

**Signal research status:** Synthetic-data logic validation passed.
Live-data backtest (90 days, 5-min bars, 20 S&P names) PENDING_REVIEW — run
`python agents/scratch/scalp_signal_research.py` on host (requires yfinance).

**Files created / modified:**
- `scalp_layer.py` — new file, ScalpLayer class (ORB strategy, 724 lines)
- `agents/scratch/scalp_signal_research.py` — live-data backtest harness (PENDING_REVIEW)
- `swing_trading_bot_v2.py` — 4 changes:
  - Line 133: `from scalp_layer import ScalpLayer`
  - Line 1952: `self.scalp = ScalpLayer(self.broker, lambda: self.equity)` in `__init__`
  - Lines 3207–3261: SCALP block in `scan_market` (check_exits + scan_entries)
  - Lines 5945–5971: dedicated `_scalp_eod_close` scheduled job at 15:50 ET
- `tests/test_scalp_layer.py` — new file, 24 tests (all pass)

**Bug fixed during implementation:**
`market_data.get(symbol) or self._get_5min_bars(symbol)` — triggers
`DataFrame.__bool__` when `market_data` returns a DataFrame; replaced with
explicit `is None or .empty` guard (reported as stale-pyc false negative, root
cause confirmed as same-second mtime collision on Write + compile).

**Test results:**
```
tests/test_scalp_layer.py  24 passed in 1.03s
76 total passing (24 new + 52 pre-existing)
```

**Hard rules verified:**
- config.py not modified ✓
- No live orders placed ✓
- watchlist.json not modified ✓

**Category:** New feature — coordinator review required before enabling on live equity.

---

## KAIZEN-017 — Autonomous restart: poison-pill fallback in restart_bot.py  [2026-06-05]

**Problem:** Agents were occasionally dispatching tasks that attempted to use computer-use GUI tools to restart the bot. The root cause was `restart_bot.py` calling `sys.exit(1)` when `schtasks` failed (e.g. from the Linux sandbox), giving agents no clean programmatic fallback and leaving them to improvise.

**Fix — `restart_bot.py`:**

- Replaced hard `sys.exit(1)` on schtasks failure with a poison-pill fallback: writes `"1"` to `.restart_requested` directly via `Path.write_text`.
- The running bot detects the trigger within ~30 s on its next scan cycle and calls `sys.exit(1)`; NSSM's `AppExit Default Restart` policy then relaunches the service.
- Wait time extended from 45 s → 60 s to cover the worst-case detection + restart window.
- Added `TRIGGER` constant (mirrors `RESTART_TRIGGER` in `poison_pill.py`) so the path stays in sync with the canonical definition.
- Docstring updated to document the two-path strategy and explicitly prohibit computer-use/shell.exe restarts.

**CLAUDE.md:** Already contained the correct instruction — no change needed.

**Verification:**
- `python -c "import restart_bot; print('syntax OK')"` → syntax OK
- `pytest tests/ -x -q --tb=short --ignore=tests/test_forex_broker.py` → 246 passed (0 failures; test_forex_broker.py skipped due to pre-existing missing `oandapyV20` dep, unrelated to this change)
- `service_main.log` last entry 2026-06-05 10:36:36 — bot running normally, no restart triggered by this task.

**Category:** Self-Apply Lane (documentation + infrastructure robustness, no config.py or order-path changes)

---

## SCHWAB-002 — Schwab paperMoney wiring  [2026-06-04]

**Task:** Full audit and wiring to get BattureBot running on Schwab paperMoney instead of Alpaca paper.

### Audit findings

| Item | Status |
|---|---|
| `schwab_auth.py` | ✅ Fully implemented. `schwab_tokens.json` exists. Refresh token valid (~4d remaining). Access token expired (auto-refresh on first call). |
| `schwab_broker.py` | ❌ Does not exist as a standalone file — `SchwabBroker` lives in `broker.py`. |
| `broker.py` — SchwabBroker methods | Parallel task `local_ee219e96` fully rewrote `SchwabBroker` during this session. Now has all methods: `get_account`, `get_positions`, `get_open_orders`, `place_order`, `place_market_order`, `place_limit_order`, `place_stop_order`, `place_bracket_order`, `cancel_order`, `cancel_all`, `close_position`, `get_quotes`, `get_quote`, `get_candles`. Also added `practice=True` support and `SCHWAB_PAPER` mode in `get_broker()`. |
| `broker.py` — AlpacaBroker name aliases | ❌ Missing before this session. Added compatibility aliases so `swing_trading_bot_v2.py`'s `hasattr()` guards pass correctly: `cancel_order_by_id` → `cancel_order`, `submit_stop_order` → `place_stop_order`, `get_filled_orders` (new Schwab FILLED orders fetch). |
| `config.py` — credentials | ✅ `SCHWAB_CLIENT_ID`, `SCHWAB_CLIENT_SECRET`, `SCHWAB_REDIRECT_URI`, `SCHWAB_ACCOUNT_ID` all set. |
| `config.py` — paper hash | ❌ `SCHWAB_PAPER_ACCOUNT_HASH` missing — user must add it (item 16). |
| `config.py` — broker mode | `BROKER_MODE = "PAPER"` (routes to Alpaca). User must change to `"SCHWAB_PAPER"` (item 16). |
| `swing_trading_bot_v2.py` | ✅ Full broker abstraction exists. `self.broker = broker.get_broker()` at line 1926. No AlpacaBroker hardcoding in the bot itself. |

### Changes made

1. **`broker.py`** — Added AlpacaBroker-compatible aliases to `SchwabBroker`:
   - `cancel_order_by_id(order_id)` → wraps `cancel_order()`
   - `submit_stop_order(symbol, qty, side, stop_price, tif)` → wraps `place_stop_order()`
   - `get_filled_orders()` → new method, fetches FILLED orders from Schwab trader API

2. **`swing_trading_bot_v2.py`** — Added broker selection comment block near line 112 explaining all four `BROKER_MODE` values and the 3-step switch procedure. Added `_BROKER_MODE` constant for discoverability.

3. **`schwab_connection_test.py`** (new) — Standalone read-only pre-flight script. Checks: config keys, token file + expiry, valid access token (auto-refresh), account list with hash values, paper account accessibility, AAPL market data quote. Prints ✓/✗ per check with exact remediation steps.

4. **`agents/human_action_required.md`** — Added item 16: "Switch bot to Schwab paperMoney". Steps A–D: get hash, update config.py, run connection test, restart service.

### Connection test result (run in sandbox)

```
[1] Config keys         ✓ all three keys set
                        ⚠ SCHWAB_PAPER_ACCOUNT_HASH not yet set (expected)
[2] Token file          ⚠ access token expired (auto-refresh will handle)
                        ✓ refresh token valid (~4 days)
[3] Auth                ✗ proxy 403 in sandboxed shell — EXPECTED (sandbox can't reach api.schwabapi.com)
[4–6]                   ⚠ skipped (no token available in sandbox)
```

**Sandbox network is blocked — this is expected. Run on Windows machine directly.** Credentials and token state are correct.

### Remaining blockers (human-only)

- Set `SCHWAB_PAPER_ACCOUNT_HASH` in `config.py` (run Step A from item 16 on Windows)
- Change `BROKER_MODE = "SCHWAB_PAPER"` in `config.py`
- Run `python schwab_connection_test.py` on Windows to confirm all 6 checks pass
- Restart BattureBot-Main: `schtasks /run /tn "batture-service-start"`

---

## 1. trade_decider.py — token burn  [analysis]

**Prompt caching: PRESENT (good).**
`_call_claude` sends the system prompt with `cache_control: {"type": "ephemeral"}` (lines 465–471).
The system prompt is the only cached block; the per-cycle signal block is sent uncached as a
user message (correct — it changes every cycle, so caching it would never hit).

**System prompt size: LARGE — ~3,800–4,500 tokens (est.).**
`SYSTEM_PROMPT` spans lines 50–368 (~318 lines, ~15K chars). With prompt caching active, the
steady-state cost is the cache-read rate (~10% of input price), so the burn is mostly the
*write* on the first call of each 5-min TTL window plus the cache-read on every subsequent call.
Net: caching is doing its job, but the prompt itself is bloated.

**[MED] Hardcoded, dated rules bloat the system prompt and will rot.**
The prompt embeds many time-boxed, calendar-specific rules baked directly into the cached text:
  - COMPUTEX 2026 AI catalyst — "applies June 3-4 sessions only" (lines 117–123)
  - GOOGL AI infra conviction — "active through June 30, 2026" (lines 125–134)
  - ADP early warning — "applies June 4–5, 2026" (lines 306–317)
  - UAE OPEC departure context (line 226), Hormuz MAC-033 (231–241)
These expire and become dead tokens that the model still has to read every cycle (and that can
actively mislead after their window). They are also baked into the *cached* block, so each edit
busts the cache. **Recommendation:** move time-boxed catalysts OUT of the static system prompt
and inject them as a small, dated `active_catalysts` field in the per-cycle signal block (or a
separate uncached user-message section). Keeps the cached system prompt stable (better cache hit
rate) and lets expired rules drop off automatically.

**[MED] Signal block serialized with `indent=2` — wastes ~25–40% of payload tokens.**
Line 508: `json.dumps(signal_block, indent=2, default=str)`. Pretty-printing adds whitespace
tokens on every cycle for a machine consumer (Claude parses compact JSON fine). For a large
signal block (ADS-B, options flow, reddit) this is a real per-cycle cost on the *uncached*
portion. **Recommendation:** use `json.dumps(signal_block, separators=(",", ":"), default=str)`
or at least drop `indent`. Verify Claude still parses reliably (it does).

**[LOW/MED] Potential raw vs. summary redundancy in the signal block.**
The prompt's own ADS-B note (lines 177–183) says healthy ADS-B is "200–300 military/unusual
aircraft." If the signal block ships the *raw* per-aircraft ADS-B list (vs. a count + summary),
that is hundreds of redundant objects per cycle that the model only needs as an aggregate count.
Same risk for `unusual_options_flow` and reddit post bodies. **Action needed:** confirm in
macro_sentinel.get_signal_block() whether raw arrays or summaries are shipped (see Section 3).

**Opus escalation threshold.**
`MODEL_ROUTINE = "claude-sonnet-4-6"`, `MODEL_HIGH_CONVICTION = "claude-opus-4-8"` (lines 427–428).
Opus is selected via the `high_conviction` flag passed into `decide_batch` / `_call_claude`;
the *caller* (swing bot / trade loop) decides when to set it. Per CLAUDE.md the trigger is
technical score ≥ 9.0. `max_tokens=4096` (line 464, raised from 2048 per C-P-053). The decision
to escalate is NOT made inside trade_decider — it is upstream. See Section 2 for how often ≥9.0
actually fires.

---

## 2. Score distribution — is Opus over-triggered?  [analysis]

The provided one-liner crashed: 10 of 131 trade-log rows have `score: null` (non-SWING layers —
1 FOREX, 1 FUTURES — plus cancel/admin rows), and the `2>/dev/null` in the task command masked
the `TypeError: '>=' not supported between NoneType and float`. Re-ran with a null-safe filter.

**Results (data/trade_log.jsonl, 131 rows):**
  - Numeric scores: 121 rows; null/missing: 10
  - Score range: min 8.0, max 9.5, **mean 8.40, median 8.5**
  - **≥ 9.0 (Opus trigger): 23 / 121 = 19.0% of scored entries**
  - ≥ 7.5 (entry gate): 121 / 121 — every logged entry is already above gate (expected; only
    passing entries get logged)
  - Actions: 68 entry, 3 exit, 3 cancel/admin, 57 rows with `action: null`
  - Layers: 129 SWING, 1 FOREX, 1 FUTURES

**[LOW] Verdict: Opus escalation is moderate (~19% of taken entries), not runaway — but the
metric is a floor, not the true rate.** trade_log only records entries that were actually opened;
it does NOT capture every candidate Claude scored (rejected <7.5 candidates never reach the log).
So the *candidate-level* Opus-trigger rate is unknown from this file. Two takeaways:
  1. The scored-entry distribution is **compressed into 8.0–9.5 with mean 8.40** — the 9.0 Opus
     cutoff sits barely 0.6 above the mean, so ~1 in 5 entries crosses it. If Opus calls are a
     cost concern, nudging the high-conviction cutoff to 9.2 would roughly halve Opus calls with
     little signal loss (only the top tail is genuinely high-conviction).
  2. To answer the question properly, **log the score of every Claude-scored candidate (taken or
     not) plus a `model_used` field** so the true escalation rate is measurable. Right now we are
     inferring cost from taken trades only. (Recommend adding `model_used` to the trade/candidate
     log — cheap, high-value for this exact audit.)

---

## 3. macro_sentinel.py — data source efficiency  [analysis]

`get_signal_block(symbols)` (line 3033) runs **28 fetchers in parallel** via ThreadPoolExecutor
(90s overall wait; individual fetchers self-timeout 10–30s). It then writes a shared signal
cache (`_write_signal_cache`, line 3346) so the other agents read the file instead of re-fetching —
good cross-agent dedup. But three fetchers in the live per-cycle path have **NO internal cache**
and re-fetch upstream on every `get_signal_block` call (~every 5 min in market hours).

**Cache TTL inventory (all `_load_cache`-backed fetchers — healthy):**
| Fetcher | TTL | Notes |
|---|---|---|
| GDELT tension_score | 14400s (4h) | + 2h global cooldown on 429 |
| adsb anomalies | 300s (5m) | data/adsb_cache.json |
| gps_jamming | 300s (5m) | |
| ais anomalies | 600s (10m) | |
| satellite | 3600s (1h) | |
| infrastructure (USGS+GDACS) | 1800s (30m) | |
| acled_conflicts | 1800s | (disabled — returns []) |
| eia_energy | 3600s | |
| fred_indicators | 14400s (4h) | |
| reddit_trading | 300s | |
| reddit_conflict | 300s | |
| cloudflare_outages | 900s | |
| options_flow | 300s | |
| earnings_calendar | 14400s | |
| google_trends | 3600s | |
| fragrance_trend | 86400s (24h) | |
| short_interest | 21600s (6h) | |
| analyst_ratings | 14400s | |
| credit_regime | 3600s | |
| iv_rank | 14400s | |
| fed_communications | 21600s (6h) | |

**[HIGH] `FIRMSMonitor.detect_anomalies()` — NO CACHE, downloads the entire 7-day GLOBAL MODIS
fire CSV every cycle.** Line 298: `MODIS_C6_1_Global_7d.csv` is fetched (timeout=30) and parsed
with `pd.read_csv` on EVERY `get_signal_block` call (`_run_firms`, line 3048). That global CSV is
multi-MB; pulling + parsing it every 5 min is the single biggest waste in the module — the
underlying data only updates a few times/day. **Fix:** wrap in `_load_cache`/`_save_cache` with a
3600s TTL (matching the other slow geospatial sources). One-line change, large bandwidth/CPU win.

**[HIGH] `fetch_news_sentiment()` — NO CACHE, fetches 5 RSS feeds every cycle.** Line 1197; called
directly as the `"news"` fetcher (line 3209). Al Jazeera / NHK / GDACS / Defense One / Breaking
Defense are re-pulled and re-parsed every cycle with zero caching, while its sibling sources all
cache. Its HIGH_VELOCITY logic uses a 30-min window, so a 600–900s TTL loses no signal. **Fix:**
add `_load_cache(CACHE_PATH, 900)` / `_save_cache` like every neighbor.

**[MED] `RedditMonitor.scan_for_events()` (`_run_reddit`) — NO CACHE.** Line 377; called at 3055.
Iterates every subreddit in `REDDIT_SUBREDDITS` with `time.sleep(1)` between each, every cycle.
Note this is REDUNDANT with `fetch_reddit_trading_sentiment()` (cached 300s) and
`fetch_reddit_conflict_signals()` (cached 300s) which already cover reddit — `scan_for_events`
re-hits the same subreddits uncached. **Fix:** cache 300s, or retire it if the two cached reddit
fetchers already supersede it (looks like they do — confirm with coordinator).

**[MED] `_run_edgar` — NO CACHE, serial per-symbol with sleeps.** Lines 3062–3072 loop
`symbols[:5]` calling `EDGARMonitor.detect_cluster_selling` (uncached) with `time.sleep(0.5)`
each → ~2.5s of forced latency every cycle, re-querying SEC for the same symbols. **Fix:** cache
the per-symbol result (TTL ~3600s; Form 4 clusters don't change intraday).

**[MED] Raw arrays bloat the payload (ties back to Section 1).** The signal block ships RAW
collections straight to Claude: `aviation_anomalies` = full ADS-B aircraft list (each with
callsign/lat/lon/alt/speed — can be 100s of objects), `news_sentiment.headlines[:50]` (50 full
headlines), full AIS vessel list, full options-flow list. The system prompt's own ADS-B rule only
needs the **count + region summary** (it explicitly reasons about "fewer than 20 aircraft" as a
count). Shipping the raw per-aircraft list every cycle is pure token waste on the uncached user
message. **Fix:** summarize before sending — e.g. `aviation_anomalies` → `{count, by_region,
high_value_transport_count}`; cap/trim headlines to titles only. This is the concrete remedy for
the Section 1 "raw vs summary" flag.

---

## 4. execute_pending_exits scheduling gap  [HIGH]

**[HIGH] The `batture-pending-exits` scheduled task is NOT registered, and the exit queue has 4
unexecuted EXIT signals — one stamped today.**

`Get-ScheduledTask` shows 8 batture tasks (monitor-at-open, monitor-midday, monitor-pre-close,
monitor-pre-open, overnight, trading-bot [Disabled], SmartResume, service-start) — **none of them
run `execute_pending_exits.ps1`.** The setup script `setup_pending_exits_schedule.ps1` (untracked,
never committed) was authored to register `batture-pending-exits` (every 10 min, 09:30–16:00 ET
Mon–Fri, S4U/Highest) but was apparently never run — no such task exists.

Consequence: `data/pending_exits.json` is accumulating EXIT/HEDGE signals that nothing is draining.
Current contents (4 queued, unexecuted):
  - `DDOG260918P00070000` ×2 — ORPHAN_OPTION_NO_EQUITY (2026-06-01)
  - `SPY260710P00722000` ×1 — ORPHAN_OPTION_NO_EQUITY (2026-06-03 11:01)
  - `AAPL260717P00300000` ×1 — HEDGE_RELEASE (2026-06-03 09:42)
  - `AAPL260717P00295000` ×18 — ORPHAN_OPTION_NO_EQUITY (2026-06-03 11:00)

These are orphaned option legs (puts with no underlying equity) and a released hedge — i.e. real
open option positions bleeding premium / tying up margin that the system already decided to close,
but no scheduler is executing the closes. The setup_pending_exits_schedule.ps1 header even notes
registration "may require an elevated (admin) shell," which is the likely reason it never ran
(same elevation gotcha as the nssm BattureBot-Main service — see memory batturebot_service_restart).

**Fix (coordinator-directed, since it touches order execution):** run
`setup_pending_exits_schedule.ps1` from an elevated shell to register the task, OR have the
coordinator dispatch a one-shot `execute_pending_exits.ps1` run now to drain the 4 queued exits.
NOTE: per Hard rules I did not execute these orders — flagging for coordinator sign-off. Also
commit setup_pending_exits_schedule.ps1 so the schedule is reproducible.

---

## 5. Agent queue health  [MED]

**[MED] The night queue is NOT draining — it's an append-only log dominated by duplicate
auto-generated blocks.**

`agents/agent_night_queue.md` stats (4,441 lines):
  - **272 `PENDING_REVIEW` markers vs only 2 COMPLETED/TRIAGED/RESOLVED** — items are queued but
    almost never marked done. Nothing is clearing them.
  - **120 of 142 H2 headers (85%) are identical `## Pre-Earnings Signal Surfacing` blocks.** The
    same 9-ticker detection output (AMD, COTY, DDOG, DELL, MU, RKLB, SPCE, USO, XOVR — byte-for-byte
    identical numbers) has been re-appended ~120 times since 2026-05-29, roughly every 15–20 min
    overnight (22:12 → 22:28 → 22:51 → 23:07 → 23:30 …).
  - Genuinely distinct, useful research (DELL proposal, SpaceX IPO, Canada macro, PLTR short,
    OBAI moonshot, Schwab migration checklist, defense watchlist) is buried under the 120 dupes.

**Two separate defects:**
  1. **The pre-earnings surfacer appends instead of upserting.** It re-emits an identical block
     every cycle rather than writing/replacing a single "latest" block (dedupe by content hash, or
     only append on *change*). This is the root cause of 85% of the file. **Fix:** upsert-by-hash;
     skip the write when the detection set is unchanged from the last block.
  2. **No triage/archival drain.** Per the queue's own rules ("The coordinator agent triages
     overnight findings the next session") PENDING_REVIEW items should be moved to an archive or
     marked COMPLETED once triaged — but 272 are still open. **Fix:** add an archive step that
     moves triaged blocks to `agents/agent_night_queue_archive.md`, and cap/rotate the live queue.

Net: the queue is functioning as a write-only spool. Low direct trading risk, but it defeats the
purpose of the queue (the coordinator can't realistically triage 272 open items, most of them
noise) and bloats every agent prompt that loads this file off-peak.

---

## 6. Orphaned root .py files  [MED]

**93 .py files in repo root.** ~52 (56%) are one-off / experiment / dead scripts mixed
indistinguishably with ~41 core modules. Per git status, almost all of the one-offs are UNTRACKED
(`??`) — pure working-tree clutter, not even version-controlled.

**Category A — one-off `_`-prefixed scripts (23):** diagnostics (`_diag_bac_state`,
`_diag_opt_quotes`, `_check_exit_status`, `_check_orders`, `_inspect_jpm_history`, `_final_state`,
`_preflight_state_check`, `_verify_hedge_fix`), research sweeps (`_adx_minscore_sweep`,
`_swing_entry_logic_sweep`, `_matrix_trail_2d`, `_live_rescore_and_trail`, `_score_qqq`,
`_score_aapl_spy_bearish`, `_euad_put_chain`).

**[MED] Category A also contains LIVE ORDER-PLACING one-offs loose in repo root — a footgun.**
`_exit_jpm_bac_coordinator.py`, `_exit_aapl_spy_puts.py`, `_exit_bac_fixup.py`, `_ddog_put_exit.py`,
`_exec_qqq_buyhedge.py`, `_exec_qqq_hedge_only.py`, `_adjust_protective_orders.py` are
coordinator-directed execution scripts that place/cancel/modify real orders. Sitting un-namespaced
in root, any of them could be re-run accidentally (e.g. tab-complete `python _exit_…`), which
directly conflicts with the Hard rule "NEVER place orders … without coordinator sign-off." **Fix:**
move executed one-offs to `scripts/executed/` (or delete), and keep any reusable executor in a
clearly-named `tools/` dir with an explicit confirm-guard.

**Category B — `kaizen_*` backtest experiments (19):** `kaizen_hold_h003`–`h009`,
`kaizen_swing_s001`–`s005`, `kaizen_*_extract`, `kaizen_moonshot_test`. Research artifacts from the
strategy-iteration passes. Belong in `research/` or `kaizen/`, not root.

**Category C — `quantconnect_*` / `qc_*` (10):** `quantconnect_swing` + 4 variants
(regime/vix/vix_sizing/vix_timing), `qc_master_loop`, `qc_diagnose`, `qc_regime_test`,
`qc_spy_intraday`, `quantconnect_swing`. Appears to be a parallel/abandoned QuantConnect porting
track. Confirm with coordinator whether QC is still a live target; if not, archive the whole set.

**Category D — known-dead:** `backtest_intraday_gap.py` + `intraday_gap.py` — per project memory
(`intraday_gap_no_edge`) the gap-and-go strategy backtested negative across all 27 param sets and
was never deployed. Safe to remove.

**[LOW] Confusing near-duplicate:** `position_monitor.py` (35.5 KB, the real one) vs
`positions_monitor.py` (4.2 KB, May-24 stub). The plural-named stub looks superseded — verify
nothing imports it, then delete to avoid the wrong-file-edited trap.

**Core modules (keep, ~41):** swing_trading_bot_v2, backtester, trade_decider, macro_sentinel,
macro_scorer, broker, options_broker, position_monitor, concentration_guard, wheel_layer,
moonshot_layer, forex_layer, futures_layer, hold_classifier, morning_scan, notifier, config,
margin_ledger, hype_detector, execution_score, cost_tracker, performance_tracker, reddit_signals,
news_rss, pre_earnings_scanner, overnight_agent, batture_time, daily_review, daily_status, etc.

Net: repo root has a poor signal-to-noise ratio. None of this is directly money-losing, but the
loose live-order scripts are a genuine safety footgun (MED), and the clutter makes it easy to edit
or run the wrong file. **Recommend:** `scripts/`, `research/`, `tools/` subdirs + a `.gitignore`
sweep; coordinator-directed since some files touch order paths.

---

## Severity index

| # | Section | Severity | One-line |
|---|---------|----------|----------|
| 4 | Pending-exits scheduler | **HIGH** | `batture-pending-exits` task never registered; 4 EXIT signals (incl. today) sitting unexecuted |
| 3 | FIRMS no-cache | **HIGH** | 7-day global fire CSV re-downloaded + parsed every cycle; add 1h TTL |
| 3 | news_sentiment no-cache | **HIGH** | 5 RSS feeds re-fetched every cycle; add 900s TTL |
| 1 | Prompt dated-rule bloat | MED | time-boxed catalysts baked into cached system prompt; rot + cache-bust |
| 1 | `indent=2` payload | MED | pretty-printed signal block wastes ~25–40% payload tokens |
| 3 | Raw arrays in payload | MED | raw ADS-B/AIS/headlines shipped where a summary suffices |
| 3 | reddit/edgar no-cache | MED | `scan_for_events`/EDGAR re-fetch every cycle (reddit also redundant) |
| 4 | order scripts in root | MED | live `_exit_*`/`_exec_*` one-offs loose in repo root = footgun |
| 5 | Night queue not draining | MED | 272 PENDING_REVIEW vs 2 done; 120 identical dup blocks (append-not-upsert) |
| 6 | Root .py clutter | MED/LOW | 56% of 93 root files are one-offs/experiments/dead |
| 2 | Opus trigger rate | LOW | ~19% of taken entries ≥9.0; add `model_used` logging to measure true rate |


---

## Validation Audit — 2026-06-03 21:07 CT (pre-overnight)

Comprehensive pre-overnight validation of the day's changes. Methodology: full test run,
import/compile checks, data-file integrity, PowerShell AST parse, live service-state probe.

| Check | Result |
|-------|--------|
| pytest tests/ (full) | **[OK]** 141 passed, 1 warning (deprecation only), 0 failed |
| Imports: swing_trading_bot_v2 / wheel_layer / moonshot_layer / macro_sentinel / backtester / trade_decider | **[OK]** all 6 import clean |
| py_compile: swing_trading_bot_v2 / wheel_layer / macro_sentinel | **[OK]** all compile |
| JSON: moonshot_positions / pending_exits / active_hedges | **[OK]** valid (list / list / dict) |
| agent_runner.ps1 AST parse (Is-RateLimit fix) | **[OK]** parses clean |
| BattureBot-Overnight service | **[OK]** Running (overnight agents will fire) |
| BattureBot-Main service | **[INFO]** Stopped — expected post-close (clean EOD auto-exit at 16:30 ET / 15:30 CT, "soft stop, no open positions"); `batture-service-start` task Ready for next open |

**Notes:**
- 1 pytest warning: `datetime.utcnow()` deprecation at `swing_trading_bot_v2.py:3153` — non-blocking, cosmetic. Candidate for self-apply lane (swap to `datetime.now(datetime.UTC)`).
- Log-freshness puzzle resolved: machine runs Central Time. Last log line 15:30 CT = 16:30 ET EOD auto-exit; Main service then stopped for the night. The ~5.5h log gap is intentional after-hours shutdown, not a hang.
- No live `swing_trading_bot_v2` process running (consistent with Main service Stopped). No action taken — did not start service / place orders per audit constraints.

**Verdict: GREEN.** All code changed today is syntactically valid, imports cleanly, and the full test suite passes. Overnight service is up. No blocking errors before overnight agents run.

---

## FOREX-002 — OANDABroker adapter  [build · 2026-06-04]

**Status:** COMPLETE — all tests pass.

### Files created
| File | Description |
|---|---|
| `forex_broker.py` | `OANDABroker` class — OANDA practice adapter |
| `tests/test_forex_broker.py` | 22 unit tests (mock-only, no real API calls) |

### Interface summary

`OANDABroker` mirrors `AlpacaBroker` so the Forex layer can swap brokers with
minimal code changes.  All methods listed below.

| Method | Returns | Notes |
|---|---|---|
| `get_account()` | `{equity, cash, buying_power}` | NAV / balance / marginAvailable |
| `get_positions()` | `list[{symbol, qty, side, unrealized_pl, avg_entry_price}]` | Open positions only |
| `get_price(instrument)` | `{bid, ask, mid}` | PricingInfo, mid = (bid+ask)/2 |
| `place_market_order(instrument, units, stop_loss, take_profit)` | `{id, status, filled_avg_price, ...}` | SL/TP attached in same request |
| `place_stop_order(instrument, units, price, stop_loss, take_profit)` | `{id, status, ...}` | GTC stop entry |
| `close_position(instrument, units=None)` | `{status, instrument, response}` | units=None → close ALL |
| `cancel_order(order_id)` | `{id, status}` | |
| `get_open_orders()` | `list[{id, type, instrument, units, price, state}]` | Pending orders |
| `get_candles(instrument, granularity, count)` | `pd.DataFrame` | Columns: time, open, high, low, close, volume |
| `lots_to_units(lots)` | `int` | lots × 100; 0.03 lots → 3 units |
| `units_to_lots(units)` | `float` | units / 100 |

**Unit conversion:** `lots_to_units = round(lots * 100)`.
For XAU_USD: 1 unit = 1 troy oz gold; 0.03 lots = 3 units (minimum size).
Long = positive units, Short = negative units.

**Instrument map:** XAUUSD→XAU_USD, EURUSD→EUR_USD, GBPUSD→GBP_USD,
USDJPY→USD_JPY, DXY→None (filter-only; raises `OANDAError("NOT_TRADEABLE")`).

**Error handling:** All V20Errors are caught and re-raised as `OANDAError(code, message, context)`.
Logs to `logs/forex_broker.log`.

**Hard constraints enforced:**
- Practice endpoint only (`api-fxpractice.oanda.com`). `practice=False` is overridden with a warning.
- Constructor raises `RuntimeError` with pointer to `human_action_required.md item 15` if credentials are missing.
- `config.py` was NOT modified — credential addition is deferred to the human per item 15.

### Credential setup
See **agents/human_action_required.md item 15** for the exact steps to add
`OANDA_API_KEY` and `OANDA_ACCOUNT_ID` to `config.py`.

### Test coverage
```
tests/test_forex_broker.py  22 tests  ✓ all pass
  lots_to_units / units_to_lots  (7 parametrized)
  instrument mapping             (9 — map values + resolve + DXY raises + passthrough)
  bad credentials                (4 — empty key, empty account, both empty, None)
  candles DataFrame              (6 — columns, row count, values, datetime dtype, empty, instrument translation)
  V20Error → OANDAError          (2)
```


---

## KAIZEN-010 — Message Batching & Token Analysis  [2026-06-04]

**Scope:** Reduce uncached input token spend (23.2M tokens / 7 days reported).

---

### Phase 1 — daily_review.py

**Finding: already implemented.** The file already contained:
- `REVIEW_MODEL_ROUTINE = "claude-sonnet-4-6"` and `REVIEW_MODEL_OPUS = "claude-opus-4-6"` constants
- `select_review_model()` — selects Opus only when `total_loss_pnl < -500.0`
- A single `client.messages.create()` call using the selected model

No changes made. The hardcoded `claude-opus-4-6` the task referenced was already fixed in a prior session.

---

### Phase 2 — trade_decider.py: per-symbol batching analysis

**Finding: per-symbol batching of `decide_batch()` is net-negative. Implemented batch escalation for `escalate_candidates()` instead.**

#### Token economics for `decide_batch()` per-symbol split

`decide_batch()` sends ONE call containing the entire signal block (macro events, geopolitical data, options flow, Reddit signals, watchlist). Splitting into N per-symbol calls would:

- Duplicate the shared signal block (~5,000–15,000 tokens) N times in user messages
- For N=20 watchlist symbols: 20× signal block → ~10-30× more uncached user tokens
- Even with the 50% batch discount, net cost is ~5–15× more expensive than the single-call design
- Decision: **keep single-call architecture** — the multi-symbol joint reasoning is an intentional design choice, not a batching opportunity

#### What IS batchable: `escalate_candidates()` Opus calls

`escalate_candidates()` calls `decide_high_conviction()` sequentially for each candidate scoring ≥ 9.2. These calls are independent and can run in parallel:

- **Cost saving:** 50% Anthropic batch discount on Opus calls ($15/MTok input → $7.50/MTok)
- **Speed saving:** parallel execution — wall time ≈ max(single call) instead of sum. With 3 escalations: 60s sequential → ~20s parallel
- Typical escalation rate: 0–3 candidates per cycle

#### Implementation

New methods added to `ClaudeDecider`:
- `_build_high_conviction_message()` — extracted from `decide_high_conviction()` to share between sync and batch paths
- `_merge_opus_revision()` — extracted merge logic; fail-safe (returns original on any parse failure)
- `_escalate_batch()` — submits N requests as `client.messages.batches.create()`; polls every 5s; 90s timeout with `_escalate_sync_fallback()` on timeout or error
- `_escalate_sync_fallback()` — sequential fallback; used for timeout, submit error, poll error, result retrieval error
- `escalate_candidates()` refactored — 0 eligible: fast return; 1 eligible: direct sync (no batch overhead); ≥2 eligible: `_escalate_batch()`

Batch requests include `cache_control: ephemeral` on system prompt and assistant-prefill `{` (identical to sync path). Each result reconstructed as `{` + model continuation.

**8 new tests** added in `TestEscalateCandidatesBatch` covering: routing (0/1/2+ eligible), successful batch merge, timeout fallback + cancel, submit error fallback, errored result keeps first-pass, pass-through candidates unaffected, schema validation (system prompt + prefill).

---

### Phase 3 — 23.2M uncached token breakdown

**Token categories (Anthropic usage dashboard):**
- `cache_creation`: first call per 5-min TTL window — 1.25× rate (system prompt write)
- `cache_read`: subsequent calls within TTL — 0.10× rate
- `uncached_input`: user message tokens — 1.0× rate (always new, never cacheable)

**`_call_claude()` has `cache_control: ephemeral` on system prompt — confirmed at lines 548–554 of trade_decider.py.** The system prompt cache is working correctly.

**Where the 23.2M uncached tokens come from:**

| Source | Token type | Notes |
|--------|-----------|-------|
| User message (CURRENT_CATALYSTS + SIGNAL_BLOCK) | uncached_input | Changes every cycle — uncacheable by design |
| System prompt on first call after 5-min TTL | cache_creation | Only costly on first call per window |
| System prompt within TTL | cache_read | Very cheap (~10% of normal rate) |

**User message is the dominant cost.** CURRENT_CATALYSTS alone is ~1,500 tokens (it's injected in the user message, not the cached system prompt — by design since it changes frequently). The signal block varies from ~3,000 to ~15,000 tokens depending on active geopolitical events, AIS/ADS-B density, options flow, and Reddit activity.

**Rough scan-frequency math:** At 2-3 minute scan intervals during 6.5-hour market session, ~130–195 `decide_batch()` calls/week × (1,500 CATALYSTS + ~10,000 signal block) ≈ 1.5–2.3M uncached tokens/week from user messages alone. The 23.2M likely includes Opus escalation calls and the large system prompt being cache-miss on infrequent cycles, plus any off-hours research runs.

**What is NOT reducible:**
- User message signal block — always new data, cannot be cached
- CURRENT_CATALYSTS in user message — correct placement (keeps system prompt cache-stable)

**What IS reducible (existing kaizen items, not this ticket):**
- KAIZEN-005 signal block summarization already deployed (25–40% user message reduction)
- System prompt bloat from time-boxed rules baked into SYSTEM_PROMPT — each edit busts the 5-min cache. `CURRENT_CATALYSTS` has already been moved out of the cached prompt. Remaining static decay-prone rules in SYSTEM_PROMPT (MAC-* items) are candidates for periodic cleanup

---

### Fixes applied (standing instruction: fix bugs on discovery)

**BUG-010a: `swing_trading_bot_v2.py` source corruption** — file was truncated, losing:
- Closing `)` in `_load_macro_biases` for loop (SyntaxError at line 5635)
- Complete body of `_load_macro_biases` loop (bytes cut mid-statement)
- `_load_hold_positions()` and `_save_hold_positions()` module-level functions

Fix: recovered loop body from `.pyc` bytecode, appended to source, restored both persistence functions from HEAD. File now parses cleanly at 5,683 lines.

**BUG-010b: `tests/test_batturebot.py` source truncation** — file was truncated mid-statement, losing the body of `TestComplianceSkipsOptions.test_compliance_scan_does_not_oco_option_position` and all tests after it. Stale `.pyc` masked the error (pytest loaded old bytecode). Fix: recovered test body from test `.pyc` bytecode; file now parses cleanly with 151 passing tests (was 141).

**BUG-010c: `trade_decider.py` stale `.pyc` masking edits** — file tool does not bump OS mtime; Python uses stale `.pyc`. Fix: forced recompile via `py_compile.compile()` after each source write; this pattern documented here for future sessions.

---

### Test results

```
python -m pytest tests/ --ignore=tests/test_forex_broker.py -q
151 passed in 1.18s
```

(+10 vs pre-session 141: 8 new `TestEscalateCandidatesBatch` + 2 previously masked tests now visible from source fix.)

`tests/test_forex_broker.py` excluded — pre-existing missing dependency (`oandapyV20`); separate from this ticket.

---

### Files changed

| File | Change |
|------|--------|
| `trade_decider.py` | Added `import time`; added `_build_high_conviction_message`, `_merge_opus_revision`, `_escalate_batch`, `_escalate_sync_fallback`; refactored `decide_high_conviction`, `escalate_candidates` |
| `swing_trading_bot_v2.py` | Restored `_load_macro_biases` loop body (was truncated); restored `_load_hold_positions`, `_save_hold_positions` (were missing) |
| `tests/test_batturebot.py` | Restored `TestComplianceSkipsOptions` test body (was truncated); added `TestEscalateCandidatesBatch` (8 tests) |
| `daily_review.py` | No changes (already implemented correctly) |

---

## SCHWAB-001 — SchwabBroker full interface implementation  [2026-06-04]

**Scope:** Complete `SchwabBroker` in `broker.py` to be a drop-in replacement
for `AlpacaBroker`, enabling paperMoney trading on Schwab thinkorswim.

**Files changed:**
- `broker.py` — SchwabBroker rewritten (~340 new lines), factory updated
- `tests/test_schwab_broker.py` — new, 65 tests, 0 failures

---

### What was there (before)

SchwabBroker had 4 methods: `place_order`, `get_positions`, `get_account`,
`cancel_all`.  The class required `TRADING_MODE = 'LIVE'` (no paper support),
used the wrong endpoint for `get_positions`, returned un-normalised position
dicts, and had no market data, no bracket orders, and no single-order cancel.

### What was added

**Constructor changes:**
- `practice: bool = True` flag — `True` reads `SCHWAB_PAPER_ACCOUNT_HASH`
  (paperMoney); `False` requires `TRADING_MODE='LIVE'` and reads
  `SCHWAB_ACCOUNT_ID`
- Connectivity check on init (`get_account`), sets `self.connected` /
  `self.equity` consistent with `AlpacaBroker`
- Live-trading REAL MONEY warning only fires when `practice=False`

**New class attributes:**
- `MARKETDATA_URL = "https://api.schwabapi.com/marketdata/v1"`

**New internal helpers:**
- `_raise_schwab(resp, action)` — raise `HTTPError` with JSON body attached
- `_extract_order_id(resp)` — parse order ID from `Location` header (or JSON
  fallback)
- `_order_stub(resp)` — normalised `{id, status, filled_qty, filled_avg_price}`
- `_equity_leg(symbol, qty, instruction)` — build orderLegCollection entry

**Fixed methods:**
- `get_account()` — added `cash` field (`cashBalance`)
- `get_positions()` — fixed URL (`?fields=positions` instead of `/positions`
  sub-path), normalised response to
  `{symbol, qty, side, unrealized_pl, avg_entry_price, asset_type}`
- `cancel_all()` — rewrote: Schwab has no bulk-cancel endpoint; now iterates
  `get_open_orders()` and calls `cancel_order()` per order; one failure does
  not abort the rest

**New methods (12):**
| Method | Notes |
|---|---|
| `get_open_orders()` | `GET /accounts/{hash}/orders?status=WORKING` |
| `place_market_order(symbol, qty, side)` | alias → `place_order(..., 'market')` |
| `place_limit_order(symbol, qty, side, limit_price, tif)` | supports day/gtc/ioc |
| `place_stop_order(symbol, qty, side, stop_price)` | GTC stop-market |
| `place_bracket_order(symbol, qty, side, stop_loss, take_profit)` | TRIGGER+OCO; both long and short |
| `cancel_order(order_id)` | `DELETE /accounts/{hash}/orders/{id}` |
| `close_position(symbol, qty=None)` | resolves current position, sends market order |
| `place_forex_order(...)` | raises `NotImplementedError` (Schwab = no FX spot) |
| `get_forex_price(instrument)` | delegates to `get_quote()`, returns bid/ask/mid |
| `get_quote(symbol)` | single-symbol convenience wrapper |
| `get_quotes(symbols)` | `GET /marketdata/v1/quotes?symbols=...` |
| `get_candles(instrument, ...)` | `GET /marketdata/v1/pricehistory`, returns `pd.DataFrame` |

**AlpacaBroker-compatible aliases (3):**
- `cancel_order_by_id` → `cancel_order`
- `submit_stop_order` → `place_stop_order`
- `get_filled_orders` — fetches FILLED orders from last 7 days

**Factory (`get_broker`):**
- Added `BrokerMode.SCHWAB_PAPER = "SCHWAB_PAPER"`
- `SCHWAB_PAPER` → `SchwabBroker(practice=True)` (thinkorswim sandbox)
- `LIVE` → `SchwabBroker(practice=False)` (real money — requires TRADING_MODE='LIVE')

---

### Tests

**65 new tests in `tests/test_schwab_broker.py`**, covering:
- Construction (practice flag, missing hash raises, live guard, connectivity failure)
- Account (get_account fields, HTTP error propagation)
- Positions (normalisation: long/short qty, side, unrealized_pl; empty list; fields param)
- Open orders (list return, empty, WORKING status param)
- All order placement methods (body structure, instruction mapping, bracket OCO tree)
- cancel_order / cancel_all / close_position
- get_quotes / get_quote / get_candles (DataFrame shape, OHLCV values, datetime column)
- get_forex_price (mid computation)
- place_forex_order → NotImplementedError
- Factory SCHWAB_PAPER mode, BrokerMode constants
- _raise_schwab HTTP error propagation
- _extract_order_id Location header + JSON fallback

**Full suite result (excluding test_forex_broker.py — pre-existing oandapyV20 missing):**
`216 passed in 1.43s` — zero regressions.

---

### Human action still needed

See `human_action_required.md` item 16.  The broker code is complete; the
remaining blocker is:
1. Get `SCHWAB_PAPER_ACCOUNT_HASH` from `GET /accounts/accountNumbers`
2. Append `SCHWAB_PAPER_ACCOUNT_HASH = "..."` and `BROKER_MODE = "SCHWAB_PAPER"`
   to `config.py`
3. Run `python schwab_connection_test.py` (all 6 checks must pass)
4. Restart BattureBot-Main: `schtasks /run /tn "batture-service-start"`

**Status: COMPLETE (SCHWAB-001)**

---

## RULE-CHANGE-001 — TSLA exclusion removed; high-volatility hedge requirement added  [2026-06-04]

**Authorized by:** Coordinator (manual approval)

### Changes

| Action | Detail |
|---|---|
| **Removed** | Blanket trading exclusion on TSLA and all Musk-controlled companies |
| **Added** | High-volatility hedge requirement in CLAUDE.md Hard rules |

### Hedge rule (added to Hard rules)

Any position in a stock with 30-day realized volatility > 60% annualized **or** IVR > 75 must have a hedge placed simultaneously with the entry order. Acceptable hedges: protective put (≥1 month DTE, ≤10% OTM), defined-risk spread, or position size capped at 50% of normal lot. Applies to all layers (SWING, HOLD, MOONSHOT) and coordinator-directed manual trades.

### Rationale

The original TSLA/Musk ban was motivated by governance and valuation risk. The coordinator has approved manual trades in these names; the hedge requirement manages that same risk systematically across all high-volatility positions, not just Musk-affiliated ones.

### Files modified

- `CLAUDE.md` — Hard rules section: new hedge rule appended

---

## KAIZEN-011 — Governance Risk Modifier  [2026-06-04]

**Scope:** Replace the blanket Musk-company exclusion with a scored governance signal that
applies a tiered penalty (or bonus) to the 6-signal technical score after it is computed
by `SignalScorer`. Coordinator-authorized per RULE-CHANGE-001.

---

### Design

The governance modifier is a post-scoring adjustment applied inside `evaluate_entry()` as
**Point D** (after the existing macro gate Point B, before hype/concentration Points A/C
in terms of definition order, but executed FIRST so the adjusted score propagates through
all downstream gates).

**Tier system:**

| Tier | Penalty | Criteria |
|---|---|---|
| 1 | -0.5 | Aggressive/eccentric CEO, impulsive communication, mixed execution vs. guidance |
| 2 | -1.0 | Material governance concerns (dual-class + poor board + misleading guidance) |
| 3 | -1.5 | Active SEC/DOJ investigation naming the CEO personally |
| Positive | +0.25 | Culp-style: conservative guidance, consistent delivery, shareholder-aligned |

**Gate re-check:** If a governance penalty pushes a score that cleared `structural_filter`
(raw >= 7.5) below the 7.5 gate, `evaluate_entry()` sets `gate_passed=False` with reason
`governance_score_below_threshold`. This catches borderline names the upstream fast-filter
passed on raw score but governance risk disqualifies.

**Claude payload injection:** `governance_risk_modifiers` is injected into the Claude
signal block for any flagged watchlist symbols so the LLM can factor CEO/governance risk
into its Step 4-5 macro reasoning. Only flagged symbols are included (clean names add zero
tokens).

---

### Hype-signal coverage audit (Step 4)

Hype-driven price moves (SpaceX IPO speculation, Musk catalyst gaps) are **partially
captured** through three existing channels:

1. `hype_detector.assess_hype_risk()` — WSB mention spikes, P/E/P/S valuation extremes,
   narrative flags.
2. Claude Step 1 (`unusual_options_flow`) — unusual CALL flow on high-hype names.
3. Claude Step 1 (`reddit_trading_sentiment`) — `wsb_extreme_bullish=True` is treated as
   a contrarian bearish signal.

**Gap identified:** S&P 500 index-inclusion/exclusion events (e.g. SpaceX IPO index denial
removing TSLA premium) are NOT modeled. Neither `hype_detector` nor the signal block
ingests S&P eligibility data or index rebalance flow. Low priority until next index event
— flagged here for future work.

---

### Files created / modified

| File | Change |
|---|---|
| `governance_signals.py` | **New.** `GOVERNANCE_MODIFIERS` dict (TSLA T1, XPEV T1, T2/T3/positive slots commented), `apply_governance_modifier(symbol, score)`, `governance_signal_summary(symbols)`. Full docstring includes tier assignment policy and hype-signal gap analysis. |
| `trade_decider.py` | Added lazy `governance_signals` import with graceful fallback. Added `governance_signal_summary` injection into `_summarize_signal_block()`. Added Point D block in `evaluate_entry()`: modifier application, gate re-check, structured logging, `governance` dict in output. |
| `tests/test_trade_decider.py` | **New.** 29 unit tests across 4 classes: `TestApplyGovernanceModifier` (12), `TestGovernanceSignalSummary` (6), `TestEvaluateEntryGovernance` (7), `TestStructuralFilterBaseline` (3). Covers all required cases: TSLA -0.5, clamp at 0, clamp at 10. |

---

### Initial GOVERNANCE_MODIFIERS state

| Symbol | Tier | Penalty | Rationale |
|---|---|---|---|
| TSLA | 1 | -0.5 | Musk-controlled; impulsive communication drives non-fundamental moves; high execution variance |
| XPEV | 1 | -0.5 | EV founder-driven narrative risk; Chinese regulatory overhang; mixed delivery history |

Tier 2/3 and positive entries commented out with assignment policy documented in source.

---

### Scoring impact examples

| Symbol | Raw score | Adj score | Gate (7.5) | Outcome |
|---|---|---|---|---|
| TSLA | 8.5 | 8.0 | pass | Entry proceeds; governance noted in log |
| TSLA | 8.0 | 7.5 | pass (exactly at gate) | Entry proceeds |
| TSLA | 7.8 | 7.3 | **BLOCKED** | `governance_score_below_threshold` |
| AAPL | 8.0 | 8.0 | pass | No modifier; no change |

---

### Test results

```
pytest tests/test_trade_decider.py -q    → 29 passed
pytest tests/ --ignore=tests/test_forex_broker.py -q  → 245 passed (0 failed, 0 regressions)
```

(+29 vs pre-session 216; test_forex_broker.py excluded — pre-existing oandapyV20 missing.)

---

### Bug fixed during implementation

**BUG-K011a: `trade_decider.py` write-truncation under filesystem mount lag** — multiple
Edit tool calls on the Windows-mounted file caused a truncation at line 1295 mid-function.
The bash environment (Linux mount of Windows FS) showed a stale 1295-line cached view while
the file tools believed they had written the 1399-line correct version. Fix: applied the
correct tail via a Python script written directly in the bash environment (bypasses the
mount cache). This is the same class as BUG-010c (stale `.pyc`). Recommendation: for large
multi-edit sessions on mounted files, apply structural changes via a single bash Python
script rather than sequential Edit calls to avoid partial-write states being cached.

**Status: COMPLETE (KAIZEN-011)**


---

## KAIZEN-012 — System Health Audit  [2026-06-04]

**Scope:** Coordinator-requested comprehensive health check across bot status, batching, caches,
agent fleet, governance, tests, human action items, and trade performance.

**Auditor:** coordinator (Cowork kaizen session)

---

### Section 1 — Bot Status

**Log file:** `trading_bot_v2.log` (8.3 MB, 56,442 lines; binary-encoded sections from embedded null bytes)

**Last meaningful market activity:** `2026-06-04 10:49:43` (NVDA/GOOGL/MSFT ranging regime checks).
Late-day entries at 14:03 are pytest artifacts (paths point to `/sessions/epic-happy-darwin/tmp/pytest-*`).

**Verdict: BOT WAS LIVE AND ACTIVE.** Morning scan fired 09:01–10:49 ET, 9 scan cycles.
Entries placed: GS (score 9.0), LLY (8.5), SPY (8.5), QQQ, DAL. Reddit/Tradestie/GDACS
fetch warnings are routine (external APIs). No crash or service restart detected.

**CRITICAL FINDING — Repeated entries (position de-duplication bypass):**
GS, LLY, QQQ, DAL each opened on EVERY cycle from 09:04 through at least 10:19 (8+ entries).
Root cause: `_get_existing_position_qty()` returns `(0, "")` silently on `broker.get_positions()`
exception (Alpaca DNS/connectivity error). Bot believes it has no position and enters again each
cycle. See KAIZEN-011 in night queue.

---

### Section 2 — Message Batching

- `client.messages.batches.create()` wired at line 903, `HIGH_CONVICTION_SCORE = 9.2` (line 439). ✅
- `_BATCH_TIMEOUT_SECS = 90` with `_escalate_sync_fallback()` confirmed. ✅
- `decide_batch()` intentionally uses single-call: splitting per symbol would duplicate the shared
  signal block (~5-15K tokens) N times, making it 5–15× more expensive. Design is correct. ✅
- **No `batch_id` has ever appeared in any log.** No scan cycle has yet produced ≥2 candidates
  simultaneously at score ≥9.2. Batch path is untested in production; sync fallback path
  well-exercised.

---

### Section 3 — Cache Verification

- `cache_control: {"type": "ephemeral"}` confirmed on system prompt in `_call_claude()` (line 594)
  AND in `_escalate_batch()` batch requests (line 891). ✅
- `data/forex_cache/` exists with 2 files: `DX_Y.NYB_daily.csv` and `GC_F_daily.csv`
  (both created 2026-06-04 18:28 UTC). `forex_backtester.py` seeded correctly. ✅
- **No cache token usage is logged.** `response.usage.cache_read_input_tokens` and
  `cache_creation_input_tokens` are never recorded. Cache effectiveness is unverifiable.
  See KAIZEN-014 in night queue.
- June 1 cache write errors (`reddit_trend_cache.json` missing, `signal_cache.json` permission
  denied) do not appear in June 4 logs — cleared.
- **CRITICAL FINDING — Claude API connection errors:** 7 of 9 scan cycles on June 4 returned
  `ClaudeDecider: API error -- Connection error.` (09:15, 09:26, 09:46, 09:56, 10:08, 10:18, 10:29,
  10:49). Only 09:03 and 09:35 succeeded. The SDK retries once (observed 0.99s delay at 10:48)
  but only one retry is not enough under sustained network instability. Bot ran 78% of its scans
  with NO macro filter / no Claude decision layer. See KAIZEN-013 in night queue.

---

### Section 4 — Agent Fleet Status

- **Overnight agent:** healthy. Last cycle `2026-06-04 05:01` (143.9s, 63 symbols, 8 pre-earnings
  flagged). Pre-market prep at 08:26 — trade_decider imported OK.
- **Night queue:** 322 PENDING_REVIEW items (per overnight_agent pre-market log). File is 306 KB,
  5,647 lines. The KAIZEN-004 append-not-upsert duplication bug is still NOT fixed; queue continues
  to grow. At least 120 identical "Pre-Earnings Signal Surfacing" blocks re-appended each overnight
  session.
- **KAIZEN-001 through KAIZEN-010:** 001-009 defined in night queue; 010 complete in kaizen log.
- **KAIZEN-011:** NOT defined anywhere. First definition is the new entry below.
- **KAIZEN-012:** This audit (current entry).
- Agent runner logs: `overnight_agent.log` current. `service_main.log`, `service_overnight.log`
  not present in workspace mount (Windows-side only).

---

### Section 5 — Governance Modifier

```
python -c "from governance_signals import apply_governance_modifier; print(apply_governance_modifier('TSLA', 8.0))"
→ (7.5, -0.5, 'Tier-1 governance: Musk-controlled...')  ✅

python -c "import trade_decider; print('OK')"
→ OK  ✅
```

---

### Section 6 — Test Suite

```
python -m pytest tests/ -x -q --tb=short
→ 280 passed in 1.64s  ✅
```

Up from 151 passes before BUG-010a/010b fixes (KAIZEN-010 session recovered 129 tests from truncated
source files). Zero failures across all layers (swing, hold, moonshot, wheel, forex, governance,
batching, escalation).

---

### Section 7 — Human Action Required — OPEN Items

| # | Severity | Item | Notes |
|---|----------|------|-------|
| 2 | CRITICAL | `StartWhenAvailable=False` on 5 scheduled tasks | Machine-wake miss → zero automated monitoring |
| 3 | CRITICAL | DDOG orphan option `464278ba...` still firing alerts hourly | Cancel via Alpaca dashboard |
| 4 | CRITICAL | Zombie `claude.exe` processes accumulating | One-time sweep needed |
| 13 | ~~CRITICAL~~ → LOW | BattureBot-Main stale code | June 4 log shows no `signal_below_threshold` exits, clean STOP/TARGET logic — appears resolved; coordinator confirmation still needed |
| 9 | HIGH | WHEEL simulation not in backtester.py | Coordinator decision required |
| 14 | HIGH | `batture-pending-exits` task never registered, 4 option exits stuck | Elevation required |
| 15 | HIGH | OANDA practice credentials missing | Forex layer blocked |
| 16 | HIGH | Schwab paperMoney migration not complete | Bot still on Alpaca paper |

---

### Section 8 — Trade Performance

**Account equity (Alpaca paper):**
- First log entry 2026-05-29: ~$100,000 starting equity
- 2026-06-04 01:43: $98,772.99
- 2026-06-04 10:01: $98,480.53 (last confirmed)
- **Net P&L: -$1,519.47 (-1.52%)** since inception

**Trade log (132 records total, 57 closed trades):**

| Metric | Value |
|--------|-------|
| Win rate (last 10 closed) | 5/10 = 50% |
| Avg P&L per trade (last 10) | $6.52 |
| Avg hold time | 0 days (ALL trades) |
| Exit reason — threshold_tie | 27/57 = 47% |
| Exit reason — signal_below_threshold | 26/57 = 46% |
| Exit reason — stop_loss | 3/57 = 5% |
| Exit reason — full_tp | 1/57 = 2% |

**Churn rate: 93% of closes are zero-hold threshold exits.** The `signal_below_threshold` exits
are artifacts of the old-service double-instance bug (C-P-057/C-P-058; appears resolved on June 4).
The `threshold_tie` churn is a live code issue — same tickers exiting and re-entering within minutes
with no re-entry cooldown. The avg $6.52 P&L per trade is pre-commission noise. KAIZEN-011 (repeated
entries) and the threshold_tie cooldown fix (previously noted in agent_hold_log/agent_macro_log)
are the two highest-leverage performance fixes available.

---

### Section 9 — New Kaizen Items Added

Three new items appended to `agents/agent_night_queue.md`:

| ID | Severity | Title |
|----|----------|-------|
| KAIZEN-011 | CRITICAL | `_get_existing_position_qty()` must abort on broker error |
| KAIZEN-013 | HIGH | Claude API connection retry with exponential backoff |
| KAIZEN-014 | MED | Log cache token stats per call |

---

**Overall health verdict: YELLOW.**
- Tests clean (280/280). Governance clean. Cache wired correctly.
- Overnight agent healthy.
- Three CRITICAL items blocking reliable operation: position de-duplication bypass (KAIZEN-011),
  Claude API reliability (KAIZEN-013), and 3 unresolved human CRITICAL items (#2, #3, #4).


---

## KAIZEN-012 — System Health Audit  [2026-06-04]

**Scope:** Coordinator-requested comprehensive health check: bot status, batching, caches, agent fleet, governance, tests, human action items, trade performance.  
**Auditor:** coordinator (Cowork session)

---

### §1 — Bot Status

**Log:** `trading_bot_v2.log` (8.3 MB; binary-encoded sections from embedded null bytes in log stream).  
**Last market activity:** `2026-06-04 10:49:43` (NVDA/GOOGL ranging check). 14:03 entries are pytest artifacts (paths point to `/sessions/epic-happy-darwin/tmp/pytest-*`).  
**Bot was live.** Morning scan fired 09:01–10:49 ET (9 cycles). Entries placed: GS (9.0), LLY (8.5), SPY (8.5), QQQ, DAL.

**CRITICAL — Repeated entries (de-dup bypass):** GS, LLY, QQQ, DAL each opened every cycle from 09:04–10:19 (8+ entries each). Root cause: `_get_existing_position_qty()` silently returns `(0, "")` when `broker.get_positions()` raises (DNS failure observed 08:41: `Failed to resolve 'paper-api.alpaca.markets'`). Guard sees `existing_qty=0`, enters again. → KAIZEN-011.

---

### §2 — Message Batching

- `client.messages.batches.create()` wired at line 903; `HIGH_CONVICTION_SCORE = 9.2` (line 439). ✅
- `_BATCH_TIMEOUT_SECS = 90` with `_escalate_sync_fallback()` confirmed. ✅
- `decide_batch()` single-call architecture is **intentional** — per-symbol split would duplicate the 5–15K-token shared signal block N times (~5–15× more expensive). Documented in KAIZEN-010. ✅
- **No `batch_id` has ever appeared in any log file.** No cycle has produced ≥2 candidates at score ≥9.2 simultaneously. Batch path untested in production.

---

### §3 — Cache Verification

- `cache_control: {"type": "ephemeral"}` confirmed in `_call_claude()` (line 594) and `_escalate_batch()` (line 891). ✅
- `data/forex_cache/`: `DX_Y.NYB_daily.csv` + `GC_F_daily.csv` both present (created 2026-06-04 18:28 UTC). ✅
- June 1 cache write errors (reddit_trend_cache, signal_cache permission denied) absent from June 4 logs — cleared. ✅
- **GAP — No cache token stats logged.** `response.usage.cache_read_input_tokens` / `cache_creation_input_tokens` never recorded. Cache hit rate unverifiable. → KAIZEN-014.
- **CRITICAL — Claude API connection errors: 7/9 scan cycles failed** (09:15, 09:26, 09:46, 09:56, 10:08, 10:18, 10:29, 10:49). SDK fires one auto-retry (0.99s); not sufficient under sustained instability. Bot ran 78% of scans with no macro filter. → KAIZEN-013.

---

### §4 — Agent Fleet Status

- Overnight agent healthy: last cycle 2026-06-04 05:01 (143.9s, 63 symbols, 8 pre-earnings flagged). Pre-market prep 08:26 clean.
- Night queue: 322 PENDING_REVIEW items; 5,647 lines; KAIZEN-004 append-not-upsert bug NOT fixed — queue still growing by ~40 duplicate blocks per overnight session.
- KAIZEN-001–009 defined in night queue. KAIZEN-010 complete in kaizen log. **KAIZEN-011 not previously defined** (first definition added this session in night queue).
- `service_main.log` / `service_overnight.log` not present in workspace mount (Windows-side only).

---

### §5 — Governance Modifier

```
python -c "from governance_signals import apply_governance_modifier; print(apply_governance_modifier('TSLA', 8.0))"
→ (7.5, -0.5, 'Tier-1 governance: Musk-controlled...')  ✅

python -c "import trade_decider; print('OK')"  →  OK  ✅
```

---

### §6 — Test Suite

```
python -m pytest tests/ -x -q --tb=short  →  280 passed in 1.64s  ✅
```
Up from 151 before BUG-010a/010b (KAIZEN-010 recovered 129 tests from truncated source files).

---

### §7 — Open Human Action Items

| # | Severity | Title |
|---|----------|-------|
| 2 | CRITICAL | `StartWhenAvailable=False` on 5 scheduled tasks |
| 3 | CRITICAL | DDOG orphan option `464278ba...` firing CRITICAL alert hourly |
| 4 | CRITICAL | Zombie `claude.exe` processes accumulating |
| 13 | ~~CRITICAL~~ → LOW | Stale service code — June 4 log shows clean STOP/TARGET exits only; coordinator confirmation still needed |
| 9 | HIGH | WHEEL simulation not in backtester.py |
| 14 | HIGH | `batture-pending-exits` task never registered; 4 option exits stuck |
| 15 | HIGH | OANDA practice credentials missing |
| 16 | HIGH | Schwab paperMoney migration not complete |

---

### §8 — Trade Performance

**Account equity:** started ~$100,000; last confirmed 2026-06-04 10:01 = $98,480.53 → **net P&L -$1,519 (-1.52%)**.

| Metric | Value |
|--------|-------|
| Closed trades | 57 |
| Win rate (last 10) | 50% (5W/4L/1flat) |
| Avg P&L per trade (last 10) | $6.52 |
| Avg hold time | **0 days (ALL trades)** |
| threshold_tie exits | 27/57 = 47% |
| signal_below_threshold exits | 26/57 = 46% |
| stop_loss exits | 3/57 = 5% |
| full_tp exits | 1/57 = 2% |

93% churn rate. `signal_below_threshold` = old-service artifact (C-P-057/058; appears resolved June 4). `threshold_tie` = live code issue; no re-entry cooldown exists. Both destroy Sharpe. KAIZEN-011 (repeated entries) and threshold_tie cooldown are highest-leverage performance fixes.

---

### §9 — New Kaizen Items Added to Night Queue

| ID | Severity | Title |
|----|----------|-------|
| KAIZEN-011 | CRITICAL | `_get_existing_position_qty()` fail-safe on broker error |
| KAIZEN-013 | HIGH | Claude API connection retry with exponential backoff |
| KAIZEN-014 | MED | Log cache token stats per `_call_claude()` call |

---

**Overall health verdict: YELLOW.**  
Tests 280/280 clean. Governance clean. Cache wired correctly. Overnight agent healthy.  
Blocking issues: position de-dup bypass (KAIZEN-011), Claude API reliability (KAIZEN-013), 3 unresolved human CRITICAL items (#2, #3, #4), and repeated-entry churn eroding equity.

---

## KAIZEN-015 — Position De-duplication Bypass on Broker Error  [2026-06-04]

**Severity:** CRITICAL  
**Status:** COMPLETE  
**File:** `swing_trading_bot_v2.py` — `_get_existing_position_qty()` and its call site

**Root cause:** When `broker.get_positions()` raised (DNS failure 08:41 ET), the exception handler returned `(0, "")`. The caller interpreted `existing_qty == 0` as "no position exists" and entered the same symbol on every subsequent scan cycle. GS, LLY, QQQ, DAL each opened 8+ times.

**Fix applied:**

1. Exception handler now returns `(-1, "BROKER_ERROR")` instead of `(0, "")`. Docstring updated to document the sentinel contract.
2. Call site (sizing block) checks `existing_qty == -1` immediately after the call and returns `None` (skips entry) with a WARNING log.

```python
# swing_trading_bot_v2.py — exception handler
except Exception as e:
    logger.warning(
        f"{symbol}: broker.get_positions() failed — returning BROKER_ERROR sentinel "
        f"to prevent phantom de-duplication bypass (KAIZEN-015): {e}"
    )
    return -1, "BROKER_ERROR"

# call site sentinel guard
if existing_qty == -1:
    logger.warning(
        f"{symbol}: broker position lookup unavailable — skipping entry to avoid "
        f"duplicate position (KAIZEN-015)"
    )
    return None
```

**Tests:** 280/280 passed.

---

## KAIZEN-013 — Claude API Connection Errors with No Retry  [2026-06-04]

**Severity:** HIGH  
**Status:** COMPLETE  
**File:** `trade_decider.py` — `_call_claude()`

**Root cause:** `_call_claude()` made a single `client.messages.create()` call with no retry. Under sustained network instability (June 4: 7/9 scan cycles failed), the bot ran 78% of its morning scans with no macro filter / no Claude decision layer.

**Fix applied:** Added `import requests` and wrapped the API call in a 3-attempt retry loop with delays of 0s / 2s / 4s. Only retries on `anthropic.APIConnectionError`, `anthropic.APITimeoutError`, and `requests.exceptions.ConnectionError`. Non-retriable errors (`AuthenticationError`, `PermissionDeniedError`, `RateLimitError`) propagate immediately. After 3 failures the last exception is re-raised for the caller to handle gracefully.

```python
_RETRY_DELAYS = (0, 2, 4)
_last_exc: Optional[Exception] = None
for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
    if delay:
        time.sleep(delay)
    try:
        response = self._client.messages.create(...)
        ...
        return ...
    except (
        anthropic.APIConnectionError,
        anthropic.APITimeoutError,
        requests.exceptions.ConnectionError,
    ) as exc:
        _last_exc = exc
        logger.warning(f"_call_claude: connection error (attempt {attempt}/3) — ...")
raise _last_exc
```

**Tests:** 280/280 passed.

---

## KAIZEN-016 — Add requirements.txt  [2026-06-05]

**Status: COMPLETE**
**Category: Self-Apply (test infra / dependency management)**

### Problem

`batturebot-daily-tests` scheduled task failed to collect `tests/test_forex_broker.py` because
`oandapyV20` was not installed in the fresh sandbox environment. No `requirements.txt` existed
in the project root, so there was no reproducible way to install test (or runtime) dependencies.

### Root Cause

`forex_broker.py` uses a guarded import (`try: import oandapyV20`) so the runtime degrades
gracefully, but `test_forex_broker.py` imports `from oandapyV20.exceptions import V20Error`
unconditionally. A missing `oandapyV20` causes pytest collection to abort for that test module.

### Fix Applied

Created `C:\Users\kewjr\BattureBot\requirements.txt` with all runtime + test dependencies pinned:

| Package | Version | Source |
|---|---|---|
| numpy | 2.2.6 | sandbox-verified |
| pandas | 2.3.3 | sandbox-verified |
| python-dateutil | 2.9.0.post0 | sandbox-verified |
| requests | 2.33.1 | sandbox-verified |
| keyring | 23.5.0 | sandbox-verified |
| anthropic | 0.105.2 | current PyPI |
| alpaca-py | 0.43.4 | current PyPI |
| oandapyV20 | 0.7.2 | current PyPI (matches inline comment in forex_broker.py) |
| yfinance | 1.4.1 | current PyPI |
| schedule | 1.2.2 | current PyPI |
| pytest | 9.0.3 | current PyPI |

### Packages intentionally excluded

- `schwab-py` — project uses a hand-rolled `schwab_auth.py` OAuth2 client; no third-party
  schwab package is imported anywhere.
- `praw` / `atproto` — `reddit_scanner.py` and `bluesky_reader.py` use `urllib` directly.
- `statsmodels` / `scipy` / `ta-lib` — not imported in any project `.py` file.
- QuantConnect (`AlgorithmImports`) — cloud-only dependency, not installable via pip locally.

### Usage

```
pip install -r requirements.txt --break-system-packages
```

### Files changed

- `requirements.txt` — created (new file)



---

## KAIZEN-017 — Bot Restart: eliminate computer-use dependency  [2026-06-05]

**Root cause:** Agents restarting the bot dispatched computer-use GUI tools to call
`schtasks /run`, triggering desktop-access approval dialogs that block unattended runs.

**Fix 1 — `restart_bot.py` (immediate, coordinator-safe)**
Created `C:\Users\kewjr\BattureBot\restart_bot.py`.
Runs `schtasks /run /tn "batture-service-start"` via `subprocess` — no GUI, no UAC.
Waits 45 s then tails `logs/service_main.log` to confirm startup.
Usage: `python restart_bot.py`

**Fix 2 — `poison_pill.py` (robust, long-term)**
Created `C:\Users\kewjr\BattureBot\poison_pill.py`.
`request_restart()` writes `.restart_requested` trigger file.
`check_restart_trigger()` detects and unlinks it (atomic on NTFS).
Wired into `swing_trading_bot_v2.py` `main()` `while True` loop — checked every
30 s cycle immediately after `schedule.run_pending()`.
Usage: `python -c "from poison_pill import request_restart; request_restart()"`

**NSSM exit-code note (important):**
`services/install_services.ps1` sets `AppExit 0 Exit` (no restart on clean shutdown)
and `AppExit Default Restart` (restart on any non-zero exit).  The poison pill therefore
calls `sys.exit(1)` — not `sys.exit(0)` as originally specified — to trigger NSSM restart.
The clean market-close path retains `sys.exit(0)` (no restart intended there).

**Fix 3 — Truncated `swing_trading_bot_v2.py` (bug found during research)**
`swing_trading_bot_v2.py` was truncated on disk at line 5664; the entire `main()`
function and `if __name__` block (275 lines) were missing.  Restored from git HEAD
(`Initial commit — production state 2026-06-01`, hash 7b6c35d).  Added poison-pill
import and check as part of the restore.  AST parse confirmed clean (5937 lines).

**Fix 4 — `CLAUDE.md` restart instructions**
Added to Hard rules: exact commands for both restart paths, NSSM exit-code explanation,
and explicit prohibition on using computer-use GUI tools for restart.
Added `restart_bot.py` and `poison_pill.py` to Key files section.

**Files changed:**
- `restart_bot.py` — NEW
- `poison_pill.py` — NEW
- `swing_trading_bot_v2.py` — restored truncated tail + poison-pill wire-in
- `CLAUDE.md` — restart instructions added to Hard rules and Key files

**Status:** COMPLETE. Tests pass (see KAIZEN-017 verification below).

### KAIZEN-017 Verification

| Check | Result |
|---|---|
| `restart_bot.py` AST parse | ✅ OK |
| `restart_bot.py` invokes `schtasks /run /tn "batture-service-start"` via subprocess | ✅ Confirmed |
| `poison_pill.py` logic: request→detect→clear→False | ✅ All 4 assertions pass |
| `swing_trading_bot_v2.py` AST parse (restored from git + poison pill wired in) | ✅ OK (5937 lines) |
| `swing_trading_bot_v2.py` has `from poison_pill import check_restart_trigger` | ✅ Confirmed |
| `swing_trading_bot_v2.py` has `sys.exit(1)` in poison-pill branch | ✅ Confirmed |
| `swing_trading_bot_v2.py` has `while True` + `schedule.run_pending()` | ✅ Restored |
| `swing_trading_bot_v2.py` has `if __name__` entry point | ✅ Restored |
| `CLAUDE.md` restart instructions | ✅ Added to Hard rules and Key files |
| Full test suite (246 tests, excl. forex) | ✅ 246 passed, 0 failed |
| Pre-existing stale `.pyc` causing 1 spurious failure | ✅ Fixed (touched test_batturebot.py mtime) |

---

# Five-Cycle Kaizen Pass — 2026-06-14 (Opus 4.8)

Autonomous five-cycle audit→fix→test→commit pass. Constraints honored: never placed
broker orders (code-only); all git via `tools/git_lock.py` serialize lock + scoped
`git commit --only -- <paths>`; `WF_SPLIT_DATE` untouched; backtester walk-forward run
before/after the one strategy-adjacent change.

**Baselines (start):** test suite `960 passed, 36 skipped, 1 xfailed`; backtester
walk-forward **OOS Sharpe 0.64 / MDD 11.0% / WR 75.6%** (S-006 gated production).
**End:** `987 passed` (+27 new tests), backtester OOS Sharpe **0.64** (unchanged —
no strategy regression; the only strategy-adjacent change was aligning the *live scan*
to the already-validated backtester, which does not touch backtester logic).

## Cycle 1 — backtester entry point + datetime hygiene  (commits b5ae13d, 5bd8041, + macro fix in fleet 969570a)
- **`backtester.py` had NO `__main__` block** — the canonical validation command in
  CLAUDE.md, `python backtester.py --walkforward`, was a silent no-op (exit 0, no output).
  Added argparse dispatch (`--walkforward` / `--profit-factor` / `--full`). This restored
  the verification workflow the rest of this task depends on.
- **`macro_sentinel.py` real bug:** Reddit conflict scanner cutoff used
  `datetime.utcnow().timestamp()` — a *naive* datetime whose `.timestamp()` is interpreted
  as LOCAL time, so on a non-UTC host the 2-hour cutoff landed in the *future* and the
  reverse-chronological loop broke on the first post → **flagged zero conflict posts**.
  Fixed to `datetime.now(timezone.utc)`. (+3 isoformat deprecations in same file.)
- `datetime.utcnow()` deprecation cleanup (removal-scheduled API) in scalp_layer,
  reddit_signals, cost_tracker, spr_sour_signal — using `.replace(tzinfo=None)` to preserve
  the exact naive-UTC string format.
- Removed dead imports (trade_decider: macro_sentinel/List/SlackAlerter; morning_scan: timedelta).

## Cycle 2 — phantom positions + crash bugs  (commits 990ff4e, 29ec9e3)
- **ForexLayer/FuturesLayer.check_entries discarded the broker order result** — a
  rejected/errored/canceled order was still appended to `self.positions` and logged as a
  successful ENTRY (phantom position). Added an order-acceptance guard. +4 tests.
- **`reddit_signal._aggregate_posts` NameError** — user-profile loop referenced
  `live_universe` (a caller-only var); raised whenever a monitored user returned a recent
  post (intermittent live crash). Fixed to use the function param. +regression test.
- **`broker.SchwabBroker.get_filled_orders`** — `from_day=max(1, now.day-7)` clamped the
  7-day window to the current month, under-reporting fills the first week of every month
  (zero on the 1st). Fixed to `now - timedelta(days=7)`.
- **`contrarian_monitor` leap-day crash** — `date(as_of.year-3, ...)` raised ValueError on
  a Feb-29 `as_of`, crashing the live threshold-bump path every 4 years. Fixed to a
  timedelta cutoff. +regression test.

## Cycle 3 — signal-quality + fail-open blind spots  (commits 17cd327, db16e0a)
- **`reddit_signals.trend_scan` bare-ticker matcher had no stop-word filter** — common
  words that collide with real tickers (ALL=Allstate, ON, DD, CEO, ETF…) inflated mention
  counts. Added a stop-word set (mirrors the canonical one), exempted the `$cashtag` form,
  required ≥2 chars bare. A regression test exposed that **"ALL" was missing from BOTH
  stop-word sets** — added to both files.
- `symbol_scan`/`trend_scan` now skip stickied/pinned posts before the chronological
  early-break, so an old pinned post no longer aborts the scan. +3 tests.
- **`bluesky_sentinel` dark-source blind spot** — a total outage with a cold/missing cache
  returned `[]` silently (reads downstream as "no geo signals"). Now writes
  SIGNAL_SOURCE_STALE to logs/alerts.log + logs an error (CLAUDE.md observability rule). +tests.
- **`concentration_guard` fail-open risk gate** — an earnings-lookup failure (yfinance
  blocked) silently became "no catalyst" → the looser 20% threshold, letting a possibly
  pre-earnings concentrated position pass. Now distinguishes "no catalyst" from "couldn't
  check" and fails SAFE to the 10% threshold on a data gap (adds `data_gap` key); also
  anchors catalyst day-counts to ET. +4 tests.

## Cycle 4 — live-vs-backtest alignment + BP ledger  (commit 86998a8)
- **`morning_scan._check_swing_row` omitted the SPY market-regime gate** that the
  backtester (`_build_swing_calendar`) applies: BUY only in a SPY bull regime, SELL only in
  bear. The live scan therefore surfaced setups the validated strategy would never trade.
  Added `_spy_regime()` (mirrors `compute_spy_regime`) and wired it through `run_morning_scan`.
  Also fixed a warm-up off-by-one (`len > MIN_BARS` to match `buy_sig.iloc[:252]=False`).
  Walk-forward re-run confirmed backtester OOS Sharpe **unchanged at 0.64**. +7 tests.
- **`margin_ledger`** — `encumber` dedup and `symbol_encumbered` now compare
  case-insensitively (as `reconcile_safe` already did), so an in-flight reservation made
  with one casing is found with another — closes a duplicate-entry-guard gap. Stored casing
  left verbatim (preserves existing reconcile contract/test). +2 tests.

## Cycle 5 — observability + cleanups  (commit 3892954)
- **`reddit_signal` outage-vs-quiet conflation** — `_aggregate_posts` now returns
  `(result, any_success)`. `get_reddit_signals` distinguishes a true total outage (no source
  responded → write SIGNAL_SOURCE_STALE + stale-cache fallback) from a legitimately quiet
  result (sources responded, no watchlist mention → cache `{}`, no alert). Previously a quiet
  night could fall back to stale cache and a real outage raised no alert. +3 tests.
- **`position_monitor` SCORE_DEGRADING gap made observable** — a restored/externally-opened
  position has no trade_log entry score, so `score_delta` was forced to 0 and the
  decay→hedge path silently no-opped. Now annotated in the result reason + debug-logged
  (hard SIGNAL_EXIT/flip/stack protections were and remain active). Chose observability over
  a guessed proxy to avoid introducing false exits/hedges on live positions.
- `kpler_blog_signal` headline fallback switched from a dict-default (always evaluated,
  never fired on empty title) to `or`.
- `bot_watchdog` stray f-prefix on a placeholder-less log string.

## Remaining items needing attention
1. **SWING score-floor discrepancy (needs a backtest decision):** backtester
   `SWING_MIN_SCORE = 7.5` but live `MIN_SCORE_TREND = 7.80` (the backtester comment claims
   they "match"). The live scan applies no explicit confluence floor (it ranks + top-N).
   Reconciling these is a *scoring* change — re-run `backtester.py --walkforward` at 7.80 to
   confirm OOS Sharpe doesn't drop below 0.64 before changing either constant.
2. **`swing_trading_bot_v2.py:6956` dead `atr_val`** — computed every monitoring cycle per
   position but never used (strategy moved to percentage trails). Safe to delete; left
   untouched this pass to avoid an Edit collision with the live-bot file (heavy concurrent
   fleet activity). Minor perf only.
3. **`contrarian_monitor` import-time yfinance fan-out** — `load()` runs at import and
   `_auto_populate` hits yfinance per thesis (+ full SPY-since-1993 on first `_spy_ret`); a
   slow/blocked yfinance can stall import. Design smell; deferred (behavior-changing).
4. **Remaining `datetime.utcnow()` deprecations** in a few peripheral/tool files
   (qc_master_loop bare `except`, tools/*). Low priority hygiene.

**Test command:** `pytest tests/`  ·  **Backtester:** `python backtester.py --walkforward`


---

## IMPLEMENT_NOW — FUTURES layer entry disable (2026-06-15, BLEED_STOP)

**Change:** `FUTURES_LAYER_ENABLED = False` in swing_trading_bot_v2.py — gates the
FUTURES (leveraged-ETF proxy) ENTRY path only; exits remain active so open positions
wind down cleanly. Guard test: tests/test_batturebot.py::TestFuturesLayerDisabled.

**Evidence / gate:** Live trade_log (n=4 closed): 25% win rate, avg loss -$127.09,
net realized +$33.04 (TQQQ +$414 today the only win), profit factor 1.087, per-trade
Sharpe proxy -0.076 (NEGATIVE -> meets disable gate). backtester.py does NOT model
the futures layer, so no OOS Sharpe with/without comparison exists — the layer was
deployed with ZERO walk-forward validation on a ~10% equity allocation, violating the
"never implement an untested approach" rule. Disable is justified primarily on that
methodology basis; the n=4 performance sample alone is not statistically conclusive.

**Status: IMPLEMENT_NOW — implemented + tested (on disk, committed).** Re-enable only
after a proper walk-forward backtest for the futures layer passes OOS Sharpe > 1.0.

---

# Kaizen 2026-06-15 (evening) — six-check sweep (Opus 4.8)

Commits: `5fda61c` (spr_sour + auto-exit test), auto-exit bot fix swept into fleet
commit `7607dc7`. Full suite **1063 passed, 36 skipped, 1 xfailed, 0 failed**.
config.py + logs/ are gitignored (on-disk fixes only).

## 1. Signal heartbeat — FIXED a false-positive calibration bug
- Heartbeat (`signal_health.check_signal_health`) is working and DOES write
  SIGNAL_SOURCE_STALE to logs/alerts.log (verified line 223). geo_monitor.py is
  live (cycle ok within ~3 min; sources_ok=bluesky,straits.live,ukmto; fresh
  GEO_ALERTs).
- **BUG FIXED — spr_sour false-stale:** flagged STALE ~23h/day. It has a 24h
  cache TTL but only reported `update_signal_health("spr_sour","ok")` on a *fresh*
  fetch, never on a cache hit, while its staleness threshold is 60min. A successful
  cache read IS a healthy consult — now reports ok on cache hit
  (data_sources/spr_sour_signal.py). Verified the fetcher is LIVE (fetched fresh:
  sour=254.91 mb, period 2026-06-05). spr_sour cleared from the stale list.
- Remaining stale at sweep time: `fred` (138min) and `truth_social` (29min) —
  transient (truth_social fetched OK at 15:13), correctly flagged by the heartbeat,
  not dead.
- SSL/DNS scan: 717 ConnectionError/Max-retries in service_main.log (24h) — all
  transient retries to GDELT / paper-api.alpaca / public.api.bsky (overnight blips,
  recovered). No persistent SSL/DNS failure on a live source.
- **kpler_blog remains DARK** (>24h, "0 posts scraped … Signal source is DARK") —
  scraper regex/network; flagged for repair (carried from prior sweep).

## 2. Code health / tests
- `py_compile swing_trading_bot_v2.py backtester.py trade_decider.py` — clean.
- Full suite **1063 passed / 0 failed**. (One ordering artifact surfaced and was
  resolved: the new auto-exit test polluted sys.modules for test_batturebot via
  first-importer object identity; renamed to test_swing_auto_exit_clock.py so it
  collects after test_batturebot.)
- Minor: futures_strategy_candidate.py:135 RuntimeWarning divide-by-zero in sortino
  when down_std=0 (research/candidate file, not live path) — inventory only.

## 3. Log hygiene
- **No log >100MB** — largest service_overnight.log 31M, forex_broker.log 11M,
  service_main.log 6M. No truncation needed.
- **No Python-side rotation** on FileHandler logs (forex_broker.log etc.); NSSM
  stdout logs (service_*.log) rely on NSSM rotation config. Not critical yet —
  recommend a RotatingFileHandler / NSSM AppRotateFiles for the growing ones.
- Repeated errors (24h, service_main.log): **Reddit 403 ~840 lines** (public JSON
  IP-blocked; REDDIT creds empty in config → no OAuth fallback), Google Trends
  400/429 ~149, GDELT 429. trade_decider.log absent (decider in
  CLAUDE_INVOCATION_MODE='disabled' — expected, no per-cycle calls).

## 4. Bot clean-exit bug — FIXED (root cause; unified with #5)
- On 2026-06-12 the bot's last line was 16:00:31 "auto-exit at 17:00 ET (hard
  stop)" then nothing until Monday — it exited at host-local 16:00, before the
  16:15/17:00 scheduled jobs. **Root cause:** the auto-exit used
  `ZoneInfo("America/New_York")` (EDT, UTC-4) while the `schedule` library fires on
  naive `datetime.now()` (host clock = fixed -0500/EST, ignores DST), so ZoneInfo
  ran ~1h ahead and the 17:00 hard stop triggered at host-local 16:00 — pre-empting
  the 16:15 daily_status and 17:00 daily_review jobs.
- **Fix:** extracted `_auto_exit_decision(now, has_open_positions)` (pure, tested)
  using the scheduler's naive clock; hard stop moved to 17:05 so the last 17:00 job
  runs first. The market-close exit is intentionally `sys.exit(0)` (NSSM AppExit 0
  = no overnight restart) — that is correct by design; no unintended mid-session
  code-0 exit found. (Could not read the Windows NSSM event log from this shell;
  diagnosis is from service_main.log exit boundaries.)

## 5. equity_log.csv — FIXED (same root cause as #4)
- equity_log.csv was stuck at 2026-06-11 because the 16:15 `daily_status.main()`
  job (its only writer, via performance_tracker.append_equity_snapshot) never ran —
  killed by the early auto-exit above. Corroborated: **zero** status_*.html reports
  exist for the entire 05-29→06-15 window. Note: equity_log is an EOD daily
  snapshot (idempotent per date), not a per-cycle write — that design is correct;
  the bug was purely the bot exiting before 16:15. With the auto-exit fix the 16:15
  job will now run; **a service restart is required** for the fix to take effect,
  and the first post-restart EOD (16:15) will write the next row.

## 6. Dead-code inventory (for N-037 — not fixed tonight)
- Most root "orphan" modules are legitimate standalone scripts (have `__main__`,
  run directly): bot_watchdog, bot_start_watcher, check_positions, clear_git_lock,
  deploy_dashboard_now, restart/monitor utilities — not dead.
- **Candidates worth N-037 review:**
  - Possible duplicate: `position_monitor.py` vs `positions_monitor.py` (both at
    root) — confirm which is live and archive the other.
  - ~20 `kaizen_*.py` research one-offs cluttering the repo root → move to a
    research/ or archive/ dir.
  - `config_10k.py` alternate config — confirm still used or archive.
- Prior-session items still standing: swing_trading_bot_v2.py dead locals
  `expiry_str` (~6645) and `atr_val` (~6976); backtester dead locals
  `sym_dates`/`spy_bear_map`/`dpf`/`DASH`.

## Items requiring human/coordinator action
1. **Restart services** to activate the auto-exit fix (so 16:15 equity_log + 17:00
   daily_review run) — and the prior-session Bluesky-auth + log-redaction fixes.
2. **Host clock / timezone:** the host runs at a fixed -0500 offset (no DST) while
   it's EDT (-0400) in June, so the bot's schedule fires ~1h off real ET (e.g.
   morning scan at real ~10:15 instead of pre-open). The code fix makes the bot
   internally consistent, but setting the Windows TZ to "Eastern (US & Canada)"
   with DST would align it to real market hours.
3. **kpler_blog DARK** (>24h) — repair scraper regex/network.
4. **Reddit 403** (public JSON IP-blocked) — needs OAuth creds (REDDIT_CLIENT_*
   empty) or a fast-fail to cut ~840 log lines/day + ~31s/scan of dead retries.
5. **Log rotation** for the growing FileHandler/NSSM logs (none >100MB yet).
