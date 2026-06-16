# Pre-Market Brief — Tuesday 2026-06-16 (08:45 ET)

## STATUS CHECKLIST

- [x] **Bot status: STOPPED** — NSSM BattureBot-Main = SERVICE_STOPPED. Expected overnight (auto-exit after 5PM ET). **MUST RESTART before 09:30 ET.**
- [ ] NSSM configured for 24/7? NO — service is AUTO_START/LocalSystem but RunLevel Limited blocks no-UAC restart. Needs admin or `schtasks /run /tn "batture-service-start"` (which also requires elevation). Poison pill only works on a RUNNING bot. **User must manually start or reboot.**
- [ ] GS exit ready: Script `_coordinator_gs_exit_f_entry.py` staged. NOT a live MOO order — script refuses to run unless `/v2/clock` is_open. Run at 09:30 ET.
- [ ] F entry ready: Bundled in same script. Fires AFTER GS fill. **Size needs adjustment** (see below).
- [x] Circuit breaker: **ORANGE** (-8.3% from peak ~$100K to $91,673). 50% sizing active.
- [x] Geo risk: Hormuz CLOSED, UKMTO advisory active, AIS gaps=17, straits.live DOWN. Iran deal doubts (CIA intelligence). Airlines/energy bias intact.
- [x] FOMC week: **Day 1 (Monday).** MAC-E011 active: 75% sizing today, 50% Tuesday, no new entries before 2:30 PM Wednesday. Gold/WMT/COST carve-out at 100%.

## GEO UPDATE — added Mon 2026-06-15 ~21:00 ET (post-interrupt; supersedes the geo line above)

- **00:40 UTC GEO_ALERT = FALSE POSITIVE (resolved).** @shipwreck75 "Pretty sure it was put out by Iran" was **sarcasm** replying to a Trump Truth Social repost about the $300M / nuclear "fake news" claim — NOT a maritime event. geo_monitor pattern-matched "iran" on political commentary. **No strait closure, no attack, NO POSITION CHANGES.** geo_monitor is display-only (not wired to trading), so the book was never at risk. **Fixed in code** (commit `2e90464`): GEO_ALERT now suppressed for political/image single-source posts that lack operational vocabulary or corroboration. ⚠️ The running geo daemon must be **restarted** to load the fix.
- **Hormuz — NOT a clean reopen (NYT, Jun 15).** Iran says no "tolls" but WILL charge **"fees"** for "services" via the new **Persian Gulf Strait Authority** (est. May) / "safe-passage permits." Trump declared Sunday the strait reopens "permanently toll-free"; Iran countered Monday with the fee framework. Rubio: any payment "unacceptable"; Macron defending intl law. Naval War College: "the only service Iran would be charging for is not attacking shipping." Live: hormuz_open=False, UKMTO advisory active, AIS gaps=18. Background: US-Israel struck Iran late Feb → Iran hit commercial ships → current fee regime.

### 🚩 Hormuz fee regime — scenario game-out (the asymmetric Tuesday risk)

**Thesis: the market is treating Hormuz as resolved; the underlying structure is not.** Two scenarios bracket it, and BOTH are mispriced vs. a "resolved" tape:

