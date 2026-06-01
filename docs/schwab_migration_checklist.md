# Schwab Live Migration Checklist

**Status:** PENDING_REVIEW — planning document only. No code changes have been made.
**Author:** code session (documentation task), 2026-05-31.
**Owner:** coordinator (sign-off required on every config/live-order change per CLAUDE.md hard rules).

## Purpose & framing

Migrate BattureBot from **Alpaca paper (~$100K simulated)** to **Schwab live (~$5K real)**.

The target account is **5% of the paper account's size**, so every position is **~20× smaller in absolute dollars** while the percentage-based risk rules stay identical. Two consequences dominate this entire document:

1. **Real money, thin margin for error.** A bug that was a rounding annoyance on a $100K paper book can be a blocked hedge, a stranded option, or an un-stopped loss on a $5K real book.
2. **Round-lot / minimum-size floors bite hard at $5K.** Logic that silently rounds to 100-share lots or assumes ≥100 shares for an option contract can zero out positions that were fine at $100K.

**This migration is gated** on several weeks of clean paper execution (see §5). Do **not** flip any switch in §1 until §5 passes.

> ⚠️ **The single largest blocker (see §2): `SchwabBroker` is missing ~10 methods the live bot calls every cycle.** In its current state, setting `BROKER_MODE="LIVE"` would crash with `AttributeError` on the first bracket entry. The migration is **not** a config flip — it requires building out `SchwabBroker` first.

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

### 2.1 `SchwabBroker` is missing the order-management surface the live bot depends on — **CRITICAL**

`SchwabBroker` (`broker.py:406–541`) currently implements only:

- `place_order` (market/simple equity)
- `get_positions`
- `get_account`
- `cancel_all`

But the live bot (`swing_trading_bot_v2.py`) calls these methods **directly on `self.broker`** every cycle. They exist on `AlpacaBroker` and **do not exist on `SchwabBroker`**:

| Method called by bot | Call sites (swing_trading_bot_v2.py) | Purpose |
|----------------------|--------------------------------------|---------|
| `place_bracket_order` | 2393 | **Primary SWING entry** (entry + stop + TP). Without it, no SWING entry can be placed. |
| `submit_oco_order` | 3158 | Attach stop + take-profit to an existing position (the held-qty-safe path). |
| `submit_stop_order` | 4155 | Re-place / trail a protective stop. |
| `cancel_order_by_id` | 2521, 3146, 3480, 3820, 4152 | Cancel a specific order before re-placing a stop/TP. |
| `wait_for_qty_available` | 3155, 3829 | Poll until a cancel clears the qty reservation before re-submitting. |
| `get_open_orders` | 2955, 4706 | Reconcile live stops/TPs against tracked state. |
| `get_filled_orders` | 2832 | Detect fills for logging/position sync. |
| `get_option_contracts` | 4589 | Resolve a real tradable OCC contract (MOONSHOT/hedge). |
| `submit_options_order` | 4368, 4622 | Place/sweep option orders (incl. the $0.01 worthless-option sweep). |
| `place_bracket_order_simple` | `forex_layer.py:193` | FUTURES/FOREX ETF-proxy entry. |

**Impact:** With today's code, `BROKER_MODE="LIVE"` will raise `AttributeError: 'SchwabBroker' object has no attribute 'place_bracket_order'` the first time a SWING signal fires. **The bot cannot run live as written.**

**Work required (build out `SchwabBroker` to method-parity with `AlpacaBroker`):**

1. **`place_bracket_order`** — Schwab models this as a `TRIGGER` parent (LIMIT/MARKET entry) with `childOrderStrategies` for the stop and take-profit legs. A reference implementation already exists at `SchwabAPI.place_bracket_order` (`swing_trading_bot_v2.py:1199–1281`) — it builds the correct Schwab JSON (entry + STOP child + two LIMIT children for the split exit). **Decide:** port/adapt that JSON into `SchwabBroker`, or have `SchwabBroker.place_bracket_order` delegate to a shared helper. Note its docstring says "Remove the early return below to enable live trading" but the shown body actually POSTs — **verify whether `SchwabAPI.place_bracket_order` is live, simulated, or dead** before reusing it. Return shape must match `AlpacaBroker` (`{id, status, filled_qty, filled_avg_price}`).
2. **`submit_stop_order`** — single STOP order, `assetType: EQUITY`, `GOOD_TILL_CANCEL`.
3. **`submit_oco_order`** — Schwab `OCO` order strategy (`orderStrategyType: OCO`) wrapping a STOP and a LIMIT leg on the same qty. Must return `{id, status, stop_leg_id, limit_id}` like Alpaca so the caller can track the stop leg.
4. **`place_limit_order`** — single LIMIT.
5. **`cancel_order_by_id`** — `DELETE /accounts/{id}/orders/{orderId}` (the `SchwabAPI.cancel_order` at `:1283` is a template).
6. **`get_open_orders` / `get_filled_orders`** — `GET /accounts/{id}/orders?status=...`; **map Schwab order/status vocabulary to the Alpaca-shaped dicts the bot expects** (the bot keys off `o["id"]`, `o["status"]`, `o["symbol"]`, `o["type"]`). This mapping is where silent breakage hides — write it carefully and test the reconciliation loop.
7. **`wait_for_qty_available`** — Schwab order cancels are also async; port the poll loop (Alpaca version at `broker.py:309`). Confirm Schwab exposes an equivalent "available vs total" quantity on the position; if not, poll open-orders for the symbol instead.
8. **Options methods (`get_option_contracts`, `submit_options_order`)** — see §2.3.

