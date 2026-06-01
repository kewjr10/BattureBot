# BattureBot Security & Code Audit — 2026-05-28

**Scope:** Files changed/added on 2026-05-28:
- Modified: `swing_trading_bot_v2.py`, `trade_decider.py`, `options_broker.py`, `hype_detector.py`
- New: `overnight_agent.py`, `reddit_scanner.py`

**Auditor:** Cowork session (Claude Sonnet 4.6)
**Hard rules confirmed:** config.py untouched · no orders placed/cancelled · watchlist.json untouched

---

## CRITICAL

### C-1 · `trade_decider.py:301` — Invalid model string for high-conviction Opus calls

**File:** `trade_decider.py`  
**Line:** 301  
**Description:** `MODEL_HIGH_CONVICTION = "claude-opus-4-8"` is not a valid Anthropic model ID. Valid as of 2026-05-28 is `claude-opus-4-6`. Any call reaching the Opus path (score ≥ 9.0, `high_conviction=True`) would raise an Anthropic API error caught by the outer `try/except` in `decide_batch()`, silently returning `[]` — meaning top-tier macro analysis never runs on the highest-conviction setups.

**Previous history:** Prior session changed `claude-opus-4-7` → `claude-opus-4-8`; both are invalid. The correct string was available as `claude-opus-4-6` throughout.

**Fix applied:** Changed to `"claude-opus-4-6"`.

**Verification:** `python3 -m py_compile trade_decider.py` → COMPILE OK. Grep confirms `MODEL_HIGH_CONVICTION = "claude-opus-4-6"` at line 301.

---

## HIGH

_No HIGH findings._

---

## MEDIUM

### M-1 · `reddit_scanner.py:102` — Dead code: `resp.status == 429` inside `urlopen` context manager

**File:** `reddit_scanner.py`  
**Line:** 102 (prior to fix)  
**Description:** `urllib.request.urlopen` raises `urllib.error.HTTPError` for all 4xx/5xx responses — the context manager body is only entered on HTTP 200. The `if resp.status == 429:` check inside the `with urlopen(...)` block can therefore never fire; 429 responses are caught exclusively by the `except urllib.error.HTTPError` clause below (which already handles 429 correctly at line 111). The dead branch creates a misleading audit trail suggesting 429 handling happens before the read.

**Fix applied:** Removed the dead `if resp.status == 429: return []` block. The existing `except urllib.error.HTTPError` clause at the bottom still correctly logs and returns `[]` on 429.

**Verification:** Grep confirms zero matches for `resp.status == 429` after fix.

---

### M-2 · `swing_trading_bot_v2.py` — Stale docstring in `TradeCalculator.calculate()`

**File:** `swing_trading_bot_v2.py`  
**Line:** 850 (docstring), 110 (dataclass comment)  
**Description:** After today's target changes (`PARTIAL_TARGET 0.06→0.05`, `FULL_TARGET 0.12→0.15`), the docstring still says *"Targets are fixed %: 6% partial, 12% full"* and the `take_profit_partial` field comment says *"6% target"*. Misleading to future readers and reviewers.

**Fix applied:**
- Docstring updated to reference `PARTIAL_TARGET` and `FULL_TARGET` constants by name (not hardcoded %).
- `take_profit_partial` dataclass comment updated to *"PARTIAL_TARGET — exit half here"*.

**Verification:** Grep confirms both old literal strings are absent.

---

### M-3 · `swing_trading_bot_v2.py:857` — Entry stop uses hardcoded 1.5x ATR; compliance fallback uses `ATR_MULT_STOP = 2.0`

**File:** `swing_trading_bot_v2.py`  
**Lines:** 857, 1948  
**Description:** `TradeCalculator.calculate()` hardcodes `stop_dist = 1.5 * atr` (not `ATR_MULT_STOP`). The compliance scan fallback at line 1948 uses `ATR_MULT_STOP = 2.0`. This means: if a bracket stop disappears and the compliance scanner recreates it, the replacement stop is placed at 2.0× ATR instead of the original 1.5× ATR — 33% wider. For a position with ATR $6.50, entry stop was at $9.75 away but compliance replacement would be $13.00 away.

**Documented in prior session** as an acceptable gap ("closes the gap between 1.5× entry and 3.0× compliance fallback"). No auto-fix applied today per prior coordinator sign-off. **Recommend** eventually normalising `TradeCalculator` to use `ATR_MULT_STOP` directly, or introducing a separate `ATR_MULT_STOP_ENTRY = 1.5` constant for clarity.

**No fix applied.** Flag for next kaizen pass.

---

### M-4 · Missing `requirements.txt`

**Description:** The project has no `requirements.txt` (or `pyproject.toml`). Dependencies relied on by new/modified files include: `anthropic`, `yfinance`, `alpaca-py`, `schedule`, `pandas`, `numpy`, `requests`. Without a pinned deps file, a fresh `pip install` would pull unpinned latest versions, risking silent breakage on API changes (e.g. `alpaca-py` v0.8 → v0.9 changed `OrderRequest` imports).

