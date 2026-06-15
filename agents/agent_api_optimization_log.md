# Agent API Optimization Log

External-API audit and call-reduction work. Goal: drive per-scan external API
calls toward zero **without** blinding any live signal or degrading OOS Sharpe.
"Zero" is read as *zero redundant* calls — aggressive caching, dedup, batching,
and reading already-polled state instead of re-fetching. Genuinely-fresh signal
fetches stay.

---

## 2026-06-14 — Audit + first applied fixes (session: api-opt)

### Method
Five parallel read-only audits (price/market data, macro/geo signals, news/RSS,
broker, LLM+cache infra). Audit findings were cross-checked against the live
source before any change — several sub-agent line numbers and cache-state claims
contradicted each other, so **nothing was applied on the audit's word alone**;
every applied fix was ground-truthed in the actual code and verified functionally.

### Existing cache infrastructure (reused, not reinvented)
- `macro_sentinel._load_cache(path, ttl)` / `_save_cache(path, data)` — mtime-TTL
  JSON cache helpers. ~40 signal sources already cache through these.
- `signal_health.py` — per-source heartbeat registry (`data/signal_health.json`),
  status ok/stale/error, escalates >4h-dark sources to coordinator queue.
- `trade_decider.py` — LLM cache already optimized (KAIZEN-015: 1h TTL + catalysts
  as own cache block). `CLAUDE_INVOCATION_MODE` default "disabled" → no per-cycle
  Sonnet cost. **No remaining LLM waste found.**

---

### APPLIED FIX 1 — FIRMS: cache `detect_anomalies()` (commit b93127b)

**Problem:** `FIRMSMonitor.detect_anomalies()` downloads the multi-MB
`MODIS_C6_1_Global_7d.csv` on every call. `get_signal_block` wrapped it in a 3600s
cache, but `MacroSentinel.run_scan()` (line 692) called it **raw** — a full global
CSV download every scan cycle on that path.

**Fix:** Moved the 3600s cache *inside* `detect_anomalies()` so both callers share
it. Only successful downloads are cached (a dark feed never writes an empty
"all-clear"). Simplified the now-redundant `get_signal_block._run_firms` wrapper
to delegate (single source of truth).

**Before:** 1 multi-MB CSV download per `run_scan` cycle (uncached path).
**After:** 1 download per 3600s, shared across `run_scan` + `get_signal_block`.

**Verified:** syntax OK; `test_macro_scorer` + `test_firms_strategic_xref` green;
functional test — 2 calls → 1 network fetch, cached result reconstructs identical
`MacroEvent` list.

---

### APPLIED FIX 2 — ADS-B: dedup `adsb.lol/v2/mil` to one shared fetch (commit 969570a)

**Problem:** Three consumers each issued their own GET to `adsb.lol/v2/mil` every
scan, pulling the identical payload up to **3×/cycle**:
`fetch_adsb_anomalies` (842), `fetch_gps_jamming` (935),
`fetch_military_departure_surges` (1083).

**Fix:** Added `_fetch_adsb_mil_raw()` — one cached raw fetch (300s TTL) shared by
all three. A double-checked `threading.Lock` collapses the concurrent
`get_signal_block` ThreadPoolExecutor callers to a single GET and prevents
concurrent (non-atomic) cache writes. Only successful responses cached (dark feed
never reads as "zero military aircraft"). OpenSky cross-check and all downstream
processing unchanged.

**Before:** up to 3 GETs to `adsb.lol/v2/mil` per scan cycle.
**After:** 1 GET per 300s window, shared across all three consumers.

**Verified:** syntax OK; functional test — 2 consumers → 1 `/v2/mil` fetch,
OpenSky cross-check intact, anomalies/jamming computed correctly from shared
payload.

---

### Regression validation
`pytest` across all 10 macro_sentinel-touching test files:
**127 passed, 28 skipped, 0 failures.**

**OOS Sharpe / backtester:** Not re-run, by reasoning — both fixes are pure
caching/dedup that return byte-identical data given the same upstream feed
(verified functionally). `macro_sentinel` is a live-only overlay; `backtester.py`
runs on historical Stooq price data and does not exercise these code paths. OOS
Sharpe is therefore unaffected by construction.

---

## Estimated per-scan external-call reduction (applied)

| Source | Before / scan | After / scan | Notes |
|---|---|---|---|
| FIRMS MODIS 7d CSV (run_scan path) | 1 (multi-MB) | ~0 (1 / 3600s) | shared 3600s cache |
| adsb.lol/v2/mil | up to 3 | 1 (1 / 300s) | shared raw fetch |

---

## Deferred — verified opportunities NOT applied (rationale below)

These are real and ground-truthed, but fall **outside the self-apply lane** (live
order-adjacent / broker-shared / coordinator-gated). Queued to coordinator with
ready-to-apply designs — see `agents/agent_coordinator_log.md` (2026-06-14 API-opt).

1. **Alpaca `broker.get_positions()` called 7+× per scan cycle** in
   `swing_trading_bot_v2.py` (2498, 2577, 2770, 3760, 909, 1094, scalp 635, …).
   Highest call-volume win. A broker-level cache (~3s TTL + post-order-placement
   invalidation) collapses it to ~1/cycle. **Gated:** live order-adjacent path
   with a history of duplicate-entry / missed-exit bugs (see memory:
   open_positions_not_restored, duplicate_entry). Needs coordinator sign-off +
   a dedicated test before deploy.

2. **OANDA `/v3/candles` — no cache** (`forex_bot.py:543`). 260 daily bars fetched
   every 15-min scan for ~9 instruments; daily bars only change at UTC midnight.
   Per-day cache → ~98% reduction. **Gated:** forex_bot is broker-shared with the
   order path (memory: forex_bot_oanda_401_no_reconnect, C-049).

3. **OANDA `/v3/pricing` — per-instrument, no batch** (`forex_bot.py:755`).
   `/v3/pricing?instruments=...` supports one batched call. **Gated:** same as #2.

4. **Reddit triple-fetch** — `RedditMonitor.scan_for_events`,
   `reddit_signal`, `reddit_macro_themes` fetch overlapping subreddits on
   independent TTLs. In-lane (caching/dedup) but spans several files; needs its
   own ground-truth pass on the exact subreddit overlap. Follow-up candidate.

5. **Google Trends 400 = false all-clear** (`fetch_google_trends`). Health/parser
   fix (distinguish "API down" from "no interest"), not a call reduction; already
   tracked (memory: google_trends_dead_400, edgar Task 2).