**Return-shape contract:** every method must return the **same dict keys** `AlpacaBroker` returns, because the bot reads those keys positionally. Treat the `AlpacaBroker` signatures as the interface spec.

### 2.2 Futures support (GC, CL, ES, 6J, 6S) — net-new build

**Today there is no real futures execution.** `futures_layer.py` trades **leveraged-ETF proxies** (`SSO, SPXS, TQQQ, SQQQ, GLD, USO, TLT` — `futures_layer.py:31–39`) via `broker.place_order`. The file's own header (`futures_layer.py:4–7`) documents the upgrade path: *"When `BROKER_MODE == "LIVE"` and Schwab futures API is confirmed, replace ETF orders with /MES and /MNQ contract orders via thinkorswim API. Account must have futures trading enabled (separate application from Schwab)."*

To trade real futures (GC gold, CL crude, ES e-mini S&P, 6J yen, 6S franc):

1. **Account entitlement** — Schwab futures trading is a **separate application** from the equities account (thinkorswim / Schwab Futures). Confirm approval **before** writing any futures order code. Without it, all futures orders reject.
2. **API/contract layer** — Schwab futures route through the **thinkorswim API**, which is a different surface from the `trader/v1` equities REST API `SchwabBroker` uses today. A new `SchwabFuturesBroker` (or a futures path on `SchwabBroker`) is required: symbol/root mapping (`/GC`, `/CL`, `/ES`, `/6J`, `/6S`), contract month selection (front-month roll logic), tick size, and multiplier handling.
3. **Margin & sizing reality at $5K (see §3/§4)** — **full-size GC/CL/ES margins exceed the entire $5K account.** Realistically only **micro** contracts fit (`MGC` micro gold ≈ $1.1K margin, `MES` micro S&P ≈ $1.2–1.5K, `MNQ` ≈ $1.7K). `6J`/`6S` are already-modest FX futures but still consume meaningful margin. **Recommendation:** keep the ETF-proxy layer (`SSO/USO/GLD/...`) as the live futures expression at $5K, and gate real futures behind a later, larger account. Document this as an explicit deferral, not a silent gap.
4. **Geopolitical-shock expression** — today a geopolitical/safe-haven shock routes to the **`GLD` ETF** (`futures_layer.py:134–141`, gold on ≥2 geo events). Once real futures exist, the same signal could route to `GC`/`MGC` (gold) or `CL` (crude) directly. This is the "GC/CL/6J/6S instead of crypto proxy" upgrade — **note Alpaca paper has no futures at all**, so this capability is unlocked by Schwab, not migrated.

### 2.3 The `live_mode_blocked` guard in `options_broker.py`

`AlpacaOptionsBroker.place_protective_put` (`options_broker.py:295–435`) has a **hard guard** at `:316–322`:

```python
if BROKER_MODE == "LIVE":
    return {... "status": "blocked", "hedge_placed": False, "error": "live_mode_blocked"}
```

So **as soon as `BROKER_MODE="LIVE"`, every protective-put hedge silently returns `hedge_placed=False`.** The hype-detector downside hedge stops working in live exactly when real money makes it most valuable.

Compounding this, `_get_trading_client()` (`options_broker.py:28–36`) uses `paper=(BROKER_MODE != "LIVE")` — in LIVE it tries to reach **Alpaca's live options endpoint with the Alpaca keys**, i.e. it would attempt to trade options at **Alpaca, not Schwab**. That is almost certainly not intended for a Schwab migration.

**Decision required (coordinator):** pick one —

- **(A) Build Schwab options execution.** Add `get_option_contracts` + `submit_options_order` to `SchwabBroker` (Schwab options order: `assetType: OPTION`, OCC symbol), and rewrite `place_protective_put` to route through `SchwabBroker` instead of `AlpacaOptionsBroker` when `BROKER_MODE="LIVE"`. Remove/replace the `live_mode_blocked` guard. This is the only way protective puts and MOONSHOT calls work live. **Verify Schwab options-trading entitlement** (a separate approval tier, like futures).
- **(B) Keep options paper-only, equities live.** Leave the guard, but then MOONSHOT, the WHEEL, and protective-put hedging are **disabled live**. Acceptable as a phase-1 (equities-only) migration — but it must be a **conscious** scope cut, documented, with the SWING hedge logic adjusted so it doesn't assume a hedge was placed.

**Until (A) is built, treat live options as non-functional.** The bot's option call sites (`submit_options_order` at 4368/4622, `get_option_contracts` at 4589) will `AttributeError` on `SchwabBroker` exactly like §2.1 — so even the worthless-option sweep and MOONSHOT entries are blocked live today.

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

1. **`SchwabBroker` method parity** (§2.1) — ~10 missing methods; bot crashes live without them. *Largest blocker.*
2. **Options decision** (§2.3) — `live_mode_blocked` guard + Alpaca-live routing; build Schwab options or scope to equities-only.
3. **Sizing at $5K** (§3) — re-sync live equity; fix `concentration_guard` $100K fallback; fix round-to-100 skip path; revisit option premium cap.
4. **Two-gate config** (§1) — both `BROKER_MODE` **and** `TRADING_MODE` = `"LIVE"`; set `EXPECTED_ACCOUNT_SUFFIX`.
5. **Fill confirmation** (§4) — `place_order` must read real fills, not assume `filled @ 0.0`.
6. **Futures** (§2.2) — defer real futures at $5K; keep ETF proxies; entitlement is a separate application.
