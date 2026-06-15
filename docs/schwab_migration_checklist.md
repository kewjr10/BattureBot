# Schwab Live Migration Checklist

**Status:** IN_PROGRESS — broker abstraction complete, awaiting paper validation.
**Author:** code session (documentation task), 2026-05-31. Updated 2026-06-15.
**Owner:** coordinator (sign-off required on every config/live-order change per CLAUDE.md hard rules).

## Purpose & framing

Migrate BattureBot from **Alpaca paper (~$100K simulated)** to **Schwab live (~$5K real)**.

The target account is **5% of the paper account's size**, so every position is **~20× smaller in absolute dollars** while the percentage-based risk rules stay identical. Two consequences dominate this entire document:

1. **Real money, thin margin for error.** A bug that was a rounding annoyance on a $100K paper book can be a blocked hedge, a stranded option, or an un-stopped loss on a $5K real book.
2. **Round-lot / minimum-size floors bite hard at $5K.** Logic that silently rounds to 100-share lots or assumes ≥100 shares for an option contract can zero out positions that were fine at $100K.

**This migration is gated** on several weeks of clean paper execution (see §5). Do **not** flip any switch in §1 until §5 passes.

> ✅ **2026-06-15 UPDATE:** `SchwabBroker` now has full method parity with `AlpacaBroker` — all equity order types (bracket, OCO, stop, limit, trailing stop), options (chains lookup + order placement), futures (market/limit/stop/bracket), and the `wait_for_qty_available` poll. The original §2.1 blocker (missing ~10 methods) is **RESOLVED**. Remaining blockers: sizing at $5K (§3), fill confirmation (§4), and the testing gate (§5).

---

## Schwab API Reference (researched 2026-06-15)

### Authentication — OAuth 2.0
- **Developer Portal:** https://developer.schwab.com — register app, get Client ID + Secret
- **Flow:** Authorization Code Grant → access token (30-min TTL) + refresh token (7-day TTL)
- **Auto-refresh:** `schwab_auth.py` handles token refresh transparently; bot only calls `get_access_token()`
- **7-day re-auth:** If the bot is offline >7 days, run `python schwab_auth.py` manually to re-authenticate via browser
- **Credentials:** Basic Auth header (base64 `client_id:client_secret`) on token endpoint

### Endpoints
- **Trader API:** `https://api.schwabapi.com/trader/v1` (accounts, orders, positions)
- **Market Data:** `https://api.schwabapi.com/marketdata/v1` (quotes, chains, price history)
- **Streaming:** WebSocket via schwab-py `StreamClient` (Level 1/2 quotes, OHLCV charts, account activity)

### Rate Limits
- **120 requests/minute** (2/sec) across all REST endpoints. HTTP 429 on exceed.
- **Streaming:** No documented rate limit on WebSocket — subscribe once, data flows continuously
- **Bot impact:** Current 5-min scan cycle makes ~15-20 calls/cycle — well within limits. Add 1s backoff on 429.

### Order Types Supported
| Order Type | Schwab Name | Supported |
|------------|-------------|-----------|
| Market | `MARKET` | ✅ |
| Limit | `LIMIT` | ✅ |
| Stop | `STOP` | ✅ |
| Stop-Limit | `STOP_LIMIT` | ✅ |
| Trailing Stop | `TRAILING_STOP` | ✅ (percent or dollar offset) |
| Trailing Stop-Limit | `TRAILING_STOP_LIMIT` | ✅ |
| Market-on-Close | `MARKET_ON_CLOSE` | ✅ |
| Bracket (TRIGGER+OCO) | `orderStrategyType: TRIGGER` + child `OCO` | ✅ |
| OCO | `orderStrategyType: OCO` | ✅ |