**Recommendation:** Add a `requirements.txt` with pinned versions. The audit found no unpinned issues today, but this is a latent risk for the next dependency update.

---

## LOW / Informational

### L-1 · `overnight_agent.py:716` — Duplicate `import argparse`

**Fix applied:** Removed the redundant `import argparse` from inside the `if __name__ == "__main__":` block. The module-level import at line 27 is sufficient.

---

### L-2 · `swing_trading_bot_v2.py` — Module-level docstring targets still reference old percentages

**Line:** 7  
**Description:** The top-of-file docstring says *"ATR-based stops (3-5%) and targets (6-10%, partial exit at 6%)"*. These were accurate for the old constants (PARTIAL_TARGET=0.06, FULL_TARGET=0.12) but are now stale. Low impact since it's a header comment only.

**Recommendation:** Update to *(5%–15%, partial exit at 5%)* during next documentation pass.

---

### L-3 · `overnight_agent.py` — Bluesky `_BLUESKY_FINANCE_HANDLES` includes non-`.bsky.social` handles

**Lines:** 67–72  
**Description:** The seed list includes `"wsj.com"`, `"ft.com"`, `"bloomberg.bsky.social"`. AT Protocol `app.bsky.graph.getFollows` expects a DID or a valid Bluesky handle (must contain a dot). `wsj.com` and `ft.com` are plausible Bluesky handles (AT Protocol allows any domain handle), but they may not exist. `_get_account_follows()` already degrades gracefully to `[]` on any error. No crash risk, but if these handles are invalid the follow-graph discovery step silently skips them.

**Recommendation:** Verify each seed handle is resolvable on Bluesky before the first overnight run; remove any that return 404.

---

### L-4 · `reddit_scanner.py` — In-process cache resets on bot restart

**Description:** `_CACHE` is a module-level dict with 30-minute TTL. It does not persist across restarts. On a bot restart, reddit_scanner will re-query all tickers regardless of how recently they were fetched. Not a security issue; just a rate-limit courtesy concern if the bot is restarted mid-session.