- **Scenario A — US rejects the fees (higher near-term odds).** Trump is politically boxed: accepting fees (1) looks like a loss on his "permanently toll-free" declaration, and (2) *raises* ME oil prices **and** hands sanctioned Iran a recurring cash influx — both directly against his cheap-energy + weakened-Iran goals. He likely has to **publicly repudiate fees to save face** → MOU pressured from the **US** side too (not just Iran's). **Re-escalation re-entry is LIVE and underpriced.** This is the asymmetric risk into FOMC.
- **Scenario B — fee regime becomes the stable equilibrium** (Trump rationalizes, base accepts, Iran doesn't gloat). Then it's a **structural repricing**, not a one-off. Layers:

  **Direct (small per-barrel, large as precedent):** ~17 Mbbl/d transit Hormuz. A safe-passage fee even at Suez/Panama scale (~$0.5M/VLCC ÷ ~2M bbl) ≈ **$0.25–1.00/bbl** — *trivial* for the oil price, but ~**$1–2B/yr** to a cash-starved Iran. So the price effect is **risk-premium + precedent**, not freight math. ME crude (Saudi/UAE/Kuwait/Iraq) + Qatar LNG become marginally less competitive vs. non-Hormuz supply.

  **Geopolitical face:** US loses the **freedom-of-navigation precedent** — if Hormuz can be fee'd, Taiwan Strait / Malacca / Bab-el-Mandeb are all now "negotiable." Persian Gulf Strait Authority gets de-facto legitimacy; **UNCLOS weakened**; Iran gets recurring revenue *without* full sanctions relief.

  **Winners / losers → tradeable (US-listed) proxies:**

  | | Names | Instruments (Alpaca-tradeable) |
  |---|---|---|
  | **Win** | US shale/E&P (wider ME↔WTI spread) | XLE, XOP, XOM/CVX/COP/EOG/FANG |
  | **Win** | US LNG vs. fee'd Qatar LNG | LNG (Cheniere) |
  | **Win** | Tankers — rerouting/risk premium lifts ton-miles & rates | FRO, STNG, INSW, DHT, EURN |
  | **Win** | Gold on petrodollar-weakening / de-dollar bid | GLD, GDX |
  | **Lose** | Asia importers (India ~85% via Hormuz; China; JP/KR) | INDA/EPI, FXI/MCHI/KWEB, EWJ, EWY (avoid/short-bias) |
  | **Lose** | ME producers' relative competitiveness | KSA ETF (thin) |

  **Second order:** OPEC must choose cut-to-offset vs. absorb-the-fee; if Iran prices fees in **non-USD**, it accelerates **Gulf de-dollarization** → **XAU bid**; China accelerates Russia pipeline + overland BRI energy routes (bypass Hormuz entirely).
  **Third order:** US "energy-independence" narrative strengthens (domestic oil relatively cheaper); Asia diversifies supply faster; US Gulf naval mission shifts from "prevent closure" → "prevent fee escalation" (defense posture persists → ITA/EUAD/SHLD/XAR neutral-to-supported).

### 🔴 MOU STALL — single-source intel (2026-06-15, UNVERIFIED — treat with caution)

> **Provenance caveat:** single-source, *"appears to be Israeli intelligence."* Israeli intel on a US-Iran deal carries an obvious agenda (incentive to portray the deal as corrupt/failing to scuttle it). UNVERIFIED — apply the geo-gate discipline: do NOT trade it as fact. It **corroborates the direction we already hold** (MOU fragility, escalation re-entry, XAU bid), so it raises confidence in *existing* flagged candidates, not a new directional bet.

Reported claims (IF true):
- **Secret Qatar channel:** US covertly approved **Qatar paying billions to Iran** for Hormuz passage of Qatari tankers ~1 month ago — a **dual policy** (public blockade + private financial-oxygen tap via Qatar). Trump's "ships passing despite the Iranian blockade" boasts were cover. Witkoff + Kushner on direct calls during Iran FM's Doha visit.
- **MOU stalled on 3 points:** (1) Iran demands **$12B frozen in Qatar** released immediately on signing — US refuses until Hormuz fully open + nuclear commitment; (2) Iran won't make a **written** uranium-enrichment commitment; (3) fund oversight watered down to **Qatar-only (effectively unmonitored).**
- **Domestic US blowback is hardening Trump's public demands → stalling talks.**
- **Parallel extraction:** the alleged **$600–800M/month IRGC crypto toll** ran *alongside* the Qatar arrangement — Iran extracting from multiple directions at once. (If true, a data point toward the crypto-settlement TAIL scenario of *recurring* crypto energy-toll revenue — but unverified; see `CRYPTO_TRADING_RULE`.)

**Trading read (research-only, NO orders):**
- **Clean MOU resolution is further away than the market is pricing** → reinforces the Scenario-A (US rejects / MOU fails) weight.
- **Political kill-shot:** if this gets wide traction, Trump can't accept the deal without looking like he *funded* Iran → hardens publicly → talks stall further.
- **Qatar-Iran arrangement is ongoing regardless of MOU status** — "resolution" is more fragile than it appeared.
- **XAU bid strengthens** → **GLD remains the #1 score-gated candidate.** **Escalation re-entry is LIVE** → SSO (2× S&P long) most exposed; hold the USD_JPY short (accidental safe-haven hedge). Full synthesis → `plans/risk_brief_2026-06-16.md`.

### Settlement rail — the dollar-bypass angle (STRUCTURAL, not incremental)

**Iran pricing Hormuz fees in USD is a non-starter, not a possibility.** Iran has every incentive to avoid the dollar (SWIFT/sanctions exposure); China has a massive strategic incentive to facilitate non-dollar settlement. Two likely mechanisms:
- **Yuan (most likely).** Hormuz fees are a natural forcing function for China's long-running push to wedge CNY into oil pricing: Iranian counterparties invoice in **yuan**, Chinese banks clear, **bypassing SWIFT entirely** → meaningfully accelerates the yuan as a petrocurrency.
- **Crypto (viable, unprecedented).** Iran already has a sanctions-evasion track record with **USDT/BTC** — no correspondent banking, no SWIFT, hard to sanction. **Tether (USDT)** is already widely used in sanctioned-country trade.

**Combined: a meaningful slice of global energy trade — everything transiting Hormuz — migrates onto a dollar/SWIFT-bypassing rail. That is structural de-dollarization, not incremental.** Implications:
- **XAU → strong structural bid.** Not merely a geo risk-off hedge but a **dollar-hegemony hedge** — the cleanest expression. Upgrades GLD/GDX from "geo candidate" to "structural-thesis candidate."
- **Crypto → SHORT the narrative pump.** Crypto is treated as a scam with no fundamental value — **not** a thesis long. A crypto Hormuz-settlement headline pumps the narrative and draws **dumb-money inflow** with no establishment pushback to fade it (Trump's crypto interests / pro-crypto platform / donor base that *wants* dollar-hegemony erosion). **The trade is to SHORT into that pump — short HOLDING PERIODS (minutes–hours, never overnight), purely directional momentum, enter on catalyst, exit to fiat immediately, size on volatility + exit liquidity (not thesis).** Full rule documented in `moonshot_layer.py` → `CRYPTO_TRADING_RULE`. Triggers + vehicles in the MOONSHOT flag below.
- **US Treasuries → mild headwind** — less petrodollar recycling into USTs at the margin (long-yield / term-premium pressure).
- **Chinese banks → beneficiary** of the yuan-clearing role (no clean US-listed expression; note only).
- **DXY → long-run bearish overhang.**

### Holdings map vs. the Hormuz thesis — WE ARE UNEXPRESSED

**Direct exposure to XAU / energy / Asia-facing / tankers = ZERO.** Current book is JPM/BAC/GS (financials), LLY (health), SBUX (consumer), SSO (2× S&P), + USD_JPY −50. Implications:
- **SSO (2× S&P long)** is the wrong side of Scenario A — an oil spike + risk-off re-escalation hits it 2×, and higher term premium (UST headwind) pressures its long-duration multiple. Largest geo-vulnerable position.
- **USD_JPY −50 short is DUAL-PURPOSE** — short USD vs JPY is both a safe-haven hedge (Scenario A) **and** aligned with the structural USD-bear / DXY-overhang read from the settlement-rail angle. One of the few positions on the *right* side of this thesis. **Keep it; do not cover.**
- **Financials (JPM/BAC/GS, 44.5% post-GS-exit) carry hidden UST/AFS duration** — a less-petrodollar-recycling term-premium impulse is mixed-to-negative for AFS marks. Reinforces the GS exit + not adding financials.
- **No gold / no energy / no crypto** = no expression of Scenario B's structural repricing or the dollar-bypass bid, and no convex hedge for Scenario A. **Coverage gap** — flagging, not trading.
- **Asia/India/China = none held** → correctly *off* the loser side; do not add Asia-importer beta.

**Coordinator flags (research-only, score-gated — NO orders from this task):**
1. **GLD — conviction UPGRADED** to dual rationale (geo risk-off **+** dollar-hegemony hedge). Strongest score-gated candidate for the morning scan; fits the MAC-E011 100% gold carve-out.
2. **XLE/XOP** oil-beta starter — convex to Scenario A; score-gated.
3. **Crypto = SHORT the catalyst pump (MOONSHOT) — deliberately NOT in `watchlist.json`.** Rule documented in `moonshot_layer.py` → `CRYPTO_TRADING_RULE`; catalyst candidate logged in `agents/agent_moonshot_queue.md` (M-004, reviewed — not auto-traded). **Why not watchlist.json:** the MOONSHOT layer auto-buys a 30–60 DTE **long call** on the top-scoring watchlist name (≥ MOON_SCORE_MIN) — wrong direction, plus its IV<50% gate blocks exactly when a catalyst spikes IV, and a routine add risks an unintended call-buy on bot restart. A short-the-pump / intraday / catalyst path is a **NEW order-path mechanism → coordinator sign-off** (MOONSHOT has no short, intraday, or news-catalyst hook today).
   - **Direction = SHORT into the pump.** Short HOLDING PERIODS: minutes–hours, **never overnight**; enter on catalyst, **exit to fiat immediately**; size on **volatility + exit liquidity**, not thesis.
   - **Triggers (≥1, PRIMARY-SOURCE confirmed; a lone unverified social post is NOT a trigger):** (a) Iran/PGSA names crypto/stablecoin/USDT/BTC for fees; (b) Trump/White House endorses it; (c) Iran/China announces crypto settlement for Gulf energy; (d) Tether/major exchange announces a Gulf-energy settlement role.
   - **Best vehicle (to short a pump):** **BITI** (inverse-BTC ETF — buy-to-short: no borrow/locate, defined risk, no single-name squeeze) = cleanest; **COIN** (borrowable single-name fade); **MSTR** (max torque but max squeeze/borrow risk — extreme discipline only). ⚠️ Alpaca **cannot short BTC spot**, so the tradeable shorts are **RTH-only** — the 24/7 edge applies to entry *timing*, not the ETF/equity leg.
   - **Exit (tight, mandatory):** intraday time-stop; tight trailing stop; cover into the fade; **immediate cover if the catalyst is denied/walked back**; no add, no overnight.
   - **BTC catalyst watch (BTC-ONLY; USDT pegged → no play).** Monitor built: **`btc_catalyst_monitor.py`** (standalone, MONITOR-ONLY — polls Coinbase BTC/USD, fires `BTC_SPIKE` to `logs/alerts.log` on a ≥5%/1h move). Live now ≈ **$66,347** (≈ −37.5% YTD, bear trend → the spike is the trade, **not** a hold). Don't chase — wait for the spike + a primary-source crypto-settlement headline, scalp, **exit to fiat same session.** ⚠️ **Direction flag for coordinator:** earlier framing was "SHORT the pump via BITI/COIN/MSTR"; the latest "BTC-only / exit-to-fiat" reading is a **BTC-spot long-momentum scalp** (Alpaca can't short BTC spot). Monitor is direction-agnostic; coordinator confirms long-scalp vs short-fade. Scheduling the monitor needs admin (human_action item 32). Nothing wired.

### 🛰️ TAIL SCENARIO (longer-term structural — NOT a Tuesday trade)

**If oil consistently settles Hormuz fees in crypto, it stops being a Ponzi and becomes a currency.** A consistent, high-volume, *non-speculative* use case is the only thing that has ever made crypto structurally real. Hormuz ≈ **20% of global oil supply**; if even the *fee layer* settles in crypto, you get a **permanent bid from energy trade**. Tech-libertarians want exactly this — the destruction of sovereign monetary order is the *goal*, not a side effect: disaster for global financial stability, SWIFT, dollar hegemony, and central-bank policy transmission. **Rule change:** if oil-crypto settlement becomes **consistent and recurring**, revisit the "no-holds / short-only" crypto framework (a structural long may then be valid). **Until then: treat as Ponzi, short-hold volatility plays only.** (Documented in `CRYPTO_TRADING_RULE`.)
4. **Hold the USD_JPY short**; flag financials' embedded duration to the coordinator.

Score governs inclusion per CLAUDE.md — candidates for the morning scan, not directives. **Bottom line: market says Hormuz is resolved; structure says re-escalation (A) or structural repricing onto a dollar-bypassing rail (B) — either way the book is naive to it, and the dollar-debasement leg tilts the candidate ranking to GLD first.**
- **Lukashenko (United24, Jun 16) — mild northern-front de-escalation + a regime-stability tell.** Lukashenko publicly apologized to Zelensky and said Belarus will NOT enter the war ("unacceptable… more harm than good"); Putin doesn't want Belarusian involvement (would extend the front ~1,500km). Read: Lukashenko pivots only when he reads the room — distancing from the war implies he doubts Putin's position is durable. **Structural signal:** market may be underpricing (a) a faster-than-expected ceasefire/deal OR (b) Russian regime instability. Check defense names (EUAD/SHLD/XAR), XAU, and any Russia-exposed names at open before acting.
- **Geo exposure on the live book (read-only):** No XAU/oil/tanker positions (OANDA is FX-majors-only; XAU/XAG 404). Defense ETFs (EUAD/SHLD/JEDI/XAR) are watchlist, not held. Only geo-sensitive live exposure is the **USD_JPY −50 short** (JPY catches a safe-haven bid on escalation → the short loses if geo re-escalates risk-off); unrealized ≈ $0, small. **F entry is unaffected by geo** — its open question remains the FOMC-eve directive, not the strait.

## CRITICAL ACTION ITEMS

### 1. RESTART BOT (BLOCKING)
Bot is stopped. No trading will occur without restart. Options:
- **Preferred:** User runs elevated `nssm start BattureBot-Main` or reboots (AUTO_START will pick it up)
- **Fallback:** `schtasks /run /tn "batture-service-start"` (needs admin)
- Verify after restart: tail `logs/trading_bot_v2.log` for fresh timestamps, confirm position hydration

### 2. F (Ford) ENTRY — SIZE CORRECTION REQUIRED
Plan says 281 shares. **Two sizing gates compound:**
- Circuit breaker ORANGE: 50% → 141 shares
- FOMC Day 1: 75% → 211 shares
- **Combined: 281 × 0.50 × 0.75 ≈ 105 shares** (conservative; if gates don't multiply, use 141)
- HEDGE REQUIRED: 30d realized vol > 60% annualized. Protective put or 50%-capped lot per hard rules.
- Entry after GS fill only (script handles sequencing)

### 3. GS EXIT AT OPEN
8 shares long @ $1,081.50 (unrealized -$37). Coordinator-approved market sell. Script handles gap-guard vs $1,007 stop. If GS gaps below stop, script skips F entry — financials breach persists at 44.5%.

## OVERNIGHT FINDINGS SUMMARY

| Finding | Status | Action |
|---------|--------|--------|
| C1 strategy deploy thesis REFUTED on account Sharpe (0.29 vs baseline 0.72) | PENDING coordinator decision | Do NOT flip live flags |
| TP corrections on JPM/BAC/SBUX/SSO | DONE (live) | New TPs = entry×1.12. GS skipped (exiting today) |
| N-016 SPY RVOL gate <0.25 promising but MDD worsens | GATED | Needs after-close stable re-run |
| N-017/N-018 RVOL gates | REJECTED | No action |
| Sector cap 20% optimal (quant backtest) | PENDING_REVIEW | Needs coordinator sign-off for live wiring |
| BAC/JPM/GS correlation 0.80-0.88 | CONFIRMED | GS exit today partially resolves |
| Bluesky/sentiment overnight scans | Ran (info only) | No HIGH signals surfaced |

## RISK SNAPSHOT

| Metric | Value |
|--------|-------|
| Alpaca equity | $91,673 |
| OANDA equity | $99,995 |
| Open positions | 6 equity + 1 FX |
| Long exposure | $50,111 (54.7% of equity) |
| Financials (JPM+BAC+GS) | $27,128 (29.6%) — breaches 20% cap |
| Post-GS-exit financials | $18,473 / ~$41K book = 44.5% — still above 40% |
| Post-GS+F financials | ~36.6% — clears 40% cap |
| Largest position | JPM $9,272 (10.1%) |
| Signal health | 9/11 OK; CrowdIntel=standby, SAR=stale, straits.live=DOWN |

### Position Book

| Symbol | Qty | Side | Entry | Unrealized | Stop | TP |
|--------|-----|------|-------|------------|------|-----|
| LLY | 8 | long | 1166.84 | -$285 | OCO | 1315.86 |
| SSO | 70 | long | 66.29 | +$165 | OCO | 74.24 |
| SBUX | 90 | long | 102.18 | -$48 | OCO | 114.44 |
| GS | 8 | long | 1081.50 | -$37 | OCO | **EXIT AT OPEN** |
| BAC | 165 | long | 55.72 | +$25 | OCO | 62.41 |
| JPM | 29 | long | 318.99 | +$15 | OCO | 357.27 |
| USD_JPY | -50 | short | 160.502 | +$0.07 | — | — |

## TOP RISK TODAY

**FOMC preview positioning + financials concentration.** Market may reprice rate expectations ahead of Wednesday decision. All three financials (JPM/BAC/GS) move as one during stress (correlation 0.87-0.94 in shocks). GS exit is mandatory but doesn't fully clear the breach — JPM+BAC alone = 44.5% post-exit. Only completing BOTH legs (GS out, F in) brings financials below 40%.

## XAG_USD SELL — NOT ACTIONABLE
OANDA account is FX-majors-only (coordinator issue #7 open). XAU/XAG return 404 INSTRUMENT_NOT_TRADEABLE. Skip.

---
_Generated 2026-06-16 08:45 ET. DRY-RUN — no orders placed. Bot restart is the single blocking item._