### Futures Trading
- **API support:** Same REST endpoint, `assetType: "FUTURE"` in `orderLegCollection`
- **Symbol format:** Slash-prefixed with month code + 2-digit year: `/GCQ26`, `/ESU26`, `/CLN26`, `/6JU26`, `/6SU26`
- **Month codes:** F=Jan G=Feb H=Mar J=Apr K=May M=Jun N=Jul Q=Aug U=Sep V=Oct X=Nov Z=Dec
- **Streaming:** Level 1 futures quotes + minute OHLCV charts via WebSocket
- **Price history:** NOT available for futures via REST (equities/ETFs only). Use streaming for real-time.
- **Prerequisite:** Separate futures trading application on the Schwab account (distinct from equities approval)
- **Margin note at $5K:** Full-size /GC (~$11K), /CL (~$8K), /ES (~$15K) exceed entire account. Use micros: /MGC (~$1.1K), /MES (~$1.5K), /MNQ (~$1.7K)

### Streaming Quotes (WebSocket)
- **Library:** `schwab-py` `StreamClient` wraps the WebSocket API
- **Data types:** Level 1 quotes (equities, options, futures, forex), Level 2 order book (NYSE, NASDAQ, options), OHLCV charts (equity + futures minute bars), account activity (fills, updates)
- **Connection:** Authenticate via `StreamClient.login()`, register handlers, subscribe per-symbol
- **Current bot status:** NOT using streaming — polling only. Streaming is a future optimization for real-time trailing stops.

### Paper Trading
- **Schwab has no paper REST API.** The `SCHWAB_PAPER_ACCOUNT_HASH` config routes to a thinkorswim paperMoney account, but API behavior is identical to live (same endpoints, same fills).
- **Testing strategy:** Use thinkorswim paperMoney for UI-level order verification; use Alpaca paper for automated paper execution; use Schwab paper hash for API integration testing.

### Pricing
| Product | Cost |
|---------|------|
| Equities | $0 commission |
| Options | $0.65/contract |
| Futures | $2.25/contract |

---

## Section 1 — Config changes (`config.py`)

`config.py` carries a header warning never to regenerate it (credentials live there). All edits below are **in-place value changes**, and per the CLAUDE.md hard rule, **config.py changes require coordinator sign-off**.

### 1.1 Keys that change

| Key | Current (paper) | Target (live) | Notes |
|-----|-----------------|---------------|-------|
| `BROKER_MODE` | `"PAPER"` | `"LIVE"` | Selects `SchwabBroker` in `broker.get_broker()` (`broker.py:545`). |
| `TRADING_MODE` | `"PAPER"` | `"LIVE"` | **Second, independent gate.** `SchwabBroker.__init__` raises `RuntimeError` unless `TRADING_MODE == "LIVE"` (`broker.py:416`). **Both** `BROKER_MODE` and `TRADING_MODE` must be `"LIVE"`. |
| `EXPECTED_ACCOUNT_SUFFIX` | `""` (check skipped) | last 4 digits of the live Schwab account | Safety guard at `broker.py:427–435`: if set, `SchwabBroker` fetches the account number and **aborts** unless it ends with this suffix. **Set this** — it is the wrong-account tripwire and is currently disabled. |
| `DRY_RUN` | `True` | `False` | Legacy flag (`config.py:73`). `broker.py` supersedes it, but flip it for consistency and grep-safety; audit any remaining readers before trusting it. |

### 1.2 Keys already present — verify, don't add

These Schwab credentials already exist in `config.py:10–14` and are consumed by `SchwabBroker`, `SchwabAPI`, and `SchwabTokenManager`:

- `SCHWAB_CLIENT_ID`, `SCHWAB_CLIENT_SECRET` — OAuth app credentials.
- `SCHWAB_ACCOUNT_ID` — used directly in trader URLs (`broker.py:425`, `swing_trading_bot_v2.py`). **Confirm this is the real live account hash, not a sandbox value.**
- `SCHWAB_REDIRECT_URI` = `"https://127.0.0.1"` — must match the redirect registered in the Schwab developer portal for `schwab_auth.py` to complete the OAuth flow.