**Recommendation:** Acceptable as-is. If Reddit rate-limiting becomes an issue, add a lightweight file-based cache (similar to hype_detector's JSON cache).

---

## CLEAN — Items checked and found OK

| # | Area | Files | Finding |
|---|------|-------|---------|
| 1 | **Hardcoded credentials** | `overnight_agent.py`, `reddit_scanner.py`, `options_broker.py`, `hype_detector.py`, `trade_decider.py` | No hardcoded API keys, secrets, or passwords in any new/modified file. All credentials read from `config.py` imports. |
| 2 | **evaluate_entry interface contract** | `swing_trading_bot_v2.py` → `trade_decider.py` | Call site passes `candidate`, `watchlist_entry`, `technical_score`, `planned_shares`, `current_price`, `reddit_result`, `place_hedge` — all match function signature exactly. Return keys `gate_passed`, `planned_shares`, `reason` accessed correctly. ✓ |
| 3 | **assess_hype_risk interface contract** | `trade_decider.py` → `hype_detector.py` | Called as `assess_hype_risk(symbol, float, reddit_result=dict)`. Signature matches. Return keys `hedge_required`, `recommended_put_strike_pct` accessed with correct defaults. ✓ |
| 4 | **place_protective_put interface contract** | `trade_decider.py` → `options_broker.py` | Called as `place_protective_put(symbol, planned_shares, float(current_price), strike_pct=float(...))`. Module-level shim and class method both accept this signature. Return key `hedge_placed` correct. ✓ |
| 5 | **reddit_result dict shape** | `reddit_scanner.py` → `hype_detector.py` | `fetch_reddit_signals()` returns `weighted_mention_count` and `mention_24h` keys that `assess_hype_risk()` reads. Shape contract confirmed. ✓ |
| 6 | **bluesky_reader.search_posts signature** | `overnight_agent.py` → `bluesky_reader.py` | `overnight_agent` calls `search_posts(sym, limit=10, ttl_seconds=3600)`. `bluesky_reader.search_posts(query, limit=25, ttl_seconds=1800)` — positional `query` maps to `sym`, kwargs match. ✓ |
| 7 | **Alpaca API error handling** | `options_broker.py` | `place_protective_put` and `place_options_order` both catch all exceptions and return `{hedge_placed: False, ...}`. Never raises. ✓ |
| 8 | **Claude API error handling** | `trade_decider.py` | `_call_claude` propagates; `decide_batch` catches all exceptions and returns `[]`. Live bot continues without macro filter on API failure. ✓ |
| 9 | **Reddit API error handling** | `reddit_scanner.py` | `_fetch_subreddit` catches `HTTPError` and generic `Exception`, returns `[]`. `fetch_reddit_signals` doesn't propagate. Caller in `swing_trading_bot_v2.py` wraps in try/except falling back to `None`. ✓ |
| 10 | **Bluesky API error handling** | `overnight_agent.py` | `_bsky_api_get` catches all exceptions, returns `None`. All callers check for `None`. ✓ |
| 11 | **Subprocess / shell injection** | All new/modified files | No `subprocess`, `os.system`, or `shell=True` anywhere. ✓ |
| 12 | **Path traversal (file write paths)** | `overnight_agent.py` | `_CREDIBILITY_DB_PATH` and `_NIGHT_QUEUE_PATH` are constructed via `os.path.join(_REPO_ROOT, ...)` with fixed components. Bluesky handles are stored as JSON keys and written to markdown as `` `{handle}` `` — not used as file path components. No traversal risk. ✓ |
| 13 | **Input validation (Reddit JSON response)** | `reddit_scanner.py` | `data.get("data", {}).get("children", [])` is defensive. Post fields accessed with `.get(key, default)` throughout. `int(p.get("ups", 0) or 0)` guards against None. All post processing inside the for-loop; individual post errors propagate to fetch level where `_empty_result` fallback applies. ✓ |
| 14 | **Input validation (Bluesky JSON response)** | `overnight_agent.py` | All API response fields accessed via `.get()` with defaults. `isinstance(f, dict)` guard on follows list. ✓ |
| 15 | **BROKER_MODE live guard on protective puts** | `options_broker.py:316` | `place_protective_put` explicitly returns `{status: "blocked", hedge_placed: False}` when `BROKER_MODE == "LIVE"`. Options execution is paper-only. ✓ |
| 16 | **ATR_MULT_STOP usage** | `swing_trading_bot_v2.py` | `ATR_MULT_STOP = 2.0` used in compliance scan fallback (line 1948) and referenced in calibration report (line 2775). Entry stop uses hardcoded 1.5× (documented in M-3 above as accepted gap). ✓ |
| 17 | **PARTIAL_TARGET / FULL_TARGET usage** | `swing_trading_bot_v2.py` | Both constants (0.05, 0.15) consumed only via `PARTIAL_TARGET` and `FULL_TARGET` references in `TradeCalculator.calculate()`. No stale hardcoded 0.06 / 0.12 anywhere in the signal / sizing path. ✓ |
| 18 | **BE trail trigger 0.02** | `swing_trading_bot_v2.py` | Both BUY and SELL BE trail triggers use `pct_gain >= 0.02` (confirmed by prior-session grep). No 0.03 remnants in any trigger path. ✓ |
| 19 | **30-min stop-tightening hook wired** | `swing_trading_bot_v2.py:2486–2516` | Guard fires at `now_ts - last_upd >= 1800.0`, updates `tracked.stop_loss`, calls `self._update_stop_order(tracked, symbol)`, reverts on exception. Fully implemented (not a placeholder). ✓ |
| 20 | **No Twitter/X references** | `reddit_scanner.py`, `overnight_agent.py` | Zero matches for Twitter, X.com, or tweet anywhere in new files. Platform boundary respected. ✓ |
| 21 | **Rate limiting** | `reddit_scanner.py` | `_RATE_LIMIT_DELAY = 2.0s` between subreddit requests + 1.0s between symbols in `trend_scan()`. ✓ |
| 22 | **Rate limiting** | `overnight_agent.py` | `time.sleep(0.5)` between Bluesky API calls. 15-minute research cycle tick. ✓ |
| 23 | **Circular imports** | All files | `trade_decider` imports `hype_detector` and `options_broker` lazily inside `evaluate_entry()` (`import hype_detector`, `import options_broker`). No circular dependency risk. ✓ |
| 24 | **hype_detector dead-branch cleanup** | `hype_detector.py` | Prior session removed the dead `if confidence == "high" and not fundamentals: confidence = "low"` branch (provably unreachable). Confirmed absent. ✓ |

---

## API Surface Summary

| API | Credential source | Rate limit handler | Injection risk |
|-----|------------------|-------------------|----------------|
| Schwab (market data + orders) | `config.py` | None explicit; errors caught | None — no user-controlled input in URLs |
| Anthropic Claude | `config.py` | None explicit; outer try/except degrades to `[]` | None |
| Alpaca (paper options) | `config.py` | None explicit; errors caught | None |
| Reddit public JSON | No auth required | `_RATE_LIMIT_DELAY = 2.0s`; HTTPError caught | None — symbol URL-encoded via `urllib.parse.urlencode` |
| Bluesky AT Protocol (public) | No auth required | `time.sleep(0.5)` between calls | None — handle URL-encoded via `urllib.parse.urlencode` |
| yfinance | No auth | None; errors caught per-call | None |
| FRED / EIA / ACLED / Cloudflare / AIS | `config.py` | None explicit (macro_sentinel handles) | Not in scope of today's modified files |

---

## Summary Table

| Severity | Count | Fixed |
|----------|-------|-------|
| CRITICAL | 1 (C-1: invalid model string) | ✅ Fixed |
| HIGH | 0 | — |
| MEDIUM | 4 (M-1 through M-4) | M-1 fixed; M-2 fixed; M-3 accepted; M-4 informational |
| LOW | 4 (L-1 through L-4) | L-1 fixed; L-2/L-3/L-4 informational |
| CLEAN | 24 items | — |

**All CRITICAL and HIGH findings resolved. No open blockers for tomorrow's market open.**
