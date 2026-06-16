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
- **Hormuz — NOT a clean reopen (NYT, Jun 15).** Iran says no "tolls" but WILL charge **"fees"** for "services" via the new **Persian Gulf Strait Authority** (est. May) / "safe-passage permits." Trump declared Sunday the strait reopens "permanently toll-free"; Iran countered Monday with the fee framework. Rubio: any payment "unacceptable"; Macron defending international law. Naval War College: "the only service Iran would be charging for is not attacking shipping" — illegal either way. **Net: technically open but quasi-toll + legal ambiguity; NOT prewar status quo.** Background: US-Israel struck Iran late Feb → Iran hit commercial ships → current fee regime. Live: hormuz_open=False, UKMTO advisory active, AIS gaps=18.
- **🚩 MOU FRAGILITY / escalation re-entry risk (carry into the risk brief).** The US-Iran framework may carry "toll-free" language while Iran implements "fees" — **both sides can believe they're compliant while in direct contradiction.** That definitional gap is a deal-breaker the market may be underpricing. **Escalation re-entry scenario is LIVE** if the US rules fees = tolls → MOU violated. **This is NOT a resolved situation.** Retain energy/tanker/defense bias; gold carve-out at 100% intact.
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