**Action:** Before go-live, run `python schwab_auth.py` to mint a fresh token, then confirm `SchwabBroker` can read the account (`get_account`, `get_positions`) against the **real** account. The Alpaca keys (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`) stay in the file — they are still used by `options_broker.py` (see §2.3) and should not be deleted during migration.

### 1.3 Hard-coded paper URLs in the codebase

These are **not** controlled by `BROKER_MODE` and must be audited:

| File:line | Constant | Issue |
|-----------|----------|-------|
| `broker.py:77` | `AlpacaBroker.BASE_URL = "https://paper-api.alpaca.markets"` | Hard-coded to **paper**. In LIVE we stop using `AlpacaBroker` for equities, so this is inert for the SWING path — **but** confirm nothing instantiates `AlpacaBroker` directly in LIVE. |
| `options_broker.py:22–23` | `_PAPER_BASE_URL` / `_LIVE_BASE_URL` | `_get_trading_client()` (`options_broker.py:28–36`) switches on `BROKER_MODE != "LIVE"`. **In LIVE this routes options to the Alpaca _live_ endpoint with Alpaca keys — i.e. a different broker than Schwab.** See §2.3; this is a decision point, not just a URL swap. |
| `broker.py:413`, `swing_trading_bot_v2.py:1038–1039` | Schwab `TRADER_URL` / `MARKET_URL` = `api.schwabapi.com/...` | Already the live Schwab production hosts (Schwab has no separate paper REST endpoint). Correct for live; **note there is no Schwab "paper" URL to fall back to** — Schwab paper trading is thinkorswim-UI only, not API-accessible. |

**Grep gate before go-live:** `rg -n "paper-api|paper=|PAPER" *.py` and confirm every remaining hit is either dead code, the `AlpacaBroker`/`SimBroker` paths we no longer use, or explicitly intended.

---

## Section 2 — Broker implementation (`broker.py`, `options_broker.py`)

### 2.1 `SchwabBroker` method parity — ✅ RESOLVED (2026-06-15)

`SchwabBroker` (`broker.py`) now implements the full broker interface:

| Method | Status | Notes |
|--------|--------|-------|
| `place_order` (market) | ✅ Implemented | |
| `place_bracket_order` (TRIGGER+OCO) | ✅ Implemented | Entry + child OCO (stop + TP) |
| `place_limit_order` | ✅ Implemented | |
| `place_stop_order` | ✅ Implemented | |
| `place_trailing_stop_order` | ✅ NEW | Percent or dollar offset |
| `submit_oco_order` | ✅ NEW | Returns `{id, stop_leg_id, limit_id, status}` |
| `submit_stop_order` | ✅ Implemented | Alias for `place_stop_order` |
| `cancel_order` / `cancel_order_by_id` | ✅ Implemented | |
| `cancel_all` | ✅ Implemented | Iterates open orders (no Schwab bulk cancel) |
| `get_account` | ✅ Implemented | Returns `{equity, cash, buying_power}` |
| `get_positions` | ✅ Implemented | Normalised `{symbol, qty, side, unrealized_pl, avg_entry_price, asset_type}` |
| `get_open_orders` | ✅ Implemented | |
| `get_filled_orders` | ✅ Implemented | Last 7 days |
| `wait_for_qty_available` | ✅ NEW | Polls open orders for symbol (Schwab has no qty_available field) |
| `close_position` | ✅ Implemented | |
| `get_quote` / `get_quotes` | ✅ Implemented | |
| `get_candles` | ✅ Implemented | |
| `get_option_contracts` | ✅ NEW | Via Schwab `/chains` endpoint |
| `submit_options_order` | ✅ NEW | BUY_TO_OPEN/SELL_TO_CLOSE mapping |
| `place_futures_order` | ✅ NEW | Market/limit/stop/stop-limit |
| `place_futures_bracket_order` | ✅ NEW | TRIGGER + child OCO for futures |

**Return-shape contract:** every method returns the **same dict keys** `AlpacaBroker` returns. The bot reads these keys positionally.

**Remaining validation needed:**
- [ ] Test all new methods against Schwab paperMoney via thinkorswim
- [ ] Verify OCO child-order ID extraction (Schwab returns parent ID; child leg IDs may need a follow-up GET)
- [ ] Verify options OCC symbol format compatibility between Alpaca format and Schwab format
- [ ] Verify `get_option_contracts` chain parsing handles all expiry date formats Schwab returns

### 2.2 Futures support (GC, CL, ES, 6J, 6S) — ✅ STUBS BUILT (2026-06-15)

**`SchwabBroker` now has `place_futures_order` and `place_futures_bracket_order`** with proper `assetType: "FUTURE"` legs and `FUTURES_MULTIPLIERS` reference table. The `futures_layer.py` ETF-proxy path remains the primary live path at $5K; real futures orders route through the new methods when the account is futures-enabled and equity supports the margin.

**Schwab futures API findings (2026-06-15 research):**
- Same REST endpoint as equities (`/trader/v1/accounts/{hash}/orders`), different `assetType: "FUTURE"`
- Symbol format: slash-prefix + root + month code + 2-digit year (e.g. `/GCQ26`, `/MESU26`, `/6JU26`)
- Streaming Level 1 quotes + minute OHLCV charts available via WebSocket for futures
- **No REST price history** for futures (equities/ETFs only) — must use streaming or external data for intraday
- Futures trading requires a **separate account application** from equities
- Schwab pricing: **$2.25/contract** for futures

**Margin reality at $5K:**

| Contract | Multiplier | Approx. Margin | Viable at $5K? |
|----------|-----------|----------------|----------------|
| /GC (gold) | 100 | ~$11,000 | ❌ |
| /CL (crude) | 1,000 | ~$8,000 | ❌ |
| /ES (S&P E-mini) | 50 | ~$15,000 | ❌ |
| /6J (yen) | 12.5M | ~$3,500 | ⚠️ marginal |
| /6S (Swiss franc) | 125K | ~$3,200 | ⚠️ marginal |
| /MGC (micro gold) | 10 | ~$1,100 | ✅ |
| /MES (micro S&P) | 5 | ~$1,500 | ✅ |
| /MNQ (micro Nasdaq) | 2 | ~$1,700 | ✅ |
| /MCL (micro crude) | 100 | ~$800 | ✅ |

**Recommendation:** Keep the ETF-proxy layer (`SSO/USO/GLD/...`) as the live futures expression at $5K. Gate real futures behind a later, larger account. When the account grows, the `place_futures_order` path is ready — just wire `futures_layer.py` to call it instead of `broker.place_order` for ETF proxies.

**Geopolitical-shock expression** — today a geo/safe-haven shock routes to `GLD` ETF. Once real futures are live, the same signal routes to `/GC`/`/MGC` directly. This capability is **unlocked by Schwab** (Alpaca has no futures at all).

### 2.3 The `live_mode_blocked` guard in `options_broker.py`

`AlpacaOptionsBroker.place_protective_put` (`options_broker.py:295–435`) has a **hard guard** at `:316–322`:

```python
if BROKER_MODE == "LIVE":
    return {... "status": "blocked", "hedge_placed": False, "error": "live_mode_blocked"}
```

So **as soon as `BROKER_MODE="LIVE"`, every protective-put hedge silently returns `hedge_placed=False`.** The hype-detector downside hedge stops working in live exactly when real money makes it most valuable.

Compounding this, `_get_trading_client()` (`options_broker.py:28–36`) uses `paper=(BROKER_MODE != "LIVE")` — in LIVE it tries to reach **Alpaca's live options endpoint with the Alpaca keys**, i.e. it would attempt to trade options at **Alpaca, not Schwab**. That is almost certainly not intended for a Schwab migration.

**2026-06-15 UPDATE:** Option (A) is now **partially implemented** — `SchwabBroker` has both `get_option_contracts` (via `/chains` endpoint) and `submit_options_order` (with proper BUY_TO_OPEN/SELL_TO_CLOSE mapping). The `hasattr` guards in the bot will now find these methods and attempt to use them.

**Remaining work (coordinator decision still required):**
- [ ] Remove the `live_mode_blocked` guard in `options_broker.py:316-322` (or route hedge logic through `SchwabBroker` instead of `AlpacaOptionsBroker` when BROKER_MODE=LIVE)
- [ ] Verify Schwab options-trading entitlement is approved on the account
- [ ] Verify OCC symbol format compatibility (Schwab chain returns its own format; confirm it matches what `submit_options_order` expects)
- [ ] Test the worthless-option sweep ($0.01 close) actually works on Schwab

---

## Section 3 — Position sizing ($100K paper → $5K live, 20× smaller)

**Good news:** the core sizing math is **percentage-based**, so it scales automatically. `TradeCalculator.calculate` (`swing_trading_bot_v2.py:1723–1745`) sizes by `shares = int(equity * risk_pct / risk_per_share)`, with `risk_pct` 1.0–2.5% by score. No dollar constant to change there.

**The risk is in the floors, rounding, and minimum-lot logic, which behave very differently at $5K.**

### 3.1 Verify equity is synced from the real account, not a default

- `SwingTradingBot.__init__` sets `self.equity = capital_per_trade` with `capital_per_trade` **defaulting to `750.0`** (`swing_trading_bot_v2.py:1779, 1788`), and `CAPITAL_PER_TRADE = 750.0` (`:1770`). The broker is then created with `starting_equity=self.equity`.
- **Confirm the live bot overwrites `self.equity` from `SchwabBroker.get_account()["equity"]` at startup and on each cycle**, so sizing uses the real ~$5K, not the 750 default or a stale value. If equity is not re-synced, every percentage calc is wrong. **This is the highest-priority sizing check.**

### 3.2 Hunt for hard-coded dollar amounts

Confirmed `$`-denominated constants found (audit each for live correctness):

| File:line | Constant | Concern at $5K |
|-----------|----------|----------------|
| `swing_trading_bot_v2.py:1770, 1779, 1788` | `CAPITAL_PER_TRADE = 750.0` / `capital_per_trade=750.0` | Default seed equity. Must be overridden by live account balance (§3.1). |
| `broker.py:46, 545` | `starting_equity=10_000.0` | Default only; harmless **if** equity is re-synced from the account. |
| `concentration_guard.py:51` | `DEFAULT_EQUITY_FALLBACK = 100_000.0` | **Fallback equity if real equity can't be read = $100K.** At $5K this would massively over-size if the fallback ever triggers. **Change to ~5,000 or make it fail-closed (block trading) rather than assume $100K.** |
| `backtester.py:131–132` | `SCENARIOS=[1_000,10_000,25_000,100_000]`, milestones | Backtest-only; not live. Leave as-is. |
| `backtester.py:97–98`, `:508–509` | `HOLD_ALLOC=0.30`, `MOON_ALLOC=0.20`, equity-tiered sizing | Percentage-based; fine. Note the `equity < 10_000 → 0.10` tier (`:508`) means at $5K the SWING dynamic allocation uses the smallest (10%) tier — confirm that's intended live. |

**Grep gate:** `rg -n "[^_0-9](750|1000|5000|10000|100000|100_000|10_000)" *.py` and classify every hit as backtest-only, a safe default, or a live bug.

### 3.3 Minimum-viable position size at $5K (the round-lot trap)

These floors can **zero out** otherwise-valid trades at $5K:

- **20% notional cap + round-to-100 hedge path** (`swing_trading_bot_v2.py:2341–2365`): when an unrounded position's notional exceeds `equity * 0.20`, the bot rounds the position **down to the nearest 100 shares**, and **skips entirely if the rounded qty `< 100`** (`:2345–2352`). At $5K, `equity*0.20 = $1,000`. Any name where the position would exceed $1,000 notional triggers this path, and 100 shares of almost anything is **>> $1,000** → the trade is **skipped**. **This logic was tuned for a $100K book and will reject most "large" signals at $5K.** Needs a small-account branch (e.g. round to 1-share granularity below some equity threshold, or lower the 100-share floor).
- **`notional_cap_shares = int((equity * 0.20) / entry)`** (`:1969`): at $5K and a $200 stock this is **1 share**. Sizing will frequently floor to 1–5 shares. Confirm 1-share positions are acceptable (they are tradable at Schwab; just verify fees/odd-lot handling).
- **HOLD layer:** `hold_qty = max(1, int((equity*HOLD_ALLOC)/hold_price))` (`:2594`) — fine, floors to 1 share.
- **Options multiples:** an option is **100 shares of deliverable per contract**, minimum **1 contract**. Protective put needs **≥100 underlying shares** to be 1 contract (`options_broker.py:310`: `contracts = max(1, equity_shares // 100)`). At $5K you will rarely hold 100 shares of anything but cheap names — so protective-put hedging is **structurally limited** at this size regardless of §2.3.
- **Premium-budget guard:** `max_premium_pct = 0.03` of position notional (`options_broker.py:373`). At $5K, 3% of a small position is a few dollars — likely **below any real option premium**, so the guard will reject most hedges (`premium_too_high`). Revisit this cap for a small account, or hedge at the **portfolio** level instead of per-position.
- **Real futures:** as in §2.2, full-size GC/CL/ES margin **exceeds the whole account**; only micros (MGC/MES/MNQ) are viable, and even then a single contract is a large fraction of $5K. Prefer ETF proxies at this size.

**Fee sensitivity:** `_FINRA_TAF` / `_SEC_FEE` modeling exists (`swing_trading_bot_v2.py:242–246`). On 1–5 share positions, per-share regulatory fees and any Schwab commissions are a **larger % drag** than on $100K paper — verify the fee model reflects Schwab's real schedule and that tiny positions still clear the R/R filter after fees.

---

## Section 4 — Features unlocked by Schwab (not available on Alpaca paper)

| Capability | Alpaca paper | Schwab live | Migration note |
|-----------|--------------|-------------|----------------|
| **Real futures (GC, CL, ES, 6J, 6S / micros)** | ❌ none | ✅ (separate futures application) | Geopolitical/safe-haven signal can route to `GC`/`MGC`/`CL` directly instead of the `GLD`/`USO` ETF proxy or any crypto proxy. Requires §2.2 build + entitlement. At $5K, prefer micros/ETF proxies. |
| **OTC / pink-sheet ADRs** | ❌ blocked (per memory `alpaca_no_otc`) | ✅ Schwab can trade OTC | Foreign theses currently expressed only via US-listed ETFs (e.g. European defense → `EUAD`/`SHLD`) could be expressed directly. **Verify per-name OTC tradability at Schwab before relying on it.** |
| **EUAD options** | options layer is paper-only & blocked live (§2.3) | depends on Schwab chain | **Action: verify Schwab lists a tradable `EUAD` options chain** (`EUAD` is a defense ETF; ETF option liquidity varies). If the chain is thin/absent, keep EUAD as an equity-only expression. Confirm via Schwab market-data `chains` endpoint before designing any EUAD options trade. |
| **Live options (MOONSHOT calls, WHEEL CSP/CC, protective puts)** | works in paper (Alpaca) | requires Schwab options build (§2.3) + entitlement | Not a free unlock — must be built and the account must be options-approved at the right tier. |
| **Single live brokerage of record** | simulated fills, no real slippage | real fills, real slippage/queue | Behaviorally different: Schwab `place_order` currently returns `filled_avg_price: 0.0` and assumes `status: filled` (`broker.py:486–491`) — **that optimistic fill assumption is wrong for real orders.** Fix fill confirmation before trusting live P&L. |

**Verification tasks (do before relying on any of these):**
- [ ] Confirm Schwab **futures** entitlement is approved (or explicitly defer futures).
- [ ] Confirm Schwab **options** entitlement/tier is approved (or defer options).
- [ ] Pull the **`EUAD` options chain** from Schwab market data and confirm strikes/expiries/liquidity exist.
- [ ] Confirm OTC trading is enabled on the account, and check each intended OTC name individually.

---

## Section 5 — Testing requirements before migration

**Gate:** do not proceed to §6 until **all** of the following hold.

### 5.1 Minimum clean runway

- **≥ 3 consecutive weeks** (≈15 trading days) of **clean** paper execution on Alpaca, with **no manual intervention** to fix the bot mid-session. (Coordinator may extend; "several weeks" is the floor, not the target.)
- At least one full cycle that exercised: a SWING entry, a partial-target exit, a stop exit, a stop **trail/re-place**, and an option/hedge action — so the methods §2.1/§2.3 will need on Schwab have all been seen working on Alpaca first.

### 5.2 Definition of "clean"

A week is **clean** only if **all** are true:

1. **No execution errors** — zero unhandled exceptions in the trade loop; zero rejected orders from broker-side validation that the bot didn't anticipate; zero `AttributeError`/`KeyError` in order paths.
2. **No P&L disasters** — no single-position loss exceeding its intended risk budget (`risk_pct` of equity); the daily-loss circuit-breaker (`swing_trading_bot_v2.py` daily-loss state, ~`:1799`) never had to halt trading due to a logic failure (vs. a normal market drawdown).
3. **Hedge logic working** — every position the hype-detector flagged either got a protective put **or** logged an explicit, correct reason it didn't (budget/contract/size) — **no silent `hedge_placed=False`** that went unnoticed. (Note: in paper, hedges run via Alpaca; the live hedge path is a different code path per §2.3 — so "hedge works in paper" does **not** prove it works in live.)
4. **State reconciliation is correct** — tracked positions/stops/TPs match the broker's actual open orders at the start and end of every session (`get_open_orders` reconciliation, `:2955`). No orphaned stops, no stranded options (the 2026-05-29 DDOG stranded-put postmortem class of bug).
5. **No round-lot / sizing surprises** — review the trade log for any signal that was skipped by the round-to-100 path (§3.3) or sized to an unexpected qty. At $5K those paths behave differently; confirm the intended behavior on a **$5K-sized paper run** (see 5.3).

### 5.3 Specific tests to run

- [ ] **$5K-equity paper dry-run.** Temporarily run the paper bot with `self.equity ≈ 5000` (not $100K) so the round-lot, 20%-cap, 1-share, and option-multiple floors (§3.3) are exercised at the **real target scale**. This is the most important pre-migration test — it surfaces the sizing traps before real money does.
- [ ] **`SchwabBroker` method-parity unit tests.** For every method in the §2.1 table, assert it exists on `SchwabBroker` and returns the `AlpacaBroker`-shaped dict. (This test **fails today** — that's the point; it must pass before go-live.)
- [ ] **Schwab order round-trip in the thinkorswim paper environment** (UI-level, since there's no Schwab paper REST): place + cancel a bracket, a stop, and an OCO manually to confirm the JSON shapes in §2.1 are accepted by Schwab.
- [ ] **Auth/lifecycle:** run `python schwab_auth.py`, then confirm token refresh works across a multi-hour session (Schwab tokens expire; the loop must refresh, not crash).
- [ ] **Wrong-account tripwire:** set `EXPECTED_ACCOUNT_SUFFIX` to a **deliberately wrong** value and confirm `SchwabBroker` **aborts** at init (`broker.py:431`). Then set it correctly.
- [ ] **Fill-confirmation fix verified:** confirm `SchwabBroker.place_order` no longer assumes `status="filled"`/`price=0.0` and instead reads the real fill (§4).
- [ ] **Kill switch / circuit breaker:** confirm `cancel_all` cancels every open Schwab order, and the daily-loss breaker halts new entries, both against the real account.

---

## Section 6 — Migration procedure & rollback

> **Hard rule (CLAUDE.md):** every step that changes `config.py` or a live-order path needs coordinator sign-off. Never run two order-capable tasks simultaneously. Before any order-capable action, read `/accounts/{id}/positions`, verify state matches the expected pre-condition, abort if diverged.

### 6.1 Pre-flight (no live orders yet)

1. Confirm §5 gate passed (≥3 clean weeks + clean definition + all §5.3 tests). Get coordinator sign-off to proceed.
2. Confirm §2 build is **merged and tested**: `SchwabBroker` has full method parity (§2.1); futures decision made (§2.2 — likely "ETF proxy stays, real futures deferred"); options decision made (§2.3 — build Schwab options **or** consciously scope to equities-only).
3. Fix `concentration_guard.py:51` fallback equity (§3.2) and the `place_order` fill assumption (§4).
4. Fund the Schwab account to ~$5K. Note the real account number's last 4 digits.
5. Run `python schwab_auth.py`; verify token; verify `SchwabBroker.get_account()` returns the real ~$5K equity and `get_positions()` returns the real (empty) book.

### 6.2 Cutover (the actual flip)

Do this **outside market hours** (after close / before open), with the bot **stopped**:

6. Edit `config.py` (coordinator sign-off): set `EXPECTED_ACCOUNT_SUFFIX` = real last-4 **first**, then `BROKER_MODE="LIVE"`, `TRADING_MODE="LIVE"`, `DRY_RUN=False`. Setting the suffix first means if any other value is wrong, the tripwire still fires.
7. Start the bot **with no signals expected** (e.g. just after close) and confirm it: authenticates, reads the real account, reconciles the (empty) book, and logs `LIVE TRADING ACTIVE` (`broker.py:437–439`) **without placing anything**.
8. **First live session = supervised, reduced scope.** Watch the first real entry end-to-end: bracket placed → stop visible in Schwab → partial/full TP legs visible → reconciliation matches. Consider temporarily capping to **1 position** (`MAX_POSITIONS`/`max_positions = 1`, `:1769`) for the first day or two.
9. Ramp to normal `MAX_POSITIONS = 3` only after a clean supervised live session.

### 6.3 Rollback plan

**Trigger rollback if any of:** an unhandled exception in an order path, an order rejected for a reason the bot didn't handle, a stranded option / orphaned stop, a position sized wrongly, or any P&L move outside the intended risk budget.

**Rollback steps (fastest first):**

1. **Halt new entries immediately** — stop the bot process (or trip the daily-loss circuit breaker). Stopping the process is the cleanest kill.
2. **Flatten/secure open risk** — manually verify every open position has a live protective stop in the Schwab UI. If a stop is missing/orphaned, place it manually in the UI (this is coordinator-directed execution, not a research task). Use `cancel_all` only if you then re-establish protection, since it cancels stops too.
3. **Revert config** (coordinator sign-off): set `BROKER_MODE="PAPER"`, `TRADING_MODE="PAPER"`, `DRY_RUN=True`. The Schwab account positions **remain open and real** — reverting config does **not** close them; it only stops the bot from acting on the live account. Manage any residual live positions manually until flat.
4. **Preserve evidence** — snapshot logs, `data/trade_log.jsonl`, and Schwab order history for the postmortem **before** restarting anything.
5. **Postmortem before retry** — root-cause the failure, add a regression test, re-run the §5 gate. Do not re-flip to LIVE on the same day as a rollback.

**Key rollback caveat:** unlike Alpaca paper, **flipping config back to PAPER does not unwind real Schwab positions.** Real positions must be closed by a real order. Always confirm the live book is in a known-safe state (every position stopped, or flat) before walking away.

---

## Quick reference — blocking items before go-live

1. ~~**`SchwabBroker` method parity** (§2.1)~~ — ✅ RESOLVED 2026-06-15. Full method parity including OCO, options, futures, trailing stop.
2. **Options routing decision** (§2.3) — `live_mode_blocked` guard in `options_broker.py` still blocks hedging in LIVE mode; needs coordinator decision to remove guard and route through `SchwabBroker`. *Partially unblocked — methods exist, guard remains.*
3. **Sizing at $5K** (§3) — re-sync live equity; fix `concentration_guard` $100K fallback; fix round-to-100 skip path; revisit option premium cap. *Unchanged.*
4. **Two-gate config** (§1) — both `BROKER_MODE` **and** `TRADING_MODE` = `"LIVE"`; set `EXPECTED_ACCOUNT_SUFFIX`. *Unchanged.*
5. **Fill confirmation** (§4) — `place_order` returns `status: pending` / `filled_avg_price: 0.0`; must poll for real fill before trusting P&L. *Unchanged.*
6. ~~**Futures** (§2.2)~~ — ✅ Stubs built 2026-06-15. Defer real futures at $5K; keep ETF proxies; entitlement is a separate application.
7. **Testing gate** (§5) — ≥3 clean paper weeks + all §5.3 tests must pass. *Unchanged — this is the hard gate.*
