# Agent Night Queue — Archive (completed/pending-review entries)
# Full content of entries removed from the active queue to reduce file size.
# These entries are PENDING_REVIEW or older. See agent_night_queue.md for active queue.

## N-001: Signal research

Scan for new theses across Reddit, news, and macro sources. Do NOT modify
config.py or live-trading parameters.

- For symbols in watchlist.json, run:
  `python -c "import reddit_signals as r, json; print(json.dumps(r.symbol_scan('SYMBOL'), indent=2))"`
- For trend scan across all watchlist symbols:
  `python -c "import reddit_signals as r, json; from json import load; w=load(open('watchlist.json'))['symbols']; print(json.dumps(r.trend_scan(w), indent=2))"`
- Flag any HIGH-conviction setup in your agent log with the tag NIGHT_SIGNAL.
- If a Reddit author repeatedly makes good calls in your reading, propose
  adding them to data/reddit_trusted_authors.json (proposal only -- the
  macro agent owns the trusted-authors file).

## N-002: Code review pass

Review recent changes to bot files. Look for:

- Off-by-one or boundary bugs in time logic
- Stale TODO/FIXME tags
- Dead branches that no path can reach
- Inconsistent error handling between similar fetchers
- Hardcoded constants that should reference config.py

Write findings to your agent log under tag NIGHT_REVIEW. NEVER modify
files directly -- proposals only, flagged PENDING_REVIEW.

## N-003: Backtest calibration review

Inspect the stop-management logs for calibration issues:

- Read stop_autopsy_log.csv (if it exists) -- which stops triggered, how
  far from the eventual high, and were any premature?
- Read stop_trail_log.csv (if it exists) -- is the trailing curve too
  aggressive or too loose? Compute simple stats (median MFE-at-stop,
  median MAE-at-stop).
- Flag patterns where stops are leaving money on the table or letting
  losers run too far.

Write proposals to your agent log under tag NIGHT_CALIBRATION. Stops
themselves are out of scope per agent_macro_queue.md hard limits, but
you may propose data-driven adjustments for the coordinator to review.

## N-004: Watchlist catalyst maintenance

For each symbol in watchlist.json:

- Upcoming earnings date (next 14 days)
- Upcoming macro events that could move it (Fed meetings, CPI/PPI, sector
  catalysts)
- Any pending SEC filings (8-K, S-1, S-4) flagged by EDGAR

Write a watchlist_catalysts.md snapshot to agents/ so the morning scan
can pick it up. One block per symbol, short and structured.

## N-005: Pattern exploration in trade_log

Read trade_log.json (or trading_bot_v2.log if no JSON log exists). Look
for repeating patterns:

- Time-of-day buckets that consistently win or lose
- Signal combinations that precede winners
- Symbols where the bot is reliably right or reliably wrong
- Sector concentration -- are wins clustered in one sector?

Report findings in your agent log under tag NIGHT_PATTERN.

## N-006: Turnaround CEO scanner

Scan for small/mid-cap turnaround setups where a new CEO with a trackable
prior success has just taken over a beaten-down name in a strategic sector.
All findings are written to logs/turnaround_watchlist.md -- proposals
only, never auto-added to watchlist.json.

Eligibility criteria (ALL must match):

- CEO change announced in the last 60 days
- New CEO has a trackable prior success (verifiable exit, prior turnaround,
  or operating role at a notable company)
- Company is in defense, AI, energy, or advanced manufacturing
- Stock is down 40%+ from its 52-week high OR price-to-book < 1.0
- Any pivot / strategic-review / restructuring announcement is on record

Reddit pattern match (use reddit_signals.trend_scan on r/pennystocks,
r/stocks, r/SecurityAnalysis, and r/investing -- pennystocks coverage is
required for the turnaround universe):

- "new CEO" + "track record"
- "defense contract" + small/mid cap
- "pivot" + sector keywords (AI, defense, energy, advanced manufacturing)

Write each match to logs/turnaround_watchlist.md with fields:

- company
- ticker
- CEO name
- prior company
- thesis summary
- Reddit post link
- date found (ISO date)
- unlock_thesis (see N-007 vocabulary)

Flag any high-conviction match in your agent log with the tag
NIGHT_TURNAROUND. Do NOT add tickers to watchlist.json directly -- the
coordinator owns the watchlist file.

## N-007: Sum-of-parts unlock layer

For every name flagged in N-006 (and any existing watchlist symbol that
fits the profile), assess whether a sum-of-parts unlock is the core
thesis. Score each symbol against:

- Multiple separable business segments
- "Strategic review", "spinoff", or "exploring alternatives" language in
  recent filings (8-K, DEF 14A) or news
- Sum-of-parts valuation > current market cap by 30%+
- Short squeeze potential (high short interest + days-to-cover > 5)

Assign one unlock_thesis value per symbol:

- spinoff_candidate     -- formal spin announced or under board review
- sum_of_parts_discount -- SoP > market cap by 30%+, no formal action yet
- divestiture_pending   -- one or more segments under strategic review
- none                  -- no identifiable unlock catalyst

Persist the unlock_thesis tag on watchlist entries via the coordinator
(propose the field change in your agent log under tag NIGHT_UNLOCK). The
trade_decider can then weight unlock-eligible names differently.

## N-008: Ukrainian defense company diligence protocol (STANDING)

Any new **Ukrainian defense company** surfaced by the macro or swing agents
(manufacturer, OFS, drone/EW shop, integrator, or dual-use supplier) MUST be
run through `data/ukraine_diligence_template.md` **before** it is proposed for
`watchlist.json` or added to `acquisition_monitor_log.md`. This is a hard
gate — no Ukrainian defense name advances to a watchlist proposal or the
acquisition monitor until the template is completed and a disposition assigned.

Procedure:

1. Open `data/ukraine_diligence_template.md` and copy it into a dated working
   note: `reports/diligence_<company>_<YYYYMMDD>.md`.
2. Resolve the company EDRPOU and the ultimate-beneficial-owner (UBO) natural
   person first (§0), then complete every section (§1–§7). Mark any
   inapplicable section `N/A` with a one-line reason — never leave it blank.
   Pivot from the storefront to the UBO and screen **every** related entity the
   owner controls (the Burevii/Dolgopyatov lesson).
3. Assign a disposition (§8): 🟢 GREEN / 🟡 YELLOW / 🔴 RED.
4. Apply the recommended approach (§9):
   - 🟢 **GREEN** → eligible to proceed to full diligence; may be proposed for
     `watchlist.json` (coordinator sign-off) and/or `acquisition_monitor_log.md`.
   - 🟡 **YELLOW** → partnership before equity; await legal resolution. Do NOT
     propose for watchlist/acquisition yet; set a review trigger and re-run.
   - 🔴 **RED** → pass. Do NOT propose. Record the disqualifying source so the
     name is not re-worked.
5. Log the completed pass and disposition to `agents/agent_codebase_log.md`
   (or your agent log) under tag `NIGHT_UA_DILIGENCE`, flagged `PENDING_REVIEW`.
   The coordinator owns the final `watchlist.json` / `acquisition_monitor_log.md`
   decision per the Hard rules — this diligence is an input, not a substitute.

Re-run the full template on any ownership change for a name already cleared.

---

## Model tiering (off-peak research)

The agent runner is tiered by task urgency and signal value:

- Overnight research (this queue, N-001 through N-008): claude-haiku-4-5
- Intraday agents (macro, swing, hold, moonshot, wheel): claude-sonnet-4-6
- High-conviction reasoning cycles (composite score >= 9.0 in
  trade_decider): claude-opus-4-7

Stay on Haiku for the entire overnight session unless you explicitly
escalate a finding to the coordinator for high-conviction review.

## Delegation: strategy research goes to the quant-analyst subagent

Any overnight task that involves backtest analysis, signal research,
parameter tuning, risk-metric computation (Sharpe / VaR / CVaR / MDD),
walk-forward validation, GARCH or regime work, or pairs / cointegration
research on the MOONSHOT layer MUST be delegated to the `quant-analyst`
subagent (defined in `.claude/agents/quant-analyst.md`).

Invoke it via the Agent tool with `subagent_type: quant-analyst`. Pass
the specific question, the relevant file paths, and what you've already
ruled out. Treat its findings as PENDING_REVIEW just like any other
overnight output -- the coordinator decides whether to ship.

Tasks that stay in this queue (do NOT delegate): log scanning (N-005),
catalyst maintenance (N-004), Reddit/news scraping (N-001), turnaround
CEO scanning (N-006/N-007), and code-review style passes (N-002). The
quant-analyst is for statistics and strategy, not text mining.

---

## Rules during off-peak mode

- NEVER place orders or modify open positions
- NEVER modify config.py
- NEVER modify any file in the RISK or STOP scope (see agent_macro_queue.md
  hard limits)
- NEVER add tickers to watchlist.json directly -- propose to coordinator
- ALL outputs are written to your agent_*_log.md as PENDING_REVIEW
- The coordinator agent triages overnight findings the next session

---

### Watchlist Proposal: DELL

**Status:** PENDING_REVIEW -- awaiting coordinator sign-off before any
watchlist.json change. Do NOT add directly.

**Date proposed:** 2026-05-29

**Ticker:** DELL (Dell Technologies)

**Rationale:**

- After-hours earnings reaction on 2026-05-29: ~40% pop on the print.
- A move of that magnitude on an earnings catalyst typically front-runs
  the next 1-3 sessions of price discovery and is a high-probability
  candidate for a mean-reversion fade once the initial gap-fill flow
  subsides.
- Coordinator wants DELL evaluated as a tradable name on the SWING layer
  rather than a one-off discretionary look.

**Layer recommendation to evaluate:** SWING

- Primary thesis: BB mean-reversion / post-pop fade. Watch for stretch
  above the upper Bollinger band on the daily, RSI > 70, and a failed
  retest of the gap-up high as the entry trigger for a short / fade.
- Secondary consideration: if the pop holds and consolidates above the
  gap, the same name could flip to a HOLD-layer trend-continuation
  candidate. Flag for re-evaluation by the HOLD agent if SWING fade
  thesis fails within 5 sessions.

**Pre-add checks the coordinator should run before approving:**

- Confirm DELL is in the S&P 500 universe and has clean Stooq history
  (`data/`) -- avoid the data discrepancy issues noted in project memory.
- Run `backtester.py` on DELL over the last 5y with the standard SWING
  config to confirm the 6-signal scoring stack behaves on this name and
  that the 7.80 entry threshold is not pathologically over/under-fit.
- Walk-forward split (`WF_SPLIT_DATE = "2014-01-01"`) -- confirm DELL has
  sufficient pre-split-date history; Dell re-listed in 2018 after the
  EMC deal, so the WF in-sample window will be thin. This is a known
  caveat to weigh before approval.
- Verify there is no near-term earnings/macro overlap that would conflict
  with N-004 catalyst maintenance.

**Owner:** coordinator (watchlist.json change) / quant-analyst (backtest
validation per CLAUDE.md delegation rules).

---
<!-- PENDING_REVIEW | 2026-05-29T01:37:56.824237-04:00 -->
## PENDING_REVIEW — SpaceX IPO trade thesis (flagged 2026-05-29)

**Source:** https://www.reddit.com/r/wallstreetbets/comments/1scr07m/how_im_playing_the_spacex_ipo_for_a_possible_400/?sort=top

**Task:** Read and summarize the trade thesis. Assess: (1) what instruments are proposed, (2) whether any watchlist-eligible equities are implicated (e.g. SPCE, related launch/space ETFs, Starlink adjacents), (3) signal strength and credibility of the top-voted comments. Flag any HIGH_CONVICTION setup with tag NIGHT_SIGNAL. Do not add tickers to watchlist directly — propose to coordinator.

**Status:** PENDING_REVIEW

---

## WEEKEND_RESEARCH — Macro + opportunity scan (2026-05-29)

**Status:** PENDING_REVIEW — research only, read-only, no orders, no config/watchlist changes.
**Mode:** weekend off-peak. All items below are proposals for coordinator triage Monday (2026-06-01).
**Data sources:** prices/technicals via yfinance (1y daily, auto-adjusted, pulled 2026-05-29); macro/SpaceX via web search. Reddit primary source was **inaccessible** (see §1 caveat).

### 1. SpaceX IPO thesis — assessment

> **Source-integrity caveat:** The requested WSB thread (`/comments/1scr07m/`) could **not** be retrieved — reddit.com and all mirrors (old.reddit, etc.) are blocked from this harness. The thesis below is **reconstructed from corroborating financial coverage**, not from the post itself. Treat the "thesis" and "sentiment/vote" lines as INFERRED, not verified. Do not represent comment vote counts as confirmed.

**(a) Core trade thesis (inferred / consensus retail framing).** SpaceX has filed its S-1 (reported ~2026-05-20) to list on **Nasdaq under ticker SPCX**, pricing reported ~**June 11**, first trade ~**June 12, 2026**, at a target valuation of **~$1.75T–$2T** raising **$80B+** — potentially the largest IPO in history. The "~400%" retail framing is the standard pre-IPO-proxy play: buy a closed-end fund / ETF that holds SpaceX at a stale private mark *before* the IPO forces a mark-to-market re-rate, and (in the WSB version) express it through **OTM call options** on those proxies for leverage. The wager is that a $1.75T+ public print re-rates the proxies' NAV sharply upward.

**(b) Instruments proposed (from corroborating coverage of the same trade).**
- **DXYZ** (Destiny Tech100, closed-end) — SpaceX ~14.5% of portfolio; trades at a large premium to NAV.
- **XOVR** (ERShares Private-Public Crossover ETF) — SpaceX ~23% of fund (near single-stock proxy). Notably has *lagged* (~-2% YTD vs S&P +~9–10%).
- **Stack Capital Group** (~32% SpaceX) — thinly traded.
- Sympathy / "space complex" momentum names: **RKLB** (Rocket Lab), **ASTS** (AST SpaceMobile, +8% on the wave), **SPCE** (Virgin Galactic).
- Direct retail allocation: a slice of the IPO is reportedly being sold at IPO price via Robinhood / Fidelity / Schwab.
- WSB leverage layer (inferred): short-dated OTM calls on DXYZ/XOVR.

**(c) Sentiment / votes.** UNVERIFIED — thread not retrievable. Broader tape sentiment is euphoric/bullish on space ETFs into the IPO; the notable contrarian signal is mainstream analysts warning **mega-IPOs (SpaceX, OpenAI) could mark a market top.**

**(d) Watchlist-eligible equities implicated.** **None of the direct proxies are on our watchlist** and most fail our criteria (DXYZ/XOVR are concentrated/premium-to-NAV vehicles; SPCE/RKLB/ASTS are not in the book). The **only watchlist-eligible indirect expression is GOOGL** — Alphabet holds a ~7% legacy stake in SpaceX, so a blockbuster mark is a (small, immaterial-to-cap) tailwind/headline beneficiary. This is a *thematic footnote*, not a sizing thesis.

**Verdict: NOT HIGH_CONVICTION.** Reasons: (i) primary source unverifiable; (ii) the cleanest vehicles (DXYZ/XOVR) carry premium-to-NAV + concentration risk and XOVR has actually *underperformed* despite the hype — the "re-rate" may already be partly priced; (iii) buying hyped pre-IPO proxies into an event analysts flag as a potential top is poor risk/reward; (iv) nothing actionable on the current watchlist except a tenuous GOOGL footnote. **Recommend: monitor SPCX listing mechanics (Jun 11–12); do NOT chase proxies. No NIGHT_SIGNAL tag.**

### 2. Macro context — week of June 1–5, 2026

Heavy data week, back-loaded into a Friday jobs print, with a marquee semi earnings mid-week. The whole tape sits at/near all-time highs going in.

| Day | Event | Why it matters to the book |
|-----|-------|----------------------------|
| Mon Jun 1 | **ISM Manufacturing PMI (May)**, S&P Global Mfg PMI final, Construction Spending (Apr). Earnings: HPE | Manufacturing read; soft print pressures cyclicals/energy |
| Tue Jun 2 | **JOLTS Job Openings (Apr)**. Earnings: Palo Alto (PANW), Ulta, Dollar General; CrowdStrike (CRWD) this wk | Labor-demand tell ahead of NFP; software tone-setter |
| Wed Jun 3 | **ISM Services PMI (May)**, ADP (likely). ⭐ **Broadcom (AVGO) earnings AFTER CLOSE** | **AVGO is on our watchlist & at all-time high** — binary event risk; AI-capex bellwether for NVDA/AMD/SMH/AVGO |
| Thu Jun 4 | Jobless claims, trade balance | Secondary |
| Fri Jun 5 | ⭐⭐ **Nonfarm Payrolls / Employment Situation (May), 8:30 ET** | The week's dominant catalyst; sets rate-cut odds into the mid-June FOMC |

**Cross-currents affecting current watchlist:**
- **Tech/QQQ:** QQQ/SPY/SMH at ATHs, RSI mid/high-60s — trend intact but *extended into* a NFP + AVGO-earnings gauntlet. AVGO print (Wed PM) is the AI-capex tell for the whole semi sleeve (NVDA, AMD, SMH, MU). **Headwind = event density + ATH stretch; tailwind = AI-capex momentum (SNOW/DDOG/PLTR/CRDO/AI-power complex still bid).**
- **Energy (XOM/CVX/XLE/USO):** rolling over — all below MA50, USO -12% in 20d, RSI low-50s. Oil-spike/Hormuz thesis is cooling on the tape; the pending CCL/UAL/LUV short basket and SLB/MPC/EQT longs remain in *wait-for-trigger* limbo. NFP-driven USD move is the swing factor.
- **Airlines (UAL/DAL/LUV):** strong (UAL RSI 70, DAL at ATH RSI 71) — i.e., the Hormuz *short* basket is still offside (relief-rallied); DAL long still extended vs its $78–79 pullback trigger. No new action; consistent with existing deferrals.
- **Financials (JPM/GS/BAC/XLF):** mixed — GS at ATH (RSI 75, overbought), JPM/BAC/XLF flat-to-soft. Rate path from NFP is the driver.
- **Seasonality headwind:** June is historically the weakest month in a **midterm-election year** (2026 is one); Street base case is short-term consolidation. Argues for smaller size / waiting for the Friday print.

### 3. Watchlist technical scan — top 3 opportunities flagged for Monday

Full 41-symbol technical pull retained in working notes (price / 52wH-L / %-from-high / RSI / vs-MA50 / vs-MA200 / 5d & 20d returns). Highlights:
- **Overbought — do NOT chase:** SNOW (RSI 92.6, +54% 5d post-earnings), DDOG (85.5), AAPL (84.3, at ATH), LLY (80.5), GS (75.6, ATH). MU (+88% 20d) and AMD (+46% 20d) are parabolic.
- **Weak / falling-knife — avoid:** ADSK (RSI 36, posR 12, below MAs), CEG (-28% off high, below both MAs), HD (posR 16), COTY ($2.13, distressed — M&A watch only).

**Top 3 actionable setups (Monday 2026-06-01):**

1. **GOOGL — dip-in-uptrend (SWING + thematic).** ~$380, only -5.5% off ATH, but **RSI 35.0** (deeply oversold for a name +9.4% above MA50 / +26.9% above MA200, posR 91). RSI that low on an otherwise dominant trend is a classic buy-the-dip. Secondary kicker: ~7% SpaceX stake → SPCX-listing headline sympathy (footnote, not the thesis). *Highest-conviction of the three.* Caveat: broad-tape NFP risk Fri.

2. **SBUX — oversold mean-reversion (textbook SWING / BB layer).** ~$99, **RSI 30.2**, sitting right on a rising MA50 (v50 +0.2%) and +9.9% above MA200. Classic oversold bounce at support — the cleanest fit for the BB mean-reversion SWING engine. Entry trigger: reclaim/hold of MA50 on a daily close; invalidation = decisive MA50 break.

3. **GEV — post-pullback in AI-power secular uptrend (HOLD layer).** ~$968, -15.8% off high, **RSI 38.8**, pulled back to just below MA50 (v50 -3.3%) while still +29.5% above MA200. AI-data-center power thesis intact (Coatue position). Watch **MA50 reclaim (~$1,001)** as the continuation trigger; no near-term earnings landmine.

**Catalyst watch (not an entry):** **AVGO** — at ATH, RSI 57.8 (room), but **earnings Wed Jun 3 after close** = binary. Do not initiate ahead of the print; re-evaluate the reaction for a SWING fade or HOLD continuation. **NVDA** — coiling (RSI 46, above both MAs, -10% off high); watch for a breakout setup, levered to the AVGO read.

**HIGH_CONVICTION setups:** **None this scan.** Whole book is at/near ATHs into a NFP + AVGO-earnings week with bearish midterm-June seasonality — disciplined call is smaller size and let Friday's print clear before adding. GOOGL is the strongest single setup but still sits behind the macro gauntlet.

**Owner:** coordinator (any watchlist/scoring action) / quant-analyst (if any setup is escalated for backtest validation per CLAUDE.md delegation rules).

---
<!-- PENDING_REVIEW | WEEKEND_RESEARCH 2026-05-29 -->

---

## WEEKEND_RESEARCH Canada recession macro (2026-05-29)

**Status:** PENDING_REVIEW — research only, read-only. No orders, no config, no watchlist changes.
**Mode:** weekend off-peak. Proposals for coordinator triage Monday (2026-06-01).
**Data sources:** macro/FX/oil via web search (pulled 2026-05-29/30); watchlist technicals referenced from the §3 technical pull in the prior WEEKEND_RESEARCH block above (yfinance, 2026-05-29). Direct-revenue exposure is directional/qualitative — exact Canada-revenue percentages not individually quantified here.

> **PREMISE CORRECTION (most important finding — read first).** The task premise rests on two assumptions the live data does **not** support. Trading the watchlist off the original framing would be trading a flawed macro picture:
>
> 1. **"Technical recession" is real on the headline but contested.** StatCan (2026-05-29) confirms Q1 2026 real GDP **−0.1% annualized** — but that is a **flat QoQ** print magnified by annualization, on top of a downward-revised −1.0% Q4 2025. Economists are openly pushing back on the recession label; Capital Economics calls it **"trade-induced"** and **"likely already over,"** with **Q2 2026 tracking a solid rebound driven by *rising oil & gas activity.*** This is NOT a clean, deepening-recession signal.
> 2. **The "BoC dovish pivot → widening rate differential" thesis (task items 4) is not the consensus.** The BoC has **held at 2.25% for four straight meetings**; major-bank economists broadly expect a **June 10 HOLD**, and at least one desk flags *hike* risk. Core inflation cooling to 5-yr lows reinforces *some* dovish lean, but the base case is on-hold, not cutting. USD/CAD strength (~1.38, a six-week CAD low, range 1.34–1.38) is **modest, range-bound, and driven more by the Fed's hawkish lean than by BoC dovishness.** There is no aggressive-easing-cycle tailwind to trade.
>
> Net: treat "Canada recession" as a **soft, contested, possibly-already-over growth wobble with a modest CAD-weak / oil-supportive Q2 setup** — not a risk-off macro regime change. This *downgrades* the urgency of every item below.

### 1. Direct Canada exposure (watchlist symbols)

Ranked by materiality of Canadian revenue/operations:

| Symbol | Canada exposure | Direction of recession impact |
|--------|-----------------|-------------------------------|
| **XOM** | **Most material on the book** — majority stake (~69.6%) in **Imperial Oil** (oil sands Kearl/Cold Lake + Canadian refining/retail). | Mild headwind on CAD translation + Canadian volumes; *partly offset* by the Q2 oil/gas-activity rebound that's driving the GDP recovery. Net ~neutral. |
| **CVX** | Oil-sands (Athabasca AOSP ~20%) + Canadian gas. Smaller than XOM. | Same direction as XOM, smaller magnitude. |
| **SLB** | **Direct Canadian OFS revenue** (land drilling/completions) + Canadian E&P-capex sensitivity. | **Most negatively exposed** — see §3. Direct revenue line + thesis both lean on Canadian/intl capex. |
| **MPC** | US mid-con refiner; **consumes Canadian heavy crude (WCS) as feedstock.** | **Beneficiary, not a risk** — see §3/§4. Wide/widening WCS-WTI discount (~$16/bbl in Apr 2026; AER base case ~$12) = cheap feedstock. |
| **HD** | ~180+ Canadian stores; CAD revenue + Canadian-consumer beta. | Mild headwind (translation + discretionary softness), immaterial to total. |
| **SBUX** | ~1,400 Canadian stores; consumer-discretionary read. | Mild headwind — see §5. |
| Minor / negligible | NKE, DAL/UAL (transborder routes), EQIX (Toronto DCs), GEV (Canadian grid customers, e.g. Hydro-Québec) | Immaterial. |
| **Zero direct** | Mega-cap tech (AAPL/MSFT/GOOGL/AMZN/META/NVDA/AMD/AVGO/SMH/MU), JPM/GS/BAC/XLF (US-centric), CEG (US nuclear), EQT (US Appalachia), UNH/LLY/XLV (US healthcare) | n/a |

**Materials:** the book has **no pure materials/miners** — so the classic "Canada recession hits materials" channel has no direct watchlist expression.

### 2. Macro spillover → watchlist technical read

Channels, scored against the *corrected* (soft/contested) backdrop:

- **USD strength / CAD weakness:** real but modest (USD/CAD ~1.38, range-bound). A strong-ish USD is a **mild translation headwind for the mega-cap multinationals** (AAPL/MSFT/GOOGL/etc.) and a **headwind for USD-priced commodities** (reinforces the energy roll-over, §3). It is **not** a regime-level risk-off trigger at these levels.
- **Risk-off rotation:** weakly supported at best — Canada-specific, contested, and the broad US tape sits at/near ATHs (per prior pull: SPY/QQQ/SMH ATHs, RSI mid-60s). To the extent any rotation materializes, it favors the **defensives already on the book (XLV/UNH/LLY)** over the **parabolic high-beta semis (MU +88% 20d, AMD +46% 20d)** flagged as overbought in the prior pull. This *reinforces* the existing "don't chase the parabolic names" call rather than creating a new trade.
- **Lower commodity demand:** **partially contradicted** by the data — the Canadian Q2 rebound is being *led by* oil & gas activity, and WTI 2026 base case ~$68/bbl is a soft-but-stable, not collapsing, oil tape. The energy weakness on our tape (XOM/CVX/XLE below MA50, USO −12% 20d in the prior pull) is better explained by the **Hormuz ceasefire relief / supply-premium bleed** than by a Canada-demand signal.

### 3. Energy thesis check — SLB / MPC / EQT (Hormuz longs)

**Verdict: a Canadian recession WEAKENS the energy *long* trade on net — it does NOT strengthen it.** The Hormuz longs are a **supply-shock** thesis; a recession is a **demand-side negative**. The two partially offset, and the tape already shows the demand/relief side winning (energy rolling over). Critically, **WTI base case ~$68/bbl sits well under the structural frame of the longs' Brent-<$80 invalidation** — the soft-oil macro means these longs are fighting the base case, and a Canada-demand narrative raises the odds of tripping `Brent_below_80_5d`. All three are still `pending_entry`/`pending_pullback` (nothing entered), so this is a **discipline/risk flag, not a position to defend.**

Per name:
- **SLB — most negatively exposed.** Direct Canadian OFS revenue *plus* the capex-lag thesis both weaken if oil stays soft and Canadian E&P trims spend. Recession compounds an already-cooling OFS setup.
- **EQT — least affected, arguably marginally helped.** Thesis is Qatar-LNG/geopolitical (supply), not oil demand. A Canadian recession pressuring AECO gas is marginally supportive for US Henry-Hub competitiveness. But signal score is only 3.5 with explicit binary-regime dependency — stays in wait-for-trigger.
- **MPC — the offsetting beneficiary.** A Canadian recession + rising Canadian production into soft domestic demand keeps the **WCS-WTI discount wide** (~$16/bbl Apr 2026; AER base ~$12), i.e. **cheaper heavy feedstock → wider crack spreads** for a US mid-con refiner. *Caveat:* if the slowdown broadens into refined-product demand, cracks compress — so this is a modest, conditional tailwind, not a green light. MPC is the most insulated of the three.

**Recommendation:** keep SLB/MPC/EQT in wait-for-trigger limbo; **strictly honor the Brent-<$80 / ceasefire invalidations** — the recession backdrop makes a demand-driven trip of those lines more likely. No entry urgency.

### 4. USD-strength beneficiaries on the watchlist

**Honest answer: there is no clean long-USD equity expression on this watchlist, and the premise's mechanism (BoC cutting → differential widens) is not the live setup (BoC on hold).** Manufacturing a "USD play" here would be reaching.

- Mega-cap multinationals (AAPL/MSFT/GOOGL/META/etc.) are **net losers** of a stronger USD (foreign-revenue translation drag).
- Commodities/energy (XOM/CVX/XLE/USO) are **net losers** of a stronger USD.
- **The one genuine, mechanism-grounded USD/CAD beneficiary on the book is MPC** (covered in §3): a weaker CAD cheapens Canadian heavy-crude feedstock for a US refiner. This is the cleanest "Canada-weak" expression available — and it's already on the watchlist via the Hormuz sleeve.
- Defensives (XLV/UNH/LLY) benefit *relatively* in any USD-strong/risk-off tilt, but that's a rotation argument, not a USD-revenue tailwind.

### 5. Impact on the GOOGL / SBUX / GEV Monday setups

The prior block flagged all three as oversold dip-buys and explicitly **declined to tag any HIGH_CONVICTION** into the NFP (Fri Jun 5) + AVGO-earnings (Wed Jun 3) + weak-midterm-June-seasonality gauntlet. The Canada overlay does not change that posture — it mostly **reinforces caution**:

- **GOOGL** (RSI 35, dip-in-uptrend): Canada immaterial to revenue. Strong-USD is a mild translation headwind; risk-off mildly pressures high-multiple tech. **Thesis intact, still the strongest of the three.** Marginal incremental caution only.
- **SBUX** (RSI 30.2, BB mean-reversion): the **one setup the Canada read genuinely touches.** SBUX has direct Canadian store exposure *and* is the most consumer-discretionary-sensitive name of the three — exactly what a North-American consumer-softness read pressures. The technical oversold-bounce trade is still valid, but the **fundamental tailwind is modestly worse.** Tighten invalidation (decisive MA50 break) and prefer smaller size.
- **GEV** (RSI 38.8, AI-power continuation): thesis is **secular AI-datacenter power capex — structurally insulated** from a Canadian cyclical wobble. Modest Canadian grid exposure is immaterial. **Neutral.** Watch MA50 reclaim (~$1,001) per prior block.

### HIGH_CONVICTION setup adjustments

**No new HIGH_CONVICTION *entry* setups from this analysis.** The Canada recession is a soft, contested, possibly-already-over macro wobble — a confirming headwind, not a trade trigger. Tagging the two conviction-level items, both **risk/discipline adjustments, not entries:**

- **`HIGH_CONVICTION_RISK` — energy longs invalidation discipline.** The Canada-recession demand narrative + soft-oil base case (WTI ~$68) materially raises the probability of tripping the **Brent-<$80** invalidation on SLB/MPC/EQT. Action: hold all three at wait-for-trigger; do **not** relax the Brent/ceasefire invalidations. SLB carries the added direct-Canadian-revenue headwind.
- **`HIGH_CONVICTION_RISK` — SBUX setup downgrade.** Of the three Monday setups, SBUX is the only one with a genuine Canada/consumer-discretionary fundamental headwind layered onto the technical oversold bounce. Action: keep as a valid SWING mean-reversion candidate but **smaller size + tighter invalidation**; do not promote toward HIGH_CONVICTION.

**Note for coordinator:** the single most actionable takeaway is the **premise correction** at the top — the book should not trade a "BoC dovish pivot / deepening recession" narrative, because the data shows BoC on hold (June 10) and the recession contested/likely-already-over with an oil-&-gas-led Q2 rebound.

**Owner:** coordinator (any watchlist/scoring action) / quant-analyst (if any item is escalated for backtest validation per CLAUDE.md delegation rules).

**Sources:** [BNN Bloomberg — Q1 GDP technical recession](https://www.bnnbloomberg.ca/business/economics/2026/05/29/canada-slips-into-technical-recession-as-economy-stalls-in-q1-statcan/) · [BOE Report — economists pour cold water on recession talk](https://boereport.com/2026/05/29/economists-pour-cold-water-on-recession-talk-after-canadas-economy-stalls-in-q1/) · [CBC — technical recession](https://www.cbc.ca/news/business/recession-gdp-may-2026-statscan-9.7216352) · [Mortgage Professional — GDP miss & next BoC call](https://www.mpamag.com/ca/mortgage-industry/industry-trends/what-canadas-gdp-miss-means-for-the-next-boc-rate-call/577144) · [Trading Economics — CAD ~1.382, six-week low](https://tradingeconomics.com/canada/currency) · [BOE Report — WCS discount widens as US crude soars](https://boereport.com/2026/04/07/discount-on-western-canada-select-widens-as-us-crude-soars/) · [AER — WCS price/differential 2026 forecast](https://www.aer.ca/data-and-performance-reports/statistical-reports/alberta-energy-outlook-st98/prices-and-capital-expenditure/crude-oil-prices/western-canadian-select)

---
<!-- PENDING_REVIEW | WEEKEND_RESEARCH Canada recession macro 2026-05-29 -->


---
<!-- PENDING_REVIEW | 2026-05-29T22:12:02.862665-04:00 -->
## PENDING_REVIEW defense sector watchlist proposals (2026-05-30)

**Status:** PENDING_REVIEW — research only. NO orders, NO config changes, NO
watchlist.json edits made. Every item below requires **coordinator sign-off**
before any watchlist.json change (per CLAUDE.md hard rules).
**Mode:** off-peak research. **Date:** 2026-05-30.
**Owner:** coordinator (watchlist/scoring action) / quant-analyst (US-prime
scoring already run — see §3 — and any rolling-correlation follow-up).

**Context / thesis under evaluation:** User is long EUAD (European defense ETF)
profitably since the Nov-2024 US election. Thesis: US potentially reducing NATO
commitments / pivoting away from Europe → European nations forced to self-fund
re-armament → European defense names outperform regardless of US political
posture, with a Ukraine tactical-nuke tail as a near-term escalation catalyst.
**Current watchlist has zero defense coverage** — this proposal evaluates how to
add it within Alpaca's tradeability constraints.

> **HEADLINE FINDING (read first).** All six requested European single names
> (Rheinmetall, BAE, Thales, Leonardo, Saab, Kongsberg) trade in the US **only
> as OTC / pink-sheet ADRs** (RNMBY, BAESY, THLLY, FINMY, SAABY, KBGGY).
> **Alpaca does not allow opening new OTC positions**, and watchlist `_criteria`
> explicitly bans OTC. **None of the six are addable or tradeable on the paper
> account.** The cleanest — and essentially only — liquid, Alpaca-accessible,
> watchlist-eligible expression of the European-rearmament thesis is the
> **EUAD ETF** (Cboe BZX-listed), with **SHLD** (Global X Defense Tech, global
> mix) as a more-liquid complementary vehicle. The user's existing instrument
> (EUAD) is therefore the correct one; the question is whether to formalize it
> (plus US primes) on the watchlist.

---

### 1. EUAD analysis — is it the right vehicle?

| Field | Value |
|---|---|
| Name | Select STOXX Europe Aerospace & Defense ETF |
| Issuer | Tuttle Capital Management (Spinnaker ETF Series) |
| Listing | **Cboe BZX** → **Alpaca-tradeable ✓** (US-exchange-listed, not OTC) |
| Inception | 2024-10-22 (≈19 months of history) |
| Index | STOXX Europe Total Market Aerospace & Defense |
| AUM | ~$1.15B–$1.3B (sources differ; verify on issuer fact sheet) |
| Expense ratio | **0.50%** (one data feed shows 0.01% — that is a **glitch**; true ER is 0.50%) |
| Holdings | **~15 names, top-10 ≈ 94% of assets** (highly concentrated): Airbus, Rheinmetall, BAE, Thales, Leonardo, Saab, Rolls-Royce, Safran, Kongsberg |
| 2025 return | **≈ +72.5%** (boom year) |
| TTM | ≈ +19% |
| **2026 YTD** | **≈ –4%** |
| Last quarter | **≈ –15.5%** (consolidation / de-rating after the 2025 run) |

**Read:** EUAD is a *legitimate, liquid, Alpaca-accessible* pure-play on European
aero/defense and is **the right vehicle** given the OTC constraint on single
names. Caveats for the coordinator: (a) **concentration risk** — top-10 ≈ 94%, so
EUAD is effectively a basket of ~10 names (Rheinmetall + BAE dominate the thesis);
(b) **headline-reactive** — any ceasefire/budget-delay/procurement-slip pulls the
whole group; (c) it is **mid-consolidation in 2026** (–15.5% last quarter) after a
parabolic 2025, so it is *not* a momentum entry today. A Nov-2024 entry remains
deeply in profit even after the pullback.

**Holdings-weight discrepancy to verify:** one feed lists top holdings at only
~3.0–3.5% each (Rolls-Royce 3.46%, Leonardo 3.29%, Safran 3.21%, Rheinmetall
3.09%), which is **inconsistent** with "top-10 = 94%, 15 holdings." Coordinator
should pull the issuer fact sheet to confirm true weights before sizing — the
concentration assumption materially affects single-name (Rheinmetall) beta.

**Better / alternative vehicles:**
- **SHLD (Global X Defense Tech)** — global defense-tech, deliberately mixes US
  primes + the European names actually receiving new EU budget. +~15% YTD / +~49%
  TTM, 0.50% ER, **more liquid than EUAD**, US-listed → **Alpaca-OK**. Less "pure
  Europe" but smoother and captures the same rearmament wave. Strong complement.
- **WDEF (WisdomTree Europe Defence)** — less concentrated, wider breadth (UK 31% /
  France 28% / Germany 16%), but **tiny AUM/liquidity** and **US-listing status
  needs verification** before it could pass watchlist `_criteria` (min 500k ADV).
  Do not propose until liquidity confirmed.

---

### 2. European single names — scored, ranked, and tradeability-checked

**Critical column: every one fails the Alpaca / watchlist OTC ban.** Fundamentals
shown for thesis context only — none are executable on the paper account.

| Name | Local | US ADR | Alpaca? | Price / note | 2026 YTD* | Fwd P/E | Rev growth | Consensus |
|---|---|---|---|---|---|---|---|---|
| Rheinmetall | RHM.DE | **RNMBY (OTC)** | **NO** | €1,293 (off €2,008 52wH) | **down** (de-rating) | ~28x | +27%/yr 3yr fcst | **Strong Buy** (18B/3H/0S), PT €1,969 |
| BAE Systems | BA.L | **BAESY (OTC)** | **NO** | — | +16%* | ~21x | mid-single-digit | Buy (10B/6H/2S), PT 2,297 GBp |
| Thales | HO.PA | **THLLY (OTC)** | **NO** | — | +16%* | — | — | Buy-tilt |
| Leonardo | LDO.MI | **FINMY (OTC)** | **NO** | — | +13%* | — | — | Buy-tilt |
| Saab | SAAB-B.ST | **SAABY (OTC)** | **NO** | — | +13%* | — | — | Buy-tilt |
| Kongsberg | KOG.OL | **KBGGY (OTC)** | **NO** | — | +10%* | ~28x | — | Hold/Buy |

\* The +10% to +16% YTD figures are **stale (early-2025 dated)** in available
sources, not current 2026 YTD — and they **conflict** with the sector-level read
that the **Stoxx Europe Aero & Defence index is –1.2% YTD 2026**. Treat the
European single-name YTDs as *directionally "had a huge 2025, consolidating in
2026,"* not as precise current numbers. **Because none are tradeable, precise
single-name YTD/P/E is moot for execution** — exposure is obtained via EUAD/SHLD.

**Ranking for thesis purity (NOT for direct trading — informational):**
1. **Rheinmetall** — most direct Ukraine/ammunition/tank beneficiary; largest
   thesis beta; but most expensively valued and de-rating in 2026 (Q1 miss, +150%
   in 2025 / +400% 3yr already priced in). It is a top EUAD holding → owning EUAD
   = owning Rheinmetall beta without the OTC problem.
2. **BAE** — broadest, cheapest (fwd P/E ~21), steadiest; top EUAD holding.
3. Saab / Kongsberg — Nordic, high-growth, smaller weight.
4. Thales / Leonardo — electronics/radar & Italian; both in EUAD.

---

### 3. US defense primes — scored on the live 6-signal stack (quant-analyst)

Delegated to `quant-analyst` per CLAUDE.md. Source of truth:
`swing_trading_bot_v2.py` `SignalScorer.score_trending()`. Scratch:
`agents/scratch/defense_scorer_20260530.py`.

**Two documentation flags surfaced:**
- **Threshold:** live code is **`MIN_SCORE_TREND = 7.5`** (line 148), not the 7.80
  in CLAUDE.md. Dynamic `contrarian_threshold_bump()` / `execution_threshold_bump()`
  can raise it live — a 7.5–8.0 score may still be rejected. *Coordinator: confirm
  whether CLAUDE.md (7.80) or code (7.5) is canonical and reconcile.*
- **Signal count:** code implements **7 signals, max 11.0**, not "6-signal, 0–10."
  Doc lag, not a bug.

**Data caveat:** Stooq CSVs are **as-of 2026-05-22 (6-trading-day lag)**; today is
2026-05-30. GD's EMA gap is thin enough (1.14 pts) that its state may have changed
— **verify current price before any GD decision.**

| Component | LMT | RTX | NOC | GD |
|---|---|---|---|---|
| **Composite score** | **0.0** | **0.0** | **7.0** | **0.0** |
| Direction | none (EMA unaligned) | none (EMA unaligned) | **SELL** (bearish stack) | none (EMA unaligned) |
| Distance to 7.5 | –7.5 | –7.5 | –0.5 | –7.5 |
| Close (05-22) | $533 | $177 | $556 | $343 |
| RSI | 60.6 | 59.8 | 42.2 | 41.8 |
| ROC-63 | –18.9% | –12.0% | –23.4% | –1.3% |
| EMA20 vs EMA50 | below (gap 26.8 / 4.8%) | below (gap 6.4 / 3.5%) | bearish-aligned | **below by only 1.14 / 0.33%** |
| Triggered? | No | No | No (near short) | No |

**Ranking by proximity to a LONG trigger (the thesis direction):**
- **GD — closest to a long setup.** EMA20 is only 1.14 pts (0.33%) under EMA50; MACD
  histogram rising, ADX 34.6 aligned. BUT even on the EMA cross the projected score
  is ~6.5 (still < 7.5) — it also needs a volume surge (currently 0.49×) OR RSI > 45
  + ROC-63 turning positive. A 2–3 week rally would get there organically. **GD is
  the US name to monitor most closely.**
- **RTX — secondary watch.** 3.5% from EMA cross; MACD already bullish, ADX
  borderline; needs a multi-week move. 3–4 week horizon.
- **LMT — furthest.** Messiest EMA structure (EMA200 sandwiched); ~4.8% gap;
  3–6 weeks of upside needed despite RSI 60.6. (Note: web sources show LMT ≈ +30%
  YTD 2026 — the Stooq composite reads "unaligned" because LMT ran up earlier in
  2026 then pulled back into May, hence the negative ROC-63. Not a contradiction.)
- **NOC — DO NOT ADD for the long thesis.** Score 7.0 is a near-trigger **SHORT**
  (bearish EMA stack, ROC-63 –23.4%, ADX 70.6). Including NOC in a long
  rearmament watchlist would be thesis-contradictory. If anything it is a
  SWING-short candidate, separate from this thesis.

**GD one-line verdict:** worth adding to watchlist for monitoring (closest to a
long trigger of the four) — but expect it will *not* fire immediately without a
volume surge or RSI/ROC-63 recovery on top of the imminent EMA cross.

---

### 4. EUAD vs individual names — instrument-map recommendation & correlation

**For the geopolitical signal module's event→instrument map: use EUAD (primary)
+ SHLD (corroborator), NOT individual European names** — because the individual
names are not executable on Alpaca. Recommended mapping:
- Event node *"European rearmament / NATO 5% spend / US-NATO decoupling"* →
  **long EUAD** (1st-order European defense), **SHLD** as global-defense confirmer.
- Event node *"Ukraine escalation / tactical-nuke tail"* → **long EUAD** (purest
  European-rearmament expression); note this scenario would *also* spike US primes
  short-term, so it is not a clean Europe-only signal — EUAD remains the cleanest
  European leg.

**Correlation (qualitative — exact coefficient NOT computed this pass):**
- **EUAD ↔ Rheinmetall / BAE: very high.** EUAD *is* the basket; Rheinmetall and
  BAE are top holdings. Owning EUAD ≈ owning a diversified slice of exactly these
  names. (This is why single-name access is not needed for the thesis.)
- **EUAD ↔ US primes (LMT/RTX/NOC): positive but decoupling in 2026.** Both carry
  "defense beta," but the 2026 tape diverged hard — EUAD –4% YTD while LMT ≈ +30%,
  RTX ≈ +7%. Rolling correlation has been *falling* as Europe de-rates and US
  re-rates.
- **Follow-up for quant-analyst (if coordinator wants a number):** compute the
  trailing 60/120-day rolling correlation of EUAD daily returns vs (a) RNMBY/BAESY
  OTC ADR returns and (b) LMT / ITA, using EUAD's ~19-month history. Flag: EUAD has
  only existed since Oct-2024, so any long-window correlation is short-sample.

---

### 5. The Trump/Europe divergence thesis — does it help both, hurt US, or create a spread?

**Verdict: it is a structural *relative tilt toward Europe*, not a clean
US-hurt/Europe-help binary — and in 2026 the tape has temporarily run the
*opposite* way.**

- **Helps BOTH in absolute terms.** Trump's NATO-commitment reduction (Pentagon
  cutting ~⅓–½ of strategic-bomber/fighter/naval assets earmarked for NATO crisis
  response; Indo-Pacific/China pivot) is pushing allies to a **5% GDP** defense
  target by 2035 → total Western defense outlays rise → demand floor for *all*
  primes. US primes also retain the Pentagon budget + the China-facing Indo-Pacific
  reallocation.
- **But the *marginal* euro tilts to European suppliers.** Buy-European mandates
  are the crux of the user's thesis and they are **real**: the EU plan targets
  **55% of weapons purchases from European/Ukrainian makers by 2030**, and
  Germany's near-term procurement reportedly routes **only ~8% to US suppliers**
  (down from being one of Washington's biggest buyers). So **incremental European
  budget disproportionately accrues to the EUAD basket**, while US primes lean on
  Pentagon/FMS/Indo-Pacific. This *validates the user's long-Europe structural leg.*
- **Spread-trade opportunity? Yes in theory, but currently offside.** The clean
  expression of the thesis is **long EUAD (overweight European) vs US primes**.
  However, in 2026 the spread has gone the *wrong way for that pair* (EUAD –4%,
  LMT +30%) as Europe consolidates from an overbought 2025 and US primes re-rate
  from being laggards. A "long EUAD / short LMT" pair **today fights momentum**.
  Recommendation: hold the **long-EUAD core** (structural thesis intact), and only
  consider the *relative* overweight-Europe leg once the European consolidation
  shows signs of completing (EUAD basing / momentum turn) — do not chase the spread
  while US primes have momentum.
- **Tactical-nuke / US-supports-Russia tail:** most bullish for European names
  (forced self-sufficiency + sovereignty premium; EUAD is the vehicle), modest
  near-term lift for US primes too, with a *longer-term* risk to US primes' European
  FMS pipeline if buy-European hardens — partially offset by Indo-Pacific demand.

---

### PROPOSALS for coordinator (all require sign-off; nothing added)

1. **ADD `EUAD` to watchlist** — primary, Alpaca-tradeable European-rearmament
   expression; aligns with the user's existing position and fills the zero-defense
   coverage gap. **Layer: HOLD** (secular trend-following) as the core thesis
   vehicle; **SWING** secondarily — the –15.5% last-quarter pullback could set up a
   BB mean-reversion entry once it stops falling. Pre-add checks: confirm ADV ≥ 500k
   and pull issuer fact sheet to resolve the holdings-weight discrepancy (§1).
2. **ADD `SHLD` to watchlist** — more-liquid, global-defense complement that still
   captures European rearmament + US primes in one ticker. Layer: HOLD.
3. **ADD `GD` to watchlist (monitor)** — closest US prime to a long trigger; not
   firing yet (needs EMA cross + vol/RSI/ROC-63 confirmation). **Verify current
   price** (Stooq lag). Layer: SWING/HOLD on trigger.
4. **WATCH `RTX`** — secondary US watch (3–4 week horizon); add if/when EMA cross
   + momentum align.
5. **`LMT` — monitor only** for now (furthest from a long trigger on the stack
   despite a strong YTD; pulled back into May).
6. **`NOC` — DO NOT add for the long thesis.** Technically a near-trigger SHORT;
   route to the SWING-short workflow separately if desired, not to this thesis.
7. **DO NOT add** the six European single names (RNMBY/BAESY/THLLY/FINMY/SAABY/
   KBGGY) — **OTC, non-tradeable on Alpaca, banned by watchlist `_criteria`.**
   Exposure is obtained via EUAD/SHLD.
8. **Doc-debt for coordinator:** reconcile the **7.5 vs 7.80** threshold and the
   **6- vs 7-signal / 0–10 vs 0–11** descriptions between CLAUDE.md and
   `swing_trading_bot_v2.py`.
9. **Optional quant-analyst follow-up:** compute EUAD rolling correlation vs
   RNMBY/BAESY and LMT/ITA (§4) if a hard number is wanted for the instrument map.

**Sources:** [Cbonds — EUAD profile](https://cbonds.com/etf/231811/) ·
[etfdb — EUAD](https://etfdb.com/etf/EUAD/) ·
[247WallSt — European rearmament ETFs (EUAD/SHLD/WDEF)](https://247wallst.com/investing/2026/04/24/european-defense-rearmament-is-reshaping-markets-these-3-etfs-capture-the-shift/) ·
[CNBC — European defense stocks cooling (2026-05-30)](https://www.cnbc.com/2026/05/30/defense-stocks-consolidation-rheinmetall-saab-renk.html) ·
[Simply Wall St — Rheinmetall](https://simplywall.st/stocks/de/capital-goods/etr-rhm/rheinmetall-shares) ·
[Investing.com — BAESY ADR (OTC)](https://www.investing.com/equities/bae-systems-plc) ·
[Alpaca forum — no OTC/PINK support](https://forum.alpaca.markets/t/request-for-support-for-otc-pink-equities/4018) ·
[Courthouse News — €860B EU plan freezes out US contractors](https://courthousenews.com/europes-860-billion-defense-plan-freezes-out-us-contractors/) ·
[Fox News — Pentagon slashes NATO combat commitments](https://www.foxnews.com/politics/pentagon-slashes-nato-combat-commitments-trump-pushes-europe-defend-itself) ·
[TIKR — LMT +30% in 2026](https://www.tikr.com/blog/lockheed-martin-is-up-30-in-2026-heres-whats-driving-the-rally) ·
[NATO — 5% commitment](https://www.nato.int/en/what-we-do/introduction-to-nato/defence-expenditures-and-natos-5-commitment)

---
<!-- PENDING_REVIEW | DEFENSE SECTOR 2026-05-30 -->
_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-05-30T22:51:10.416218-04:00 -->
## PENDING_REVIEW — [HIGH PRIORITY] Schwab live migration checklist

**Status:** PENDING_REVIEW — coordinator sign-off required before ANY config or
live-order-path change (CLAUDE.md hard rule).
**Priority:** HIGH — gates the Alpaca paper → Schwab live transition.
**Date:** 2026-05-31
**Document:** [`docs/schwab_migration_checklist.md`](../docs/schwab_migration_checklist.md)

Comprehensive, code-grounded checklist for migrating from **Alpaca paper (~$100K)**
to **Schwab live (~$5K)**. Documentation only — no code changed. Covers: config
changes (the two-gate `BROKER_MODE`+`TRADING_MODE`, account-suffix tripwire,
hard-coded paper URLs), broker build-out, position sizing at 20x smaller scale,
Schwab-only features, the testing gate, and the cutover/rollback procedure.

**Coordinator must review these blocking findings before any go-live:**

1. **CRITICAL — `SchwabBroker` is missing ~10 methods the live bot calls every
   cycle** (`place_bracket_order`, `submit_oco_order`, `submit_stop_order`,
   `cancel_order_by_id`, `get_open_orders`, `get_filled_orders`,
   `wait_for_qty_available`, `get_option_contracts`, `submit_options_order`,
   `place_bracket_order_simple`). As written, `BROKER_MODE="LIVE"` would
   `AttributeError` on the first SWING entry. Migration is **not** a config flip.
2. **Options blocked live** — the `live_mode_blocked` guard in `options_broker.py`
   silently disables protective puts in LIVE, and the options client would route
   to **Alpaca live**, not Schwab. Decision needed: build Schwab options vs.
   scope phase-1 to equities-only.
3. **Sizing at $5K** — re-sync live equity (default seed is $750;
   `concentration_guard` fallback is **$100K**); the round-to-100-shares skip path
   and the 3% option-premium cap will reject most trades at $5K.
4. **Futures (GC/CL/ES/6J/6S)** — net-new build; full-size margins exceed the
   whole $5K account. Recommend deferring real futures, keeping ETF proxies.

5. **TAX_AWARE flag (added 2026-06-09, rotation-engine design)** — when the rotation engine
   (N-013) is live, `config.py: TAX_AWARE` **MUST flip `False → True`** in lock-step with
   `BROKER_MODE="LIVE"`. On paper it is a no-op; on a taxable Schwab account, leaving it `False`
   silently churns through avoidable capital-gains tax (LTCG shaping + wash-sale gate are disabled).
   Treat as a **blocking go-live step**, not optional. See `agents/design_rotation_engine.md` §7A.6.
   Confirm marginal-rate assumptions (37% short / 20% long; add state/NIIT if applicable) at flip time.

**Owner:** coordinator (config / live-order sign-off). No action is authorized
from this document until the §5 testing gate passes and the §2 build is merged.

---
<!-- PENDING_REVIEW | 2026-05-31T22:12:26.036241-04:00 -->
## NIGHT_REVIEW — Monitoring data-source expansion proposals (2026-06-02)

**Status:** PENDING_REVIEW — research and documentation only. **No new integrations were added; no code, config, or watchlist changes were made.** Each item below is a proposal for the coordinator to approve before any fetcher is built.

**Task:** Identify additional high-value monitoring sources to improve signal quality, focused on the four areas requested: **options flow, dark-pool prints, institutional positioning, and sector rotation.** Prefer free / low-cost APIs. Document only.

**Method:** Read the full `macro_sentinel.py` fetcher stack and `get_signal_block()` wiring to (a) avoid duplicating existing coverage and (b) match the established fetcher contract. API availability and pricing were re-verified via web search on 2026-06-02 (sources listed at the end) because pricing/availability post-dates the model knowledge cutoff.

### What we already have (so proposals don't duplicate it)

- **Options:** `fetch_unusual_options_flow` (yfinance — put/call ratio, vol>3×OI contracts) and `fetch_iv_rank` (self-bootstrapping ATM IV percentile). `UNUSUAL_WHALES_API_KEY` slot exists but is a logged stub only.
- **Short / off-exchange:** `fetch_short_interest` — FINRA **Reg SHO daily short *volume*** (share of tape that printed short). This is **not** dark-pool/ATS volume and is **not** settled short interest.
- **Insider/company:** `EDGARMonitor.detect_cluster_selling` — Form 4 insider clusters via EDGAR full-text search.
- **Macro regime:** `fetch_credit_regime` (HYG/LQD, VIX term structure, DXY), `fetch_fred_indicators`, `fetch_fed_communications`, `fetch_analyst_ratings`.
- **Contract every proposal must follow:** `fetch_xxx(symbols?) -> dict`, file cache via `_load_cache`/`_save_cache` with a TTL, **never raises** (returns empty/neutral default on any failure), emits a `signal`/`flagged` classification, logs a one-line summary, and is registered in `get_signal_block()`'s thread pool with an entry in `_empty_defaults`.

### Proposals — ranked by value ÷ effort

**P1 — Sector Rotation & Relative-Strength panel** `fetch_sector_rotation()` — **GAP: none of this exists today.**
- **Source / cost:** yfinance only (already a hard dependency). **Free, no key, no new dependency.** Highest value-to-effort of the set.
- **What it computes:** trailing relative strength (1m/3m) of the 11 SPDR sector ETFs (XLK, XLF, XLE, XLV, XLI, XLY, XLP, XLU, XLB, XLRE, XLC) vs SPY; the **offense/defense ratio (XLY/XLP)**; **breadth via RSP/SPY** (equal-weight vs cap-weight); and **SMH/SPY** (semis leadership, directly relevant to the AVGO/NVDA/MU/AMD/MRVL sleeve).
- **Signal:** `regime` ∈ {RISK_ON_CYCLICAL, RISK_OFF_DEFENSIVE, NEUTRAL} from offense/defense + breadth, plus a ranked `leaders`/`laggards` list. Lets `trade_decider` confirm whether a candidate sits in a leading or lagging sector — a direct quality filter on entries.
- **Caveats:** none material; it's a derived view of data we already pull. Cache TTL ~1h.

**P2 — Dark-pool / off-exchange volume** `fetch_dark_pool_volume(symbols)` — **GAP: genuine; the closest existing thing (Reg SHO short volume) is a different dataset.**
- **Source / cost:** **FINRA OTC Transparency API** (`developer.finra.org`), which exposes weekly **ATS (dark pool)** and **non-ATS off-exchange** share volume per security. **Free**, but requires a **free FINRA Developer OAuth credential** → new config keys `FINRA_API_CLIENT_ID` / `FINRA_API_SECRET` (coordinator must register the account; do not commit secrets).
- **Signal:** per-symbol **dark-pool % of consolidated volume** and **week-over-week change**. Rising off-exchange share into a rising tape is a classic accumulation tell; a spike with flat/falling price flags distribution. Flag `DARKPOOL_ACCUMULATION` / `DARKPOOL_DISTRIBUTION`.
- **Caveats:** **2–4 week publication delay** (positioning/context signal, not an intraday trigger) and **weekly** granularity. Real-time dark-pool *prints* are paid-only (Unusual Whales) — see appendix. Cache TTL ~12h.

**P3 — Institutional positioning via SEC 13D / 13G / 13F** `fetch_institutional_positioning(symbols)` — **GAP: yes (we only read Form 4 today).**
- **Source / cost:** SEC EDGAR full-text search (`efts.sec.gov`) — **same free, no-key source `EDGARMonitor` already uses.** Optionally the `edgartools` OSS library (MIT) for clean 13F parsing. **Free.**
- **Signal:** recent **13D (activist, >5%)** and **13G (passive, >5%)** filings on watchlist names = timely (~10-day) institutional-interest flag → `ACTIVIST_STAKE` / `NEW_5PCT_HOLDER`. 13F adds quarterly net-buyer/seller counts per name (slow, 45-day lag — context only).
- **Caveats:** 13D/13G are event-driven (often empty); 13F is stale by construction. Reuses the existing EDGAR User-Agent / rate-limit discipline. Cache TTL ~12h.

**P4 — CFTC Commitments of Traders (COT) positioning** `fetch_cot_positioning()` — **GAP: yes; complements `fetch_credit_regime` on the futures/FX side.**
- **Source / cost:** **CFTC Public Reporting (Socrata) API** at `publicreporting.cftc.gov` (CSV/JSON). **Free, no key.** Weekly (Tuesday snapshot, Friday release).
- **Signal:** managed-money vs commercial net positioning and its percentile for **E-mini S&P, WTI crude, natural gas, gold, and the US Dollar Index** — maps directly to the energy watchlist sleeve (XOM/CVX/SLB/MPC/EQT/USO) and to the DXY input already used in `credit_regime`. Positioning at a multi-year extreme is a contrarian regime flag (`POSITIONING_EXTREME_LONG/SHORT`).
- **Caveats:** weekly + a few-day lag; index/commodity-level, not single-stock. Cache TTL ~12h.

**P5 — Gamma Exposure (GEX) / dealer positioning** `fetch_gamma_exposure(symbols)` *(or augment `fetch_unusual_options_flow`)* — **GAP: upgrades the existing put/call read to institutional-grade.**
- **Source / cost:** yfinance option chains — **the same chains `fetch_unusual_options_flow` and `fetch_iv_rank` already fetch.** **Free, no new key.**
- **What it computes:** net dealer GEX per strike (`gamma × OI × 100 × spot² × 0.01`, calls +, puts −, standard "dealers long calls / short puts" assumption) over the nearest ~4 expirations, the aggregate net GEX, and the **zero-gamma / gamma-flip level**.
- **Signal:** **positive net GEX → vol-suppression / mean-reversion regime** (favors the BB/mean-reversion SWING setups); **negative net GEX → vol-amplification / trend regime** (favors the EMA+MACD breakout entry). A regime label that tunes which SWING engine to trust. Cheap add: day-over-day OI change to separate opening from closing flow.
- **Caveats:** dealer-vs-customer side is an assumption, not observable from public chains; index-level GEX (SPX/SPY/QQQ) is far more meaningful than single-name. Treat as regime context, not a per-name trigger.

### Appendix — low-cost paid augmentation (only if the coordinator wants to spend)

- **Unusual Whales** — the `UNUSUAL_WHALES_API_KEY` slot already exists; this is the legit source for **real-time options flow + dark-pool prints** that the free FINRA/yfinance routes only approximate. Best single paid upgrade for P2/P5.
- **Financial Modeling Prep** — free tier **250 calls/day** covers 13F institutional ownership, holders-industry breakdown, and sector/industry performance (cheap fallback for P1/P3).
- **Quiver Quantitative** — ~$30/mo (Hobbyist) adds **congressional trading** + some dark-pool data; novel alpha source not in any current fetcher.
- **Polygon.io** (free 5 req/min) / **Tradier sandbox** (free, delayed) — cleaner raw options chains than yfinance if rate-limiting becomes the bottleneck for P5.

### Recommendation to coordinator

Approve in this order on a free-only basis: **P1 (sector rotation) and P5 (GEX) first** — zero new dependencies, zero keys, both reuse data already in the pipeline. **P4 (COT)** next — free, no key, fills the futures/FX positioning gap. **P3 (13D/13G)** for timely institutional-interest flags. **P2 (dark-pool ATS)** last among the free set because it needs a FINRA developer account/secret and carries a 2–4 week delay. Revisit the paid appendix only if the free approximations prove insufficient after backtest validation per the CLAUDE.md delegation rules.

**Owner:** coordinator (approve/sequence any new fetcher + any config-key changes — note P2 requires new secrets) / quant-analyst (validate that any new signal actually improves OOS quality before it ships to live, per CLAUDE.md).

**Sources (verified 2026-06-02):** [FINRA OTC Transparency](https://otctransparency.finra.org/otctransparency/) · [FINRA Developer API for OTC Transparency](https://www.finra.org/filing-reporting/otc-transparency/finra-developer-api-service-available-otc-transparency-data) · [CFTC COT Public Reporting (Socrata)](https://publicreporting.cftc.gov/stories/s/Commitments-of-Traders/r4w3-av2u/) · [SEC sec-api 13D/13G & 13F docs](https://sec-api.io/docs/form-13d-13g-search-api) · [edgartools (free OSS EDGAR)](https://github.com/dgunning/edgartools) · [FMP Form 13F / pricing](https://site.financialmodelingprep.com/datasets/form-13f) · [Quiver Quantitative API pricing](https://api.quiverquant.com/pricing/) · [GEX calculation reference](https://perfiliev.com/blog/how-to-calculate-gamma-exposure-and-zero-gamma-level/) · [Polygon.io pricing](https://polygon.io/pricing) · [Tradier API getting started](https://docs.tradier.com/docs/getting-started)

---
<!-- PENDING_REVIEW | NIGHT_REVIEW data-source expansion 2026-06-02 -->

---
<!-- PENDING_REVIEW | 2026-06-02T23:49:52.867955-04:00 -->
## CrowdIntel Terminal MCP integration scaffolded (STANDBY)

CrowdIntel Terminal MCP integration scaffolded. Subscribe at
https://crowdintel.xyz/pricing/terminal ($99/mo), get API key, add
CROWDINTEL_API_KEY to config.py, and the fetcher activates automatically.

**What was built**
- `data_sources/crowdintel_fetcher.py` — three alpha tools (insider signals,
  market movers, top-edge wallets), 15-min cache, self-gating on
  CROWDINTEL_API_KEY (returns empty/None + debug log in standby; never crashes).
- `macro_sentinel.get_signal_block()` — new `_run_crowdintel()` helper +
  signal-block keys `crowdintel_insider_signals`, `crowdintel_market_movers`,
  `crowdintel_top_edge_wallets` (empty defaults in standby).
- `mcp_config_template.json` — CrowdIntel MCP server stanza (template only;
  NOT the live .mcp.json).
- `config.py` — CROWDINTEL_API_KEY comment slot (no order paths touched).

**What activates it:** set CROWDINTEL_API_KEY in the environment. No code
change required — the fetcher flips from standby to live on next signal cycle.

**Caveat for reviewer:** the REST base URL and response shapes in the fetcher
are documented-default best-effort and MUST be re-verified against live
CrowdIntel API docs on the day we subscribe (parsing is defensive).

_PENDING_REVIEW — coordinator must approve before subscribing/spending._

---
<!-- PENDING_REVIEW | 2026-06-03 -->
## PLTR Short Thesis

Research-only deep dive (deep-research harness: 5 search angles, 24 sources
fetched, 111 claims extracted, 25 adversarially verified → 21 confirmed / 4
refuted). **No bot/config/watchlist files touched.** All figures anchor to Q1
FY2026 (period ended 2026-03-31) unless dated otherwise. Timelines below are
**derived from concrete dated catalysts in the findings**, not from any assumed
horizon.

**Bottom line:** Of the three vectors, the **AI-valuation-normalization vector
is the highest-conviction short driver and the only one already in motion**.
The government-concentration and European vectors are real but each carries a
strong offsetting counter-narrative that currently runs *against* the short.
This is a conditional short, not a clean one — the dominant risk is timing, and
two of three vectors are partially self-refuting today.

---

### Vector 1 — Government / political concentration (MEDIUM conviction; partly self-refuting)

**Current state (primary SEC filings, high confidence):**
- Total government revenue **$858.4M = 52.6%** of the $1,632.6M quarter. US
  government alone **$687M (~42%)**, now exceeding US commercial ($595M). US
  revenue = 79% of total.
- 10-Q explicitly discloses funding-priority risk: extended federal shutdown
  (Q3 2025), sequestration, lapses in appropriations, and "decreases in
  available government funding... to enforce executive orders and other
  administration priorities."
- **Contract fragility is structural:** many customers (incl. government) can
  **terminate for convenience with <12 months' notice**; noncancelable RPO only
  **$4.5B**, ~39% recognizable within 12 months — small vs. a >$6.5B annualized
  run-rate. Locked-in backlog visibility is thin.

**Bear catalyst:** ~April 14–16, 2026 — 30 Democratic lawmakers (Goldman,
Velázquez, Wyden) sent DHS/ICE an oversight letter demanding every Palantir-DHS
contract since 2020 (values + performance periods), response deadline **April
24, 2026**. Reputational overhang: ICE's Palantir-built ELITE tool (Medicaid
data ingestion) confirmed under sworn testimony (*M-J-M-A v. Wamsley*, OR, ruling
Feb 5 2026); Cato data links ~1-in-5 ICE arrests to Latinos with no criminal
history. Drives advocacy / pension-divestment pressure.

**Timeline (data-derived):** Escalation gate is **whether the April 24 letter
response converts into a binding action** (subpoena, hearing, contract review).
As of research, it is a **minority-party letter — political pressure, not
enforcement.** The key contract anchor, **ImmigrationOS, runs to Sept 2027**, so
the renewal-threat window does not open until the **2027 budget/renewal cycle.**
No near-term revenue catalyst visible.

**Counter-narrative (important):** Revenue mix is shifting *away* from
government — US commercial **+133% YoY** vs. US government **+84%** — so
concentration is **declining, not worsening.** ICE/defense funding is *surging*,
not contracting. This vector cuts against the short today.

---

### Vector 2 — AI valuation bubble (HIGH conviction; already in motion)

**Current state (secondary financial outlets, high confidence on multiples):**
- Late April 2026: **~111x forward P/E, ~77x P/S** (vs. Adobe ~10x). Drifted to
  **~108x P/E, ~65–70x P/S by late May.** Down from **~150x fwd P/E / ~115x P/S
  in mid-Dec 2025** — among the most richly valued large caps ever on P/S.
- **Compression already underway** (the confirming signal): down **~19% YTD by
  late April**, **~26% YTD by mid-May**, ~36% off the **Nov 2025 ATH (~$207).**
  Fell ~5.7% *even after* the Q1 beat — "beating isn't enough" mechanism
  validated.

**Bear catalyst:** A single growth-deceleration print (growth slowing toward
~40%) or a broad AI-capex pullback. Citi cut $260→$210 in April 2026 *purely on
multiple compression* (kept Buy, raised estimates) — i.e. derating independent
of fundamentals.

**Downside math (medium confidence — bear-case opinion, not primary):** ~50%
if AI sentiment normalizes. Motley Fool **~$103.50 (~51% down**, 50x normalized
2027 EPS); Jefferies Underweight **$70**. Wide dispersion vs. consensus ~$184.

**Timeline (data-derived):** Already active and the **fastest-moving vector** —
re-rates on the **quarterly earnings cadence** (each print is a binary multiple
event) and on macro AI-sentiment shifts, not a fixed future date. No multi-
quarter wait required for this vector to express.

**Counter-caveat (timing risk is real):** Citi **reversed** the cut back to
**$225 on May 7, 2026** citing accelerating US AI demand — so the compression
narrative *partially reversed* post-Q1. Shorting an expensive-but-accelerating
name is a momentum/timing trap.

---

### Vector 3 — European sovereignty (LOW-confidence bull narrative → bear by omission)

**Current state:**
- International revenue only **~$351M (~21.5% of total)**; European-specific is a
  subset of that (rest = Asia/ME), so materially smaller.
- The **Q1 2026 press release contains ZERO mentions** of Europe / EU / NATO /
  "sovereign" / international wins (grep-confirmed on the primary 8-K) — all
  growth disclosure is US government + US commercial. The EU-sovereignty *bull*
  pitch is **not visible at the headline-disclosure level.**

**Bear catalyst (lower-confidence sources — blog/secondary, did NOT clear
verification, flag for reviewer):** Signals that Europe is actively *excluding*
US vendors: a report that **Switzerland ended a Palantir contract over data-
sovereignty risk (Feb 2026)** and that **Germany's BfV bought a European
Palantir alternative** (heise). Treat as leads to confirm, not established fact.

**Timeline (data-derived):** No dated contract catalyst surfaced. This vector is
**slow-burn / structural** — would materialize over EU procurement cycles
(multi-year) via sovereignty-driven vendor exclusion, with no single near-term
trigger identified.

**Caveat:** Absence in *this press release* ≠ absence of EU traction — the CEO
letter, investor deck, and 10-Q were not fully searched (see open questions).

---

### What would technically CONFIRM the short
- **Chart:** Sustained break below the post-ATH structure — loss of the ~$130s
  area and failure to reclaim; continuation of the lower-high pattern off the
  Nov 2025 ~$207 ATH. (Confirm levels live before acting — figures are point-in-
  time April/May 2026.)
- **Valuation trigger:** A guidance/growth print **decelerating toward ~40%**, or
  an analyst-driven derating leg (another Citi-style cut that, unlike May 7,
  *holds*).
- **Catalyst event:** April 24 oversight letter escalating to binding action
  (subpoena/hearing/contract review); a broad AI-capex pullback; concrete EU
  sovereign-exclusion award going to a non-US vendor.

### What would INVALIDATE the short
- US commercial continuing to compound >100% YoY (mix shift keeps de-risking the
  government vector).
- Multiples re-expanding on accelerating AI demand (the May 7 Citi reversal is
  the template).
- Government revenue *growing through* the political scrutiny (Q3 2025 shutdown
  did not visibly dent the +84% US-gov growth).
- Reclaiming prior highs / making a new ATH.

### Signals to monitor (for periodic revisit — no action now)
- **Next earnings print** — growth rate vs. ~40% deceleration line; post-print
  multiple reaction.
- **Forward P/S / P/E trend** — re-expanding (invalidates) vs. compressing
  (confirms).
- **US commercial vs. US government YoY spread** — narrowing would revive the
  concentration vector.
- **April 24 letter follow-through** — letter → subpoena/hearing = escalation.
- **EU procurement headlines** — confirm/deny the Switzerland & BfV leads;
  watch for sovereign awards excluding US vendors.
- **ImmigrationOS (to Sept 2027)** — renewal-cycle clock for the gov vector.

### Reviewer notes / data hygiene
- **4 claims were REFUTED in verification — do NOT rely on:** (a) Prospect.org
  tying federal expansion to reversible Trump-admin surveillance policy; (b)
  InsiderFinance ">100x forward P/S"; (c)+(d) two alcapitaladvisory.com DCF /
  multiple figures (the ~$145 base / ~$75 bear DCF and the 130x/18x framing).
- **Confidence split:** segment mix, RPO, termination terms, congressional
  letter = primary/high. Valuation multiples & price action = secondary/high.
  ~50% downside magnitude = medium (bear-opinion, not primary). EU-exclusion
  leads = blog/unverified.
- **Open questions:** (1) actual EU/sovereign pipeline in CEO letter / deck /
  10-Q (not searched); (2) did Q3 2025 shutdown cause any realized revenue hit;
  (3) the true "normalized" multiple/target if sentiment reverts (dispersion
  $70–$184); (4) did DHS comply with the April 24 letter and did scrutiny
  escalate.

_PENDING_REVIEW — research only; coordinator must approve before any watchlist
or position action. Per Hard rules, PLTR is NOT to be added to watchlist.json
from this task._

---

## OBAI Moonshot Research (2026-06-03)

**Status:** PENDING_REVIEW — research only, read-only. No orders, no config, no
watchlist changes. Proposal for coordinator triage.
**Coordinator context:** "CEO has a good track record but thin. May be a moonshot
candidate." → **The 'thin track record' premise is contradicted by the evidence
(see Q2).** The CEO's record is NOT thin; OBAI's *balance sheet and runway* are.
**Method:** deep-research harness — 6 search angles, 23 sources fetched, 103 claims
extracted, 25 adversarially verified (3-vote, kill on 2/3 refute) → 24 confirmed,
1 killed. Identity/listing/financials/float anchored to PRIMARY SEC filings (10-K,
10-Q, S-1, 424B5, Form 3; CIK 1756064). Growth/bull narrative is ENTIRELY
company-issued PR on unsigned, conditional deals — treat as "per company,"
never as realized revenue.
**Time-sensitivity caveat (severe):** distressed sub-$1 microcap; price, cap,
float, cash, and 52-wk low move materially day-to-day (52-wk low drifted $1.05 →
~$0.44 during the research window). Re-pull all price/volume/cash figures LIVE
before any action.

### Q1 — What is OBAI? Sector / stage
Our Bond, Inc. (legal entity **TG-17, Inc.**), NYC, founded 2017, ~52 employees.
**AI-enabled personal-security software/services** (not biotech/fintech): a mobile
app + 24/7 human "Personal Security Agents" in "Bond Command Centers" that detect
risk, deter threats, and orchestrate first responders. **Commercial-stage**
(revenue-generating, 40+ B2B customers in retail/telecom/financial/pharma, ~28
countries, ~1.28M service requests handled) — not pre-product. Went public via a
**Nasdaq direct listing on 2026-02-04** (resale registration; company sold no
shares, raised no cash — i.e. NOT a capital-raising IPO).

### Q2 — CEO background & the "thin" framing
Founder/CEO **Doron Kempel** holds a concentration of titles (Founder, President,
CEO, Treasurer, Secretary, Director; Amit Hod is CFO). **TWO verified prior M&A
exits:** founded **SimpliVity → acquired by HPE for ~$650M (Feb 2017)**;
co-founded **Diligent Technologies (2003) → acquired by IBM for ~$200M (Apr 2008,
terms undisclosed; estimates $165–200M).** SimpliVity→HPE corroborated by HPE's
SEC 8-K + trade press; Diligent→IBM by SEC filings/Network World/Mergr.
**This is a genuine, verifiable founder pedigree — not thin.** What is actually
"thin": (a) the *original S-1 omitted his bio* (likely the source of the
"thin" impression — a refuted claim in verification, NOT a real gap in his
record); (b) OBAI's own balance sheet, runway, and the verifiability of its
growth claims.

### Q3 — Business fundamentals
- **Revenue:** company frames "~$10M" annual; Q1 2026 revenue **$2.3M (+4.36%
  YoY)**, annualizes to ~$9.2M. The "~$10M" is company framing, not audited
  trailing. Growth is **modest**, not hypergrowth.
- **Burn / balance sheet (the disqualifier-grade problem):** FY2025 net loss
  **~$10.5M**; cash **$0.6M at 2025-12-31** (then financed up to) **$3.8M at
  2026-03-31**; Q1 net loss ~$6.7M; ~$1.47M/mo operating cash use → **~2–3
  months runway** at Q1 burn. **Explicit going-concern doubt** in both the 10-K
  and Q1 10-Q; **stockholders'/working-capital deficit**; management states it
  needs substantial additional capital. Historically raised ~$42M (Reg D by 2019),
  claims ~$70M (PR: >$100M) total platform investment.
- **Market size / moat:** addressable market only framed qualitatively (B2B
  across sectors + new gov channel). Moat is **self-asserted** ("world's first
  AI-powered preventative personal security platform") — **not independently
  substantiated.** Treat as marketing, not a verified competitive advantage.

### Q4 — Moonshot thesis (what has to go right for 5–10x)
At a **~$12–13M market cap**, the asymmetry is real on paper. All catalysts are
**company-sourced, forward-looking, conditional, on UNSIGNED agreements:**
1. **Anchor enterprise deal.** Completed a one-year **paid** pilot with one of the
   world's largest employers (~1M US employees, unnamed). A proposed broader
   US-workforce rollout — *if signed* — would be Bond's largest deployment and
   **could generate >$10M/yr** revenue.
2. **B2G2C government channel.** Four international cities preparing to launch Bond
   for residents; **$2–6M ARR potential** assuming 10–30% resident adoption.
3. **Founder credibility** (Q2) as execution signal.
**Mechanism:** a *single signed* enterprise or government deal at these scales,
against a ~$12M cap, is what could drive a 5–10x re-rate. Directionally sound but
**entirely contingent on execution that has not occurred.**

### Q5 — Key risks that kill the thesis
- **Going-concern doubt + ~2–3 month cash runway** → dilution-or-die.
- **Heavy dilution overhang vs a microcap float:** 9.0M warrants (strikes
  $1.25–$4.50, exp. 2027) + convertible Series C/D preferred (Series D conv.
  $2.0265) + an equity line (Ascent Partners, originally $300M, amended down to
  $50M) + Maxim shares. Distress is visible in the **May 2026 warrant action:
  ~16.3M warrants cancelled (incl. 15.99M at $12.35) and a tranche repriced as low
  as $1.25** — signaling collapse far below earlier expected pricing.
- **~98–99% price collapse** from the $38.50 debut high to ~$0.44–0.56.
- **Controlled-company governance:** insiders >50% voting power; minimal minority
  protection. (Note: a "96.45% voting control" figure circulated but was REFUTED
  1-2 in verification — do not rely on it; "controlled company, >50%" is the
  confirmed framing.)
- **Bull case = unsigned, anonymous-counterparty PR**, and the market reaction to
  these very announcements was sharply **negative (-12% to -44%)**.
- **Thin liquidity** makes EXIT (not just entry) hard at size — see Q7.

### Q6 — Short-term catalyst vs multi-year hold
There ARE discrete near-term binaries (signing of the >$10M anchor rollout; first
B2G2C city launch; any financing that resolves going-concern) — so it is **event-
driven, not purely a multi-year hold.** BUT the dominant near-term "catalyst" is
existential: **a dilutive capital raise within ~2–3 months is near-certain.** The
runway forces a financing before the bull catalysts can plausibly land, so the
likely sequence is dilution *first*, deal-signing *maybe later*.

### Q7 — Liquidity / float / Alpaca tradability
- Float **~14.28M shares** vs ~20.67M outstanding (2026-03-31); **non-affiliate
  public float only ~$6.72M** (per 10-K cover). 20-day avg volume ~1.0M shares;
  **~$0.5M typical daily dollar volume.** Price ~$0.44–0.56.
- **Tradeable on Alpaca?** It IS Nasdaq-listed (not OTC — clears the
  [[alpaca_no_otc]] constraint). BUT it is a **sub-$1 distressed microcap** with
  ~$0.5M/day dollar volume and >50% insider lock-up. Even "modest size" faces
  **real slippage on entry and especially on exit** — a few thousand dollars can
  move the print. Position sizing must be lottery-ticket-small if pursued at all.

### Q8 — Does it fit the MOONSHOT layer?
**Partial / poor fit on the layer's defined shape.** MOONSHOT per CLAUDE.md =
*synthetic / pairs*. OBAI offers **no cointegrated pair** and, per
[[research_pairs_altdata_options]], Alpaca's options constraints (no naked
writing) preclude a synthetic structure — so this could only be a **pure
high-conviction directional long**, which sits outside the layer's
synthetic/pairs mandate. The asymmetric-upside criterion is met (real 5–10x math
at a $12M cap), but it pairs with **near-total, structurally-driven downside**
(going-concern + forced dilution), not the "capped-loss lottery ticket" the
MOONSHOT sleeve is built around.

> Note on [[feedback_score_governs]]: thin float alone is a *caveat*, not a
> disqualifier. The disqualifier-grade items here are **going-concern doubt +
> ~2–3 month runway + dilution overhang** — existential balance-sheet risk, not
> mere liquidity friction.

### Preliminary verdict: **PASS in current form** (lean), with a conditional re-look
Do **not** add to watchlist.json now. The CEO pedigree is genuine and the cap is
small enough for real asymmetry, but the company is a going-concern, ~2–3-month-
runway microcap whose entire bull case rests on unsigned, anonymous-counterparty
projections, with a near-certain dilutive raise ahead and liquidity too thin to
exit cleanly. Risk/reward is a binary lottery ticket with a high probability of
permanent capital loss — not a MOONSHOT-sleeve fit as defined.

**Re-classify to a speculative micro-size MOONSHOT-long candidate ONLY IF all of
the following resolve favorably** (these are the "needs more data" gates):

1. **Is the >$10M/yr anchor rollout actually SIGNED** (not "in discussions")?
   Single largest swing factor; currently unconfirmed.
2. **Has runway been extended past ~2–3 months** via a closed financing (Ascent
   equity-line draw / preferred), and is the **going-concern doubt resolved**?
3. **Live float, daily dollar volume, and bid/ask spread today** — what size can
   actually be entered AND exited without material slippage given the lock-up?
4. **Fully-diluted share count post-May-2026** — how much of the 9M warrants /
   Series C/D / equity line has converted vs the ~20.67M outstanding?

If (1) signs AND (2) closes the going-concern gap, the thesis flips from
"dilution-or-die" to a fundable event-driven long, and a lottery-ticket-sized
position would warrant a fresh score. Until then: **monitor, do not add.**

**Suggested next research (resolves the uncertainty above):** pull the latest
8-K/10-Q for deal-signing and financing confirmation; live quote/float/volume
re-pull; fully-diluted share-count reconstruction from the 424B5 + warrant/
preferred schedules.

**Sources (verified):**
[10-K (SEC CIK 1756064)](https://www.stocktitan.net/sec-filings/OBAI/10-k-our-bond-inc-files-annual-report-860329b809a6.html) ·
[Q1 2026 business update / 10-Q](https://www.stocktitan.net/news/OBAI/bond-provides-business-update-and-reports-2026-first-quarter-2c3qqpe3omgs.html) ·
[424B5 (direct listing / warrants / equity line)](https://www.sec.gov/Archives/edgar/data/0001756064/000149315226021188/form424b5.htm) ·
[S-1 (resale registration)](https://www.stocktitan.net/sec-filings/OBAI/s-1-our-bond-inc-files-ipo-registration-statement-92b25f48f663.html) ·
[Paid-pilot / >$10M rollout PR](https://www.gurufocus.com/news/8615492/bond-advances-toward-its-largest-enterprisewide-deployment-to-date-following-successful-paid-pilot-with-one-of-the-worlds-largest-employers) ·
[B2G2C government-channel PR](https://www.stocktitan.net/news/OBAI/bond-expands-its-routes-to-market-to-include-government-partnerships-7yl4asp2mvsc.html) ·
[Doron Kempel (Wikipedia — prior exits)](https://en.wikipedia.org/wiki/Doron_Kempel) ·
[stockanalysis.com (profile/float)](https://stockanalysis.com/stocks/obai/company/)

**Owner:** coordinator (any watchlist/scoring action) / quant-analyst (if escalated
for backtest/sizing validation per CLAUDE.md delegation rules).

---
<!-- PENDING_REVIEW | OBAI Moonshot Research 2026-06-03 -->

---

## KAIZEN-001 [HIGH] — Register pending-exits scheduled task + drain queue

**Added:** 2026-06-03 by coordinator

`data/pending_exits.json` has 4 unexecuted EXIT signals (DDOG puts, SPY put, AAPL×18 puts, AAPL hedge-release), oldest from 11:01 today. `execute_pending_exits.ps1` runs manually only — `batture-pending-exits` task was never registered.

**Tasks:**
1. Read `data/pending_exits.json` and log what's queued.
2. Register the scheduled task: `schtasks /create /tn "batture-pending-exits" /tr "powershell -File C:\Users\kewjr\BattureBot\execute_pending_exits.ps1" /sc MINUTE /mo 10 /st 09:30 /et 16:00 /f` (requires elevation — flag for coordinator if blocked).
3. Run `execute_pending_exits.ps1` once to drain any stale items (check broker state first — do NOT close anything that's already closed).
4. Log results to agent_execution_log.md.

**Owner:** coordinator sign-off required before step 3 (order execution path).

---

## KAIZEN-002 [HIGH] — Add cache to FIRMSMonitor.detect_anomalies()

**Added:** 2026-06-03 by coordinator

`macro_sentinel.py` — `FIRMSMonitor.detect_anomalies()` re-downloads the full 7-day global MODIS fire CSV every cycle (~5 min). Data updates 2-3x/day. No cache present despite every sibling fetcher using `_load_cache`/`_save_cache`.

**Fix:** Wrap the download in `_load_cache`/`_save_cache` with `ttl=3600`. Pattern is identical to the ADS-B and AIS fetchers in the same file.

**Validation:** Run `python -c "from macro_sentinel import MacroSentinel; m=MacroSentinel(); import time; t=time.time(); m._run_firms(); print(f'first: {time.time()-t:.1f}s'); t=time.time(); m._run_firms(); print(f'cached: {time.time()-t:.1f}s')"` — second call should be <0.1s.

Do NOT modify config.py.

---

## KAIZEN-003 [HIGH] — Add cache to fetch_news_sentiment()

**Added:** 2026-06-03 by coordinator

`macro_sentinel.py` — `fetch_news_sentiment()` fetches 5 RSS feeds every cycle with no cache. Only fetcher in the file without TTL protection. Its 30-min velocity window means a 900s TTL loses zero signal quality.

**Fix:** Add `_load_cache`/`_save_cache` wrapper with `ttl=900`. Same pattern as KAIZEN-002.

**Validation:** Same timing test as KAIZEN-002 but targeting `_run_news_sentiment()`.

Do NOT modify config.py.

---

## KAIZEN-004 [MED] — Fix night queue append duplication

**Added:** 2026-06-03 by coordinator

`agents/agent_night_queue.md` has 272 PENDING_REVIEW items vs 2 completed. 120 of 142 headers (85%) are byte-identical "Pre-Earnings Signal Surfacing" blocks re-appended every 15-20 min since 2026-05-29 — appends instead of upserts.

**Tasks:**
1. Find the script/agent runner that appends to this file and add a dedup guard: before appending a block, check if a matching `<!-- PENDING_REVIEW | <title> -->` footer already exists; if so, skip.
2. Archive the duplicate pre-earnings blocks: move them to `agents/archive/pre_earnings_dupes_20260603.md` and leave one canonical copy.
3. Log the fix.

Do NOT modify config.py.

---

## KAIZEN-005 [MED] — trade_decider payload optimization

**Added:** 2026-06-03 by coordinator

Three token-burn issues in `trade_decider.py`:
1. **Dated catalysts in cached prompt** — time-boxed events (e.g., "COMPUTEX Jun 3-4") are baked into the system prompt, busting the prompt cache on every edit. Move to a per-cycle `current_catalysts` field instead.
2. **`indent=2` on signal block JSON** — ~25-40% token overhead. Change to `separators=(',', ':')` (no whitespace).
3. **Raw arrays in payload** — ADS-B contacts (312 items), AIS vessels, 50-headline arrays are shipped raw where the prompt only uses counts/summaries. Replace with pre-summarized fields (e.g., `"adsb_count": 312, "adsb_top_5": [...]`).

**Validation:** Measure `len(json.dumps(signal_block))` before and after. Target ≥30% reduction. Run full test suite after. Do NOT modify config.py.

---

## KAIZEN-006 [MED] — Add model_used to trade_log; evaluate Opus cutoff

**Added:** 2026-06-03 by coordinator

`trade_decider.py` calls Opus when score ≥9.0 but `data/trade_log.jsonl` has no `model_used` field — impossible to audit cost vs decision quality.

**Tasks:**
1. Add `model_used` field to the trade_log entry written by `trade_decider.py`.
2. After 5+ days of data: run a cost/quality analysis — do Opus decisions outperform Sonnet decisions at the margin? Report to coordinator as a backtest proposal.
3. As a near-term proxy: re-run the score distribution (null-safe) and report the percentage at ≥9.0 vs ≥9.2 to help coordinator decide whether to nudge the threshold.

Do NOT modify config.py or the Opus escalation threshold without coordinator approval.

---

---

## KAIZEN-007 [HIGH] — Build WHEEL simulation in backtester.py

**Added:** 2026-06-03 by coordinator (coordinator-approved 2026-06-03)

No WHEEL simulation exists in `backtester.py`. This blocks all KAIZEN gating for the wheel layer — the agent_wheel agent cannot validate any parameter proposals because there's no backtest gate.

**Tasks:**
1. Read `wheel_layer.py` to understand the WHEEL logic (CSP entry, exit, P&L tracking)
2. Read `backtester.py` to understand where HOLD/MOONSHOT layers are simulated
3. Add a `_simulate_wheel` method to `backtester.py` that:
   - Iterates the calendar like the SWING/HOLD simulators
   - Uses `WheelLayer.evaluate_entry()` to decide whether to enter a CSP each cycle
   - Tracks premium collected, assignment risk, P&L
   - Outputs per-trade records in the same format as SWING/HOLD
4. Wire `_simulate_wheel` into the main backtest loop
5. Run a walk-forward backtest: `python backtester.py --walkforward` and confirm WHEEL metrics appear in output
6. Run full test suite: `python -m pytest tests/ -x -q 2>&1 | tail -10`
7. Log results to `agents/agent_wheel_log.md`

**Scope note:** This touches `backtester.py` strategy logic — coordinator-gated per KAIZEN.md. Coordinator has approved this task.

**Owner:** agent_wheel + agent_codebase collaboration

---

---

## HORMUZ-SIGNAL-001 — Hormuz thesis confirmed HIGH confidence (2026-06-03 FT)

**Added:** 2026-06-03 by coordinator

FT article confirms all three HIGH-confidence trigger conditions from `logs/hormuz_trade_scan.md` are now met:
1. ✅ Physical Strait disruption confirmed — Hormuz closed, tanker rerouting observable
2. ✅ WTI at $96.17 (>$95 threshold); Brent higher
3. ✅ SPR releases active: 50mn barrels released, 172mn barrels authorized

**New risk from article:** Political ceiling — midterms in November create strong incentive for Trump to end war before summer ends. Exit trigger should NOT wait for verified ceasefire if ceasefire headlines emerge repeatedly.

**Tasks for overnight agents:**
1. Check XOM, CVX, XLE, USO signal scores in `data/signal_cache.json` — are any above 7.80 entry threshold?
2. Check US crude inventory EIA data for confirmatory divergence vs the 22-year low reported
3. Review exit conditions in `logs/hormuz_trade_scan.md` — propose tightening the SPR exit trigger from "100M barrels coordinated release" to "50M+ barrels released AND Trump makes verified peace statement" given the political dynamics
4. Flag any existing bot positions in energy names with current P&L and stop levels

**Note:** Structural throughput data (EIA inventory, SPR drawdown rate, export volume) > political signals. Act on data confirmation, not Trump statements alone per standing signal hierarchy.

**COORDINATOR APPROVED (2026-06-04):** Exit-trigger rewrite is approved and applied to `logs/hormuz_trade_scan.md` §6 (Rev 4). Trade reframed from "war premium" to "supply-deficit": ceasefire/Hormuz-reopening headlines are NOT exit signals — Gulf production recovery takes 9-12 weeks (Kuwait Petroleum MD) and cargo flows normalize over weeks (Maersk CEO) regardless of any deal. New rule set: HOLD THROUGH the ceasefire dip and ADD on >5% / strong-add on >10% verified-ceasefire selloffs; the single TRUE exit trigger is 3+ consecutive weeks of EIA crude inventory builds after Hormuz reopens (supersedes the Task-3 "100M→50M+verified-statement" proposal — political statements are now explicitly the lowest-confidence tier and not an exit). Reserves runway math captured in the doc (US inventory 1.57bn bbl, ~10.6mn bbl/wk draw, ~122mn bbl SPR authorization left → ~1.44-1.47bn bbl floor by recovery).

Live signal scores checked 2026-06-03 close (via `SignalScorer.score_trending`, threshold 7.80): **CVX 8.0 ABOVE** (MACD cross + rising hist) · **XOM 6.0**, **USO 6.0** (ROC-63 +53.8%), **XLE 6.0** — all below threshold. Note: `signal_cache.json` does not store per-ticker scores (it is a macro/intel cache keyed by event type, with the four names present only in its `symbols` watch-list array); scores were computed live instead.

---

---
<!-- PENDING_REVIEW | 2026-06-03T22:13:28.139405-04:00 -->
## SCREWWORM-SIGNAL-001 — New World screwworm confirmed Texas (2026-06-03)

**Added:** 2026-06-03 by coordinator

**Reuters confirmed:** NWS found in La Pryor, TX calf (~30mi from Mexico border). USDA activated personnel. This is NOT unconfirmed — confirmed case as of June 3 evening.

**Signal hierarchy assessment:** USDA government data (structural throughput tier) > cattle market reaction > political statements.

**Direct market implications:**
- US cattle herd exposure → live cattle / feeder cattle futures spike likely at open
- Beef prices already elevated; screwworm compounds food inflation picture
- USDA border/inspection protocols likely to tighten → trade friction with Mexico
- If outbreak spreads, potential 1980s-style eradication campaign (cost: tens of billions)

**Watchlist relevance (bot scope — equity names):**
- No direct cattle plays currently on watchlist
- Potential adds to research: CAG, TSN, HRL (meat processors — input cost headwind), MCD, YUM (restaurant chains — beef cost pressure)
- MPC, PSX (refiners) — animal fat/tallow inputs may be affected if herd culling occurs
- Inflation pass-through compounds Hormuz oil signal → stagflation risk elevated

**Tasks for overnight agents:**
1. Score TSN (Tyson), HRL (Hormel) as potential SHORT candidates — rising input costs, compressed margins
2. Score MCD, YUM as potential SHORT candidates — beef cost pass-through lag
3. Check if any current positions are affected (AAPL long is not; energy positions would benefit from continued inflation)
4. Flag this as a macro_sentinel signal input: food inflation vector now has two independent drivers (Hormuz oil + screwworm beef)
5. Note: this is a STRUCTURAL signal (USDA confirmed data), not a headline. High credibility.

**Exit/monitor conditions:**
- USDA announces eradication success (multi-week horizon minimum)
- Outbreak contained to single county
- Mexico screwworm barrier holds / no secondary cases

---

---
<!-- PENDING_REVIEW | 2026-06-03T22:30:49.252624-04:00 -->
## SIGNAL-COVERAGE-AUDIT-001 — Verify screwworm signal was auto-detected

**Added:** 2026-06-03 by coordinator

Reuters confirmed NWS screwworm in Texas at ~18:00 ET on 2026-06-03. Coordinator was not informed by agents — user had to paste the article manually. This is a coverage gap if true.

**Tasks for agent_macro:**
1. Check `logs/signal_cache.json` for any entry containing "screwworm", "NWS", "USDA", "cattle" from today (2026-06-03 after 18:00 ET)
2. Check `logs/agent_macro_runner.log` for any agricultural signal detection today
3. Check whether GDELT fetcher (`data_sources/gdelt_fetcher.py` or similar) covers USDA press releases and agricultural events
4. Check whether any RSS feed in macro_sentinel covers USDA, APHIS, or agricultural commodity news
5. If the signal was NOT in cache: identify which fetcher should have caught it and propose adding USDA/APHIS RSS feed or EIA/USDA commodity news endpoint

**Expected outcome:** Either confirm the signal was already in cache (agents just hadn't surfaced it to coordinator yet), or identify the coverage gap and add the appropriate data source.

**Priority:** HIGH — if a $1.8B economic shock at the US border can slip through undetected, the macro signal pipeline has a blind spot.

---

---

## KAIZEN-008 [HIGH] — Add major financial/commodity news feeds to macro_sentinel RSS

**Added:** 2026-06-03 by coordinator

Current `_RSS_SOURCES` in `macro_sentinel.py` (lines 1184-1188) only covers: Al Jazeera, NHK World, GDACS, Defense One, Breaking Defense. No financial wire services. A confirmed USDA screwworm outbreak in Texas with $1.8B economic impact estimate went undetected.

**Fix:** Add these RSS feeds to `_RSS_SOURCES`:
```python
("Reuters Business",   "https://feeds.reuters.com/reuters/businessNews"),
("Reuters US",         "https://feeds.reuters.com/Reuters/domesticNews"),
("AP Business",        "https://rsshub.app/ap/topics/business"),
("USDA News",          "https://www.usda.gov/rss/home.xml"),
("USDA APHIS",         "https://www.aphis.usda.gov/rss/newsreleases.xml"),
("Cattle Futures",     "https://www.cattlenetwork.com/rss.xml"),
```

Verify each URL resolves before adding. If any is paywalled or 403s, find the open equivalent. Reuters feeds are typically open RSS.

This is a **self-apply** fix per the expanded KAIZEN.md self-apply lane (caching/fetcher improvements). Implement directly, run tests, restart macro_sentinel if needed.

**Validation:** After adding, run:
```python
python -c "from macro_sentinel import MacroSentinel; m=MacroSentinel(); r=m._run_news_sentiment(); print(f'Sources: {len(r)}')"
```
Count of sources should increase. Check that Reuters articles appear in the returned items.

---

---

## META-KAIZEN-001 — Add signal coverage gap audit to agent_macro standing scope

**Added:** 2026-06-03 by coordinator

**Problem:** Major market-moving events (USDA screwworm confirmation, $1.8B economic impact) are not being surfaced by agents. The macro agent maintains existing data sources but doesn't audit for coverage gaps.

**Fix:** Add a standing recurring task to `agent_macro`'s queue scope. Every off-peak session, agent_macro should:

1. Pull the day's top-10 stories from a reliable external index (e.g., Google News RSS `https://news.google.com/rss/search?q=USDA+OR+cattle+OR+commodity+OR+screwworm&hl=en-US&gl=US&ceid=US:en`) and compare against what macro_sentinel actually captured
2. Identify any stories scoring > "HIGH" market impact that were NOT in `logs/signal_cache.json`
3. For each missed story: identify which fetcher SHOULD have caught it, and either (a) self-apply a fix if it's an RSS/cache fix, or (b) queue a KAIZEN item for coordinator review
4. Log coverage rate: `{stories_captured} / {stories_total}` for the past 24h

**Scope:** This is a meta-monitoring task — agent_macro monitors the monitors. Add to `agents/agent_macro_queue.md` as a standing N-series item with weekly cadence minimum.

---

---

## META-KAIZEN-002 — Macro agent: proactive signal source research and evaluation

**Added:** 2026-06-03 by coordinator

The macro agent should not just maintain existing sources — it should actively research new signal sources and evaluate them on two dimensions:
1. **Speed** — how quickly does the source reflect real-world events after they occur?
2. **Reliability** — what % of relevant events does it capture (recall)?

Sources that are both fast AND reliable get integrated. Slow sources, low-recall sources, and noisy sources get dropped or deprioritized.

**Standing task (add to agent_macro_queue.md as recurring):**

### Source discovery process
Each off-peak session, agent_macro should:
1. Pick one signal category (agricultural, energy, monetary, geopolitical, credit, etc.)
2. Identify 3-5 candidate sources for that category (RSS feeds, APIs, GDELT event types, Reddit subreddits, government data endpoints)
3. Back-test each candidate against the last 30 days of known events in that category — measure: (a) time from event to first appearance in source, (b) % of known events captured
4. Compare against current sources in the same category
5. If a candidate beats current sources on speed+reliability: self-apply the addition (RSS/cache fix, within self-apply lane). If it requires API keys or coordinator sign-off: queue to human_action_required.md
6. Log results in `agents/agent_macro_log.md` with section: `SIGNAL_SOURCE_EVAL`

### Evaluation criteria (minimum bar to integrate)
- Speed: event appears in feed within 2 hours of occurrence
- Reliability: captures ≥ 70% of events in the category over the test window
- Noise: < 20% false positives / irrelevant articles

### Starting categories (prioritized by today's gap analysis)
1. Agricultural/USDA (USDA APHIS, Reuters Agriculture, DTN, Farm Bureau)
2. Major wire services (Reuters, AP) — any topic
3. Commodity-specific (EIA weekly reports, CFTC commitment of traders)
4. Geopolitical (beyond current Al Jazeera — Stratfor, ISW, War on the Rocks)

**This is a standing architectural directive, not a one-time fix. The macro agent's core job includes continuous signal pipeline improvement.**

---

---

## KAIZEN-009 [HIGH] — Build lightweight web crawler for macro_sentinel

**Added:** 2026-06-03 by coordinator

The macro agent needs to surface news directly from the web, not just from pre-approved RSS feeds. RSS coverage is limited by what sources expose; a crawler can reach any URL. The cowork platform blocks Reuters fetch, but macro_sentinel runs on the local machine and can fetch freely.

**Build `data_sources/news_crawler.py`:**

```python
"""
Lightweight news crawler for macro_sentinel.
Fetches and parses article content from news sources that block RSS
or don't publish RSS feeds. Uses newspaper3k or raw requests + BS4.

Priority sources:
  - Reuters (open RSS works; fallback to direct article fetch)
  - AP News (https://apnews.com/hub/business, sitemap crawl)
  - USDA newsroom (https://www.usda.gov/media/press-releases)
  - APHIS (https://www.aphis.usda.gov/newsroom/press-releases)
  - Google News RSS (aggregates everything: https://news.google.com/rss/search?q=...)
"""
```

**Implementation requirements:**
1. `get_recent_headlines(query: str, hours: int = 6) -> list[dict]` — returns `[{title, url, source, published_at, summary}]`
2. Google News RSS as the primary fallback for any query (free, comprehensive, no API key)
3. Direct fetch for USDA/APHIS press release pages (parse HTML, no JS required)
4. 1-hour TTL cache per query (same pattern as other fetchers)
5. Graceful 403/timeout handling — skip source, log warning, don't crash
6. Wire into `macro_sentinel.get_signal_block()` as `news_headlines` key

**Google News RSS is the key unlock** — one endpoint with a `q=` query param surfaces Reuters, AP, Bloomberg, USDA, and any other indexed source for any topic. No API key, no auth, no JS. Example:
```
https://news.google.com/rss/search?q=USDA+screwworm+cattle&hl=en-US&gl=US&ceid=US:en
https://news.google.com/rss/search?q=oil+Hormuz+Iran&hl=en-US&gl=US&ceid=US:en
```

**Self-apply lane:** This is a new data fetcher — within the self-apply lane per updated KAIZEN.md. Implement, test, wire in.

**Validation:**
```python
from data_sources.news_crawler import get_recent_headlines
results = get_recent_headlines("USDA screwworm cattle", hours=24)
print(f"Found {len(results)} articles")
for r in results[:3]: print(r['title'], r['source'])
```
Should return the Reuters/AP screwworm articles from June 3.

---

---
<!-- PENDING_REVIEW | 2026-06-03T22:58:25.715360-04:00 -->
## HORMUZ-SIGNAL-002 — Kuwait: 9-12 weeks to restore production after Hormuz reopens

**Added:** 2026-06-04 by coordinator (article via Oilprice.com / S&P Global Energy Conference)

**Critical update to Hormuz thesis exit conditions.**

Kuwait Petroleum Company MD (Shaikh Khaled Ahmad Al-Sabah) at S&P Global Energy Conference:
- 6-8 weeks to restore ~70% of normal production after Hormuz reopens
- +4 more weeks for remaining 30%
- Total: **9-12 weeks to full production recovery**
- Refining recovers faster: 2-3 weeks

Maersk CEO (Vincent Clerc):
- Reopening Hormuz = "limited immediate impact on cargo flows"
- Supply chains, vessel networks, freight markets, insurance costs will NOT normalize overnight

Kuwait airport attacked by Iranian drones/missiles same day — at least 1 dead, Terminal One damaged.

**Signal hierarchy assessment:**
- Kuwait MD structural statement (conference, on-record): HIGH credibility
- Maersk CEO structural statement: HIGH credibility  
- Trump "deal within a week": political statement → LOWEST tier, do not act on
- Kuwait airport attack: observable military action → STRUCTURAL, HIGH credibility

**Impact on Hormuz thesis exit triggers:**
The current exit condition "verified ceasefire from Iran AND US" is now WRONG for energy longs. A verified ceasefire does NOT restore supply — it just removes the ongoing disruption. Supply recovery takes 9-12 weeks regardless. **A ceasefire is NOT a reason to exit energy longs immediately.**

**Proposed exit trigger update (coordinator sign-off required):**
- OLD: "Verified ceasefire from Iran AND US → exit energy longs"
- NEW: "Verified ceasefire → HOLD energy longs for 4-6 weeks while supply recovery is confirmed. Exit only when Kuwait/Saudi/UAE production restoration is confirmed at >80% capacity AND futures curve shows meaningful backwardation reduction."

**Additional trade implications:**
- Any ceasefire-driven energy dip = buying opportunity (supply won't recover for months)
- Short the ceasefire relief rally in energy if a sharp spike-down occurs on deal news
- Kuwait airport attack: conflict spreading to Gulf state civilian infrastructure → escalation risk premium should increase, not decrease

**Tasks for overnight agents:**
1. Update `logs/hormuz_trade_scan.md` exit conditions with the 9-12 week supply recovery timeline
2. Flag the exit trigger change to coordinator queue for sign-off
3. Check current signal scores for XOM, CVX, USO — are any near entry threshold?
4. Note: Kuwait airport attack may affect EUAD (European defense ETF on watchlist) — Gulf state targeting = European defense demand signal

---

---
<!-- PENDING_REVIEW | 2026-06-03T23:43:11.413128-04:00 -->
## SPR-RESEARCH-001 — Find geological minimum for SPR salt dome caverns

**Added:** 2026-06-04 by coordinator

**Critical research task:** The US Strategic Petroleum Reserve is stored in salt dome caverns (Bryan Mound TX, Big Hill TX, West Hackberry LA, Bayou Choctaw LA). These caverns require a minimum hydrocarbon volume/pressure to maintain structural integrity. Drawing below this geological floor risks permanent cavern collapse — a truly irreversible event that cannot be overridden by any political authority.

This is the REAL hard floor for SPR drawdowns — not the authorized ceiling, not the "strategic military reserve" guidelines (Trump would ignore both). Physics is the only constraint that actually binds.

**Research tasks:**
1. Search DOE/EIA technical documents for minimum operating level for each SPR site
2. Find the total minimum volume across all 4 sites in barrels
3. Find current SPR level from latest EIA weekly petroleum status report
4. Calculate: current SPR - minimum operating level = actual remaining drawdown capacity
5. At current estimated draw rate (~2-3mn bbl/week), calculate how many weeks until geological floor
6. Update `logs/hormuz_trade_scan.md` SPR watch conditions with the actual geological minimum number

**Key sources to check:**
- DOE Strategic Petroleum Reserve Program: https://www.energy.gov/ceser/strategic-petroleum-reserve
- EIA Weekly Petroleum Status Report (released Wednesdays)
- DOE/NETL cavern engineering reports
- Congressional testimony on SPR minimum operating levels

**Why this matters for the trade:** The geological floor — not authorization limits — is the point at which further releases become impossible. When the SPR approaches that level, oil prices become completely unanchored from any government buffer. That is the point of maximum price dislocation and the peak of the energy long thesis.

**⚠️ ARCHITECTURAL FINDING — REPRIORITIZED URGENT (2026-06-04, source: FT / BLDGBLOG):** The salt dome caverns were engineered for **5 drawdown cycles; we are now on the 9th** (4 beyond design spec). FT reports "catastrophic structural damage" including cavern dissolution is now a "viable risk." This changes the nature of task #1/#2 above: the required minimum operating level is **not the design-document number** — that document only ever specified 5-cycle operation, so the published minimum is invalid for current 9th-cycle conditions. Structural degradation almost certainly raises the true minimum above the official figure, meaning real remaining drawdown capacity is LOWER than nominal (~50-80mn bbl structural estimate vs. ~120mn+ nominal — a 40-60% overstatement of the government's price-suppression capacity).

**Reprioritization — finding the *9th-cycle* minimum operating level is now the URGENT, highest-priority sub-task.** Reorder the research as:
1. **(URGENT)** Find any DOE/NETL/Sandia cavern-integrity or geomechanical reports addressing SPR drawdown cycles BEYOND the 5-cycle design basis — cavern dissolution rates, roof/wall creep, brine-string condition, and any revised minimum operating level for degraded caverns. This number, not the original design minimum, is the true hard floor.
2. Per-site minimum operating level (Bryan Mound, Big Hill, West Hackberry, Bayou Choctaw) — flag which sites have seen the most cycles / are closest to structural limit.
3. Current SPR level from latest EIA weekly petroleum status report.
4. Actual remaining drawdown capacity = current level − **9th-cycle structural minimum** (not the design minimum).
5. Weeks-to-floor at ~2-3mn bbl/week.
6. Update `logs/hormuz_trade_scan.md` SPR structural-degradation section with the empirically-sourced 9th-cycle minimum (the current ~50-80mn estimate there is a placeholder pending this research).

Summary of this finding has been appended to `logs/hormuz_trade_scan.md` → "SPR structural degradation — CRITICAL" (PENDING_REVIEW). Cavern collapse is permanent and irreversible — no political authority and no near-term timeline can restore it; this is the strongest bear case for the government oil-price ceiling and should be treated as the priority research item in this queue.

---

---
<!-- PENDING_REVIEW | 2026-06-04T00:00:30.207012-04:00 -->
## SPR-WATCH-001 — Standing SPR monitoring parameters

**Added:** 2026-06-04 by coordinator

The SPR structural analysis (March FT article) is public and likely priced in. Purpose is NOT a fresh trade thesis — it provides monitoring benchmarks to track against news.

**Three standing watch conditions for agent_macro:**

### 1. EIA Weekly Petroleum Status Report (every Wednesday)
Track SPR level against:
- **252mn barrels** — legal drawdown floor (requires emergency declaration to breach)
- **155mn barrels** — physical/geological floor (JPMorgan estimate; cavern stability)

When the 172mn barrel release completes, expected SPR level: ~244mn (already below legal floor).
Any additional release announcement: recalculate immediately against 155mn physical floor.
Report to coordinator via `agents/agent_macro_log.md` tagged `SPR_WATCH` each week.

### 2. Additional SPR release announcements
Bessent hinted at "another unilateral release." If announced:
- Calculate: remaining SPR - announced amount = new level
- Compare to 155mn physical floor
- Calculate weeks remaining at stated draw pace
- Flag IMMEDIATELY if projected post-release level < 180mn (approaching danger zone)

### 3. Salt dome collapse event
Watch for: DOE emergency announcement, USGS seismic activity near Bryan Mound TX / Big Hill TX / West Hackberry LA / Bayou Choctaw LA, local Louisiana/Texas news about SPR site incidents.

A dome collapse would:
- Destroy infrastructure permanently (no replacement on near-term timeline)
- Arrive before the 155mn floor is officially reached (9th drawdown = unknown territory)
- Cause immediate oil price spike
- Render all government price suppression modeling moot

**This is a black swan event on the watchlist. If detected: flag to coordinator immediately with URGENT tag.**

Source to monitor: DOE CESER press releases, USGS National Earthquake Hazards Program near Gulf Coast sites.

---

---

## SPR-TRADE-001 — OTM call trigger: SPR collapse black swan play

**Added:** 2026-06-04 by coordinator (coordinator-approved trade concept)

### Trigger condition (monitor weekly, EIA Wednesday reports)

```
SPR_BUFFER = current_SPR_level - 150  # mn barrels above physical floor
WEEKLY_DRAW = EIA_reported_weekly_SPR_change  # mn barrels/week

if WEEKLY_DRAW * 12 >= SPR_BUFFER:
    → TRIGGER: enter OTM call position (USO primary vehicle)
```

**Current values (post-172mn release):**
- SPR buffer: ~94mn barrels (244mn - 150mn)
- Trigger threshold: weekly draw ≥ **7.8mn barrels/week**
- Current estimated draw rate: ~6-7mn/week (elevated but not yet triggered)

### Trade structure (pending trigger)
- **Primary vehicle:** USO OTM calls (direct crude proxy, liquid options)
- **Alternative:** XOM or CVX OTM calls (more company-specific noise)
- **Strike:** 2-3 standard deviations OTM (cheap premium, big payoff if fires)
- **Expiry:** 60-90 day (cover 12-week window with buffer for theta)
- **Position size:** Small — this is a tail hedge, not a primary position. Theta decay must be manageable.

### Logic
- The market does not model SPR dome collapse. OTM calls are cheap.
- If trigger fires: forced drawdown halt OR dome collapse event → immediate oil price dislocation
- The trigger is necessary but not sufficient — still need a catalyst (collapse, emergency halt, additional release announcement that breaches 150mn math)
- Binary payoff: lose premium (expected) OR massive upside (tail event)

### Monitoring task for agent_macro (standing, every Wednesday)
1. Pull EIA weekly petroleum status report
2. Extract current week SPR level and change from prior week
3. Compute: WEEKLY_DRAW × 12 vs SPR_BUFFER
4. If ratio ≥ 0.8 (80% of trigger): flag YELLOW to coordinator
5. If ratio ≥ 1.0 (trigger met): flag RED to coordinator with recommended entry
6. Log in `agents/agent_macro_log.md` tagged `SPR_TRIGGER_CHECK`

**Requires coordinator approval before any options order is placed.**

---

---

## HORMUZ-DEEP-001 — Full supply chain cascade research: precursors, derivatives, choke points

**Added:** 2026-06-04 by coordinator

**PRIORITY: HIGH. Go deep. This is a full thesis build, not a surface scan.**

The Hormuz closure is not just an oil story. Map the entire supply chain cascade — precursors, derivatives, downstream industries, choke points, and structural long/short opportunities at each node. The goal is a complete investment map with specific tickers at each layer.

---

### Layer 1 — Energy (primary)
Already analyzed. Key adds:
- **Petrochemical feedstocks**: ethylene, propylene, benzene from Gulf crackers — who fills the gap? (LYB, DOW, WLK)
- **LNG**: Qatar is world's largest LNG exporter. Disruption hits European/Asian gas markets. (LNG, TELL, AR, EQT)
- **Refinery margins**: US Gulf Coast refiners benefiting from cheap domestic crude + tight product markets (VLO, PSX, MPC)
- **Tanker rates**: alternative routing via Cape of Good Hope adds 2-3 weeks + cost. (FRO, EURN, STNG, DHT)

### Layer 2 — Fertilizer (high impact, underresearched)
- **Nitrogen fertilizer precursor**: natural gas (ammonia via Haber-Bosch). ME gas disruption → US/Canadian nitrogen producers benefit (CF Industries, Nutrien NTR)
- **Potash**: Canada (NTR, MOS) — already supply-constrained post-Ukraine war. Demand surge likely.
- **Phosphate**: Morocco (OCP — not listed), US Mosaic (MOS), China export restrictions compound
- **Ammonia shipping routes**: research which ports and shipping lanes carry ME ammonia; which are already disrupted
- **Structural demand shift**: if farmers restructure away from ME fertilizer, NTR/CF/MOS have durable tailwind beyond conflict

### Layer 3 — Food system cascade
- **Crop input costs**: fertilizer + fuel = planting cost surge → grain prices (via WEAT, CORN, SOYB ETFs or futures)
- **Beef/protein**: screwworm (US, confirmed June 3) + fuel cost = dual supply shock on protein
- **Food processing**: CAG, GIS, CPB — input cost squeeze before pricing power kicks in (lag = short opportunity)
- **Restaurant chains**: MCD, YUM, CMG — beef + fuel cost squeeze on margins
- **Supermarkets**: SFM, KR — beneficiaries of pantry stocking / food inflation (monitor for LONG)

### Layer 4 — Consumer demand destruction
- **Cruise lines**: CCL, NCLH, RCL — fuel cost + discretionary demand hit (SHORT above $130 WTI)
- **Airlines**: UAL, DAL, LUV — already on watchlist, monitor fuel hedge positions
- **Hotels/resorts**: MAR, HLT, H — discretionary travel pullback
- **Auto**: low-MPG truck/SUV sales cliff (F, GM — monitor inventory build); HIGH-MPG/EV tailwind
- **Retail**: consumer wallet compression; AMZN, WMT relatively defensive vs specialty retail

### Layer 5 — Energy transition acceleration (structural LONG, 1-5 year horizon)
- **Solar**: ENPH (microinverters), FSLR (panels), SEDG (string inverters), RUN (residential)
- **Battery materials**: ALB (lithium), MP (rare earths/magnets), LAC, SQM
- **Grid infrastructure**: NEE, AES, BEP, CWEN — renewable build-out + grid hardening
- **EV charging**: CHPT, EVGO, BLNK — infrastructure plays regardless of which OEM wins
- **Heat pumps / electrification**: CARR, TT, JCI — building electrification (replaces gas furnaces)
- **DO NOT include TSLA or Musk-controlled companies** (standing exclusion)
- **Nuclear**: CEG, VST already on watchlist — nuclear as baseload replacement

### Layer 6 — Financial system / second-order effects
- **Shipping insurance**: Lloyd's of London war risk premiums → reinsurers (RNR, MKL)
- **USD safe-haven flows**: energy shock → dollar strength → EM currency stress
- **Inflation derivatives**: TIPS ETFs (TIP, SCHP) — direct beneficiary of sustained inflation
- **Credit stress**: highly leveraged consumer discretionary at risk if inflation persists
- **Fed policy constraint**: stagflation scenario limits Fed's ability to cut → watch for yield curve inversion deepening

### Layer 7 — Geopolitical supply chain choke points (non-Hormuz)
- **Suez Canal**: already stressed (Houthi attacks pre-war); further routing disruption
- **Malacca Strait**: Asia-Pacific energy routing; any spillover creates second crisis
- **Panama Canal**: drought-limited capacity; additional routing pressure
- **Bab-el-Mandeb**: Yemen/Red Sea — identify if still active chokepoint
- **Trans-Siberian pipeline alternatives**: Russia routes now critical for some markets

---

### Research deliverables
For each layer, identify:
1. **Top 3 LONG candidates** (beneficiaries) with signal scores if available
2. **Top 3 SHORT candidates** (victims) with estimated margin compression
3. **Key data points to monitor** (weekly/monthly indicators)
4. **Entry triggers** (price of oil, specific events, EIA data thresholds)

Write findings to `logs/hormuz_cascade_research.md`. Flag any ticker not currently on watchlist that scores above 7.0 for coordinator watchlist proposal.

**Use quant-analyst subagent for backtesting any specific signal combinations.**
**Do NOT add to watchlist.json directly — proposals only, coordinator approves.**
**Do NOT modify config.py. Do NOT place orders.**

---

---
<!-- PENDING_REVIEW | 2026-06-04T00:28:00.643827-04:00 -->
## SIGNAL-FIX-001 [HIGH] — Macro thesis signals not feeding into SWING entry gates

**Added:** 2026-06-04 by coordinator

**Problem:** SWING entry requires ADX>25 and VolRatio≥1.5. Macro-driven moves (Hormuz: MPC +21.5%, VLO +16.4%, CVX +8%) front-run these signals. By the time technical gates are met, the thesis trade is already 15-25% in. macro_sentinel generates HIGH-confidence macro signals that are NOT feeding into the entry scorer — they only feed into Claude escalation.

**Required:** Backtest three approaches against the 2.99 OOS Sharpe baseline. Use `python backtester.py --walkforward` for each. Report Sharpe, MDD, win rate for each variant.

**Variant A — Macro score boost:**
When `signal_block['macro_thesis_confidence']` == 'HIGH' and ticker sector matches active thesis (e.g., energy tickers during Hormuz HIGH):
- Add 2.0 to trending score
- Relax VolRatio gate from ≥1.5 to ≥0.9
- Keep ADX gate at >25
Backtest: add macro_context field to backtester, simulate Hormuz HIGH period (2026-01-01 to present), measure energy ticker performance.

**Variant B — Separate macro entry path:**
Bypass SWING gates entirely for coordinator-flagged macro thesis plays. Use fixed 5% position size with 2× ATR stop. No VolRatio or ADX requirement. Hold until macro thesis exits (not SWING trail).

**Variant C — Route macro plays through HOLD layer:**
Macro thesis plays enter via HOLD layer (longer hold, trend-following) instead of SWING (momentum). HOLD has different ADX/VolRatio parameters suited for structural moves.

**Key constraint:** No implementation without a backtest score. Implement the higher-scoring variant. If all three degrade Sharpe below 2.80, report to coordinator — do not implement.

**This is coordinator-approved development.** Touches entry logic → coordinator-gated. Do NOT modify config.py or live thresholds until coordinator approves backtest results.

---

---

## THESIS-MONITOR-001 — Build thesis monitoring framework

**Added:** 2026-06-04 by coordinator

Build a structured thesis monitoring framework that tracks leading indicators for each active thesis binary. The goal: detect thesis developments BEFORE price moves, not after.

**Framework design:**

For each active thesis, maintain a file `logs/thesis_<name>_monitor.md` with:
1. **Active thesis statement** (one sentence)
2. **Key binaries** — the 3-6 outcomes that determine if the thesis plays out
3. **Leading indicators** for each binary — data sources that change before price
4. **Current status** for each indicator (GREEN / YELLOW / RED)
5. **Entry conditions** — what combination of indicators triggers a watchlist entry proposal
6. **Exit conditions** — what combination triggers thesis invalidation

---

**Thesis 1: HORMUZ CASCADE**
File: `logs/thesis_hormuz_monitor.md`

Binaries and leading indicators:

| Binary | Leading Indicator | Source | Frequency | Current Status |
|--------|------------------|--------|-----------|----------------|
| Strait stays closed | Tanker AIS routing (% via Cape of Good Hope) | macro_sentinel ADS-B/AIS | Daily | RED (closed) |
| US export surge continues | EIA weekly crude export volume (trigger: >5mn b/d) | EIA Wednesday | Weekly | RED (5.8mn b/d) |
| SPR approaches physical floor | EIA weekly SPR level vs 155mn floor | EIA Wednesday | Weekly | YELLOW (244mn, 89mn buffer) |
| Kuwait production lags | Kuwait terminal AIS loading activity | AIS vessel tracking | Daily | RED (no loadings) |
| Screwworm spreads beyond TX | USDA APHIS confirmed case map | USDA APHIS newsroom | As-reported | YELLOW (1 confirmed) |
| Ceasefire imminent | Verified diplomatic breakthrough (NOT Trump statements) | Structural news sources | As-reported | GREEN (no ceasefire) |

Entry conditions → energy names: 3+ indicators RED simultaneously
Entry conditions → short discretionary: WTI sustained >$130 5 days
OTM call trigger: SPR weekly draw ×12 ≥ 94mn (≥7.8mn/week)

---

**Thesis 2: ENERGY TRANSITION ACCELERATION**
File: `logs/thesis_transition_monitor.md`

Leading indicators for structural demand shift:

| Binary | Leading Indicator | Source |
|--------|------------------|--------|
| EV adoption accelerating | Monthly EV registration data by state | DOT/EIA |
| Solar demand spiking | Grid interconnection queue applications | FERC eLibrary |
| Battery material shortage | ALB/SQM quarterly guidance | Earnings calls |
| Grid investment cycle starting | Utility capex guidance revisions | Earnings calls |

---

**Agent tasks:**

1. Create `logs/thesis_hormuz_monitor.md` with the table above, populated with current values
2. Create `logs/thesis_transition_monitor.md` with skeleton
3. Add to agent_macro standing scope: **update thesis monitor files weekly** (Thursday, after EIA Wednesday data lands)
4. Add alert rule: if any binary flips from GREEN to RED (or RED to GREEN), flag to coordinator immediately tagged `THESIS_BINARY_FLIP`
5. Add to signal_cache: store latest thesis monitor status so trade_decider can reference it during scoring

**This is the foundation for SIGNAL-FIX-001** — once thesis monitor exists, the macro-boost entry variant can reference `thesis_hormuz_monitor.md` status to decide whether to relax ADX/VolRatio gates.

---

---

## SIGNAL-ARCH-001 [HIGH] — Three-tier thesis-to-entry bridge architecture

**Added:** 2026-06-04 by coordinator

**Architecture overview:**

The current system operates only at Tier 3 (technical confirmation). The macro signal intelligence exists at Tiers 1 and 2 but isn't feeding into entry decisions.

```
Tier 1: Pre-thesis warning signals → "thesis seedling" flag
Tier 2: Thesis confirmation signals → score boost, relaxed gates  
Tier 3: Technical entry timing    → standard SWING entry (current system)
```

**Tier 1 — Pre-thesis warning (detecting fragility BEFORE the event)**
Signals that a thesis *may be developing*:
- Tanker insurance rates rising in a specific region (Lloyd's war risk premiums)
- Naval/military vessel AIS concentration near a strategic chokepoint
- Diplomatic cable indicators (structural news sentiment, not political statements)
- SPR trend direction (depletion trend = future vulnerability)
- Commodity futures curve shape changes (contango steepening = supply concern)
- Options skew shifts in commodity names (put/call ratio changes)

Action at Tier 1: Add affected sector names to a "thesis seedling" watch with flag `TIER1_WATCH`. No position. Wide stop pre-defined.

**Tier 2 — Thesis confirmation (event confirmed, thesis active)**
Signals that the thesis is now active:
- AIS tanker rerouting confirmed (% via alternate routes)
- EIA/production data confirming supply disruption
- USDA/government agency confirmation of the catalyst
- Thesis monitor binaries: 3+ RED simultaneously

Action at Tier 2: Trigger relaxed-gate entry (SIGNAL-FIX-001 variant to be backtested). Small initial position, wider stop, longer hold target. `TIER2_ENTRY`.

**Tier 3 — Technical confirmation (market pricing the thesis)**
Current SWING gates: ADX>25, VolRatio≥1.5, MACD cross
Action at Tier 3: Full SWING position or scale-in to existing Tier 2 position. `TIER3_SCALE`.

**Development tasks for overnight agents:**

1. Design `ThesisMonitor` class in `macro_sentinel.py` that:
   - Reads `logs/thesis_*_monitor.md` files
   - Returns a dict: `{thesis_name: {tier: 1|2|3, active_binaries: int, confidence: HIGH|MED|LOW}}`
   - Runs on every signal block assembly

2. Wire `ThesisMonitor.get_status()` into `signal_block` as `thesis_context` key

3. Modify `SignalScorer.score_trending()` to accept `thesis_context`:
   - Tier 2 active for ticker's sector → add 1.5 to score, relax VolRatio to ≥0.9
   - Tier 1 active → add 0.5 to score, no gate relaxation
   - Tier 3 only (no macro context) → current behavior unchanged

4. Backtest each gate change against 2.99 Sharpe baseline. Report results before implementing.

5. Design Tier 1 signal detector for `macro_sentinel`:
   - Monitor tanker insurance rate feeds (source TBD — candidates: Lloyd's API, S&P Global Platts)
   - Monitor naval AIS vessel type = military near known chokepoints
   - Monitor options skew for commodity ETFs (USO, XLE) — alert on put/call ratio > 1.5 standard deviation

**Dependency:** SIGNAL-FIX-001 must complete first (Variants A/B/C backtested). SIGNAL-ARCH-001 is the generalization of whichever variant wins.

**This is coordinator-approved architectural development.** All changes to entry logic gated on backtest results before implementation.

---

---
<!-- PENDING_REVIEW | 2026-06-04T (macro-research session) -->
## HORMUZ-WATCH-002 — EIA Weekly Inventory Monitor
Generated: 2026-06-04 (macro-research, Politico data integration)
Agent: agent_macro
Status: PENDING_REVIEW

**Objective:** Monitor EIA weekly petroleum inventory report (releases every Wednesday ~10:30am ET) for threshold events that materially change the Hormuz thesis timing or magnitude.

**Background:** As of week ending ~June 4, 2026, the US has logged **8 consecutive weekly crude draws**. Gasoline is 5% below the 5-year average; diesel/jet is 3% below. Total US commercial petroleum stocks are down 52M barrels since the war began. Industry sources with White House access expect a physical crisis "mid-to-late June." SPR is now near the July 2023 post-Russia-invasion trough.

**Threshold events — any of the following = CRITICAL escalation to coordinator (same-day, do not hold for night queue):**

| # | Event | Action |
|---|---|---|
| 1 | **9th consecutive weekly crude draw** | Flag CRITICAL to coordinator. Update `logs/hormuz_trade_scan.md` §7. |
| 2 | **SPR at or below July 2023 trough (~347M barrels — confirm exact level from EIA Wednesday release)** | Flag CRITICAL. SPR floor approaching in real-time. Update §7 SPR table. |
| 3 | **Gasoline reaching 8%+ below 5yr average** (from current -5%) | Flag CRITICAL. Demand destruction failing; consumer price breakout imminent. |
| 4 | **Any single-week crude draw > 12M barrels** | Flag CRITICAL. Pace acceleration = tank-bottom timeline compresses to <8 weeks. |
| 5 | **First weekly crude BUILD after streak of draws** | Flag MEDIUM to coordinator. Potential streak break — assess whether it's SPR/IEA injection artifact or genuine demand destruction. Do NOT treat as thesis exit without 3 consecutive builds. |

**Routine (non-critical) update cadence:** Every Wednesday post-10:30am ET — update running draw streak count in §7. No coordinator escalation required unless threshold met.

**Hard rules:** Do NOT modify config.py. Do NOT place orders. Do NOT add to watchlist.json. This is monitoring/research only.

---

<!-- PENDING_REVIEW | 2026-06-04T (macro-research session) -->
## SPR-WATCH-002 — SPR Architectural Floor Approach Monitor
Generated: 2026-06-04 (macro-research, Politico data integration)
Agent: agent_macro
Status: PENDING_REVIEW

**Objective:** Track SPR level in real-time as it approaches the architectural floor — a non-renewable strategic asset that, once depleted below physical minimum, cannot be restored on any near-term timeline.

**Background context (from `logs/hormuz_trade_scan.md` §6 SPR definitive analysis):**
- Physical/geological floor (JPMorgan estimate): **~150-160M barrels** — cavern stability constraint that cannot be overridden even by emergency declaration
- Legal minimum (federal statute): **252M barrels** — already being violated by the ongoing release
- Current SPR level: **near July 2023 trough** (~347M barrels, per Politico June 4) following additional 8M bbl release last week
- Remaining usable capacity above physical floor: **≤89M barrels** (less than the market assumes by ~78%)
- Cavern structural risk: currently at cycle 9 of a 5-cycle design life

**Key reference levels to track (EIA Wednesday, updated weekly):**

| SPR Level | Significance | Action |
|---|---|---|
| ~347M (July 2023 trough) | We are here now | Baseline — confirm exact level from EIA Wednesday release |
| ~300M | Psychologically significant — below Biden-era floor | Flag MEDIUM to coordinator. Market may begin pricing "no floor" scenario. |
| ~270M | Custom watch threshold (from §6) | Flag CRITICAL to coordinator. Update thesis pricing models. |
| ~252M | Federal statutory minimum | Flag CRITICAL. Legal violation territory — political/congressional intervention risk. |
| ~220M | ~2/3 depletion from trough | Flag CRITICAL URGENT. Exxon SVP $150-160 Brent scenario becomes structural base case. |
| ~155M | JPM physical/geological floor | Flag CRITICAL URGENT + IMMEDIATE escalation. Oil price is fully unanchored. |

**Secondary watch — IEA coordinated release:** Track whether the 400M barrel IEA coordinated release is actually slowing global draws. Current data (Politico June 4): global draw rate ~5.8M bbl/day — release is NOT arresting draws. If this rate accelerates past 7M bbl/day, flag to coordinator.

**SPR refill thesis (queue for future research):** Post-war, the US will need to rebuild strategic reserves. Historical SPR refill programs created sustained multi-year buying. Research task: quantify price impact of prior refill programs (1991, 2001, 2009) and map to a post-Hormuz thesis.

**Hard rules:** Do NOT modify config.py. Do NOT place orders. Do NOT add to watchlist.json. Research and monitoring only.
TEST_LINE_HORMUZ

---

## FOREX-001: Gold Multi-Timeframe Backtester — BUILD COMPLETE

**Date:** 2026-06-04  
**Agent:** coordinator (Cowork session)  
**Status:** SANDBOX_VALIDATED — awaiting real-data run on local machine

### What was built

`forex_backtester.py` — standalone Gold (XAUUSD) multi-timeframe strategy
backtester implementing the user-specified EMA 9/21/50/200 system with DXY
inverse-correlation filter. Mirrors `backtester.py` structure for future
integration into the BattureBot framework.

### Files created
- `forex_backtester.py` — main backtester (979 lines)
- `forex_backtest_results.txt` — walk-forward output (IS 2020-2023 | OOS 2024-present)
- `logs/forex_strategy_notes.md` — strategy documentation, approximations, tuning guide

### Strategy implemented
- Instruments: GC=F (Gold futures, proxy XAUUSD) + DX-Y.NYB (DXY)
- Trend filter: Close > EMA50 > EMA200 on daily AND weekly
- Entry signal: EMA9/21 crossover on daily (approximation of 15min-1hr)
- DXY gate: EMA9/21/50 stack; DXY UP blocks Gold longs, DXY DOWN blocks Gold shorts
- Second-touch filter: prior same-direction crossover in 40-bar lookback
- News filter: all Fridays blocked + FOMC dates 2020-2026 hardcoded
- Stop: 1.5×ATR; TP: 2:1 R:R; margin call guard added
- Lot sizing: bracket table ($1K→0.03, $3K→0.10, $5K→0.20, $10K→0.30, $30K→0.50)
- Capital milestones: doubling event, $3K threshold, weekly withdrawal eligibility

### Sandbox validation results (SYNTHETIC DATA — not meaningful)
- Code executes without errors
- IS: 4 trades, equity $984.91 (GBM noise creates unrealistic signal density)
- OOS: 2 trades, equity $467.80
- All filter pathways (DXY, trend, second-touch, news) confirmed operational
- Margin call guard confirmed triggers at equity ≤ 0

### Real-data run required
The sandbox has no internet access. Run locally:
```
python forex_backtester.py
```
yfinance will download GC=F and DX-Y.NYB daily OHLCV and cache to
`data/forex_cache/`. Expected IS trades: 8-20/year; Sharpe 0.7-1.4.

### Key approximations (see logs/forex_strategy_notes.md for full detail)
1. Entry TF: daily bars used (1hr data limited to 730 days in yfinance)
2. Shved S&D zones: approximated with ±10-bar swing pivots
3. CPI blackout not implemented (FOMC only)
4. Second-touch filter on daily is conservative; tune lookback for hourly data

### Next steps (PENDING_REVIEW — not auto-applied)
1. Run `python forex_backtester.py` locally to get real results
2. If Sharpe OOS ≥ 0.6 and win rate ≥ 50%: consider adding to live scan
3. Upgrade data source to 15min/1hr (Polygon.io or Alpaca historical) for
   higher-fidelity entry signals — this is the top improvement
4. Integrate into `backtester.py` FOREX layer once validated (see integration
   path in strategy notes)
5. Schwab futures translation: 0.03 lots ≈ 0.3 MGC (10 oz micro Gold contract)



---

<!-- CONFIRMED_CATALYST | 2026-06-04T (coordinator research session) -->
## MOONSHOT-SPACEX-001 — SpaceX IPO Short Thesis (MANUAL ONLY)

Generated: 2026-06-04 (coordinator-directed research)
Agent: coordinator (manual)
Status: CONFIRMED_CATALYST — PENDING COORDINATOR EXECUTION DECISION

> ⚠️ **MUSK-CONTROLLED COMPANY — AUTOMATED TRADING PROHIBITED**
> Per CLAUDE.md: “Exclude TSLA and all Musk-controlled companies from the bot’s automated trading.”
> DO NOT add SPCX to watchlist.json. DO NOT route through swing_trading_bot_v2.py.
> Manual execution by coordinator ONLY.

**Full research document:** `logs/spacex_ipo_research.md`

### Thesis summary

SpaceX (SPCX) IPOs June 12, 2026 at ~$1.77T valuation. S&P DJI confirmed TODAY (June 4, 2026) that
no rule exceptions will be made for the S&P 500 — profitability, float, and seasoning requirements
stand unchanged. SpaceX fails all three critical eligibility tests at IPO:

| Criterion | Result |
|-----------|--------|
| GAAP profitability (Q1 2026) | FAIL — $4.28B net loss |
| GAAP profitability (trailing 4Q) | FAIL — ~$7-9B net loss |
| IWF / public float >= 10% | FAIL — ~4.3% float |
| IPO seasoning >= 12 months | FAIL — earliest: June 2027 |

**Demand hole confirmed**: ~$10–50B in forced S&P 500 passive buying will NOT occur. The market may
have priced in some probability of inclusion; that probability is now zero.

### Entry approach (coordinator to decide)
- Preferred: OTM puts (Dec 2026 or Jun 2027 expiry), opened 1–2 weeks post-IPO once options market available
- Wait for price discovery before entering — do NOT short opening day FOMO
- First clean catalyst: Q2 2026 earnings (~August) if losses deepen
- Second catalyst: Lock-up expiry (~December 2026) — float overhang event

### Key risks
1. Short squeeze (Musk names carry this risk permanently — use options only, no naked short)
2. Starlink monetization upside could offset xAI losses if xAI is separated
3. Government contract re-rating independent of GAAP metrics
4. S&P DJI could re-open consultation in 2026 annual cycle (thesis invalidation risk)

### Monitoring tasks for moonshot agent
- Track SPCX post-IPO price vs. $135 offer price
- Monitor xAI quarterly burn ($4–6B/quarter — each quarter the profitability clock resets)
- Watch for any new S&P DJI consultation or rule change proposals (any reversal = thesis invalidation)
- Track lock-up expiry date and any early release announcements
- Log findings under tag NIGHT_MOONSHOT in agent_moonshot_log.md

**Owner:** coordinator (execution decision) | agent_moonshot (monitoring)
**Research file:** `logs/spacex_ipo_research.md`

---
<!-- PENDING_REVIEW | KAIZEN-012 health audit 2026-06-04 -->
## KAIZEN-015 [CRITICAL] — `_get_existing_position_qty()` must SKIP (not enter) when broker get_positions() fails
<!-- NOTE: KAIZEN-011 is already taken (Governance Risk Modifier, COMPLETE). This item is KAIZEN-015. -->

**Discovered by:** coordinator (KAIZEN-012 health audit)  **Date:** 2026-06-04

**Symptom:** GS, LLY, QQQ, DAL each opened on every scan cycle from 09:04–10:19 ET on June 4
(8+ entries per ticker in ~75 minutes). The position de-duplication guard in `_calculate_position_size()`
(line 2198 `swing_trading_bot_v2.py`) calls `_get_existing_position_qty()`, which silently returns
`(0, "")` when `broker.get_positions()` raises an exception (DNS/connectivity failure observed at
`08:41: Failed to resolve 'paper-api.alpaca.markets'`). The guard then sees `existing_qty = 0`,
concludes there is no open position, and places a new half-position entry every cycle.

**Fix (self-apply lane — NO config.py / NO order path change):**
Change `_get_existing_position_qty()` to return a sentinel `(-1, "UNKNOWN")` on exception instead of
`(0, "")`. Add a guard in `_calculate_position_size()`: if `existing_qty == -1`, log a warning
`"{symbol}: position state UNKNOWN (broker error) — skipping entry"` and return `None` immediately.
This is a fail-safe (cannot enter without knowing state) vs. the current fail-open (enters when state
unknown).

```python
# _get_existing_position_qty — change except block:
except Exception as e:
    logger.warning(f"{symbol}: broker.get_positions() failed: {e} — position state unknown")
    return -1, "UNKNOWN"

# _calculate_position_size — after existing_qty, existing_side assignment:
if existing_qty == -1:
    logger.warning(f"{symbol}: position state unknown (broker error) — skipping entry")
    return None
```

**Validation:** Run `tests/test_batturebot.py` — specifically add a new test case where
`broker.get_positions()` raises `ConnectionError` and assert that `_calculate_position_size()`
returns `None` (not a position dict). All 280 existing tests must still pass.

**Risk:** LOW — pure fail-safe. Only effect is skipping entry when broker connectivity is down.
Never modifies orders or positions.

_PENDING_REVIEW — coordinator must approve before self-apply._

---
<!-- PENDING_REVIEW | KAIZEN-012 health audit 2026-06-04 -->
## KAIZEN-014 [MED] — Log `cache_read_input_tokens` and `cache_creation_input_tokens` per call

**Discovered by:** coordinator (KAIZEN-012 health audit)  **Date:** 2026-06-04

**Symptom:** `_call_claude()` never logs `response.usage.cache_read_input_tokens` or
`response.usage.cache_creation_input_tokens`. The `cache_control: ephemeral` tag is set correctly,
but there is no way to verify the expected 70–80% cache hit rate or measure actual token spend
breakdown without this data.

**Fix (self-apply lane — pure logging addition):**
After the successful `response = self._client.messages.create(...)` call, add:

```python
u = response.usage
cache_read  = getattr(u, "cache_read_input_tokens",  0) or 0
cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
uncached    = getattr(u, "input_tokens", 0) or 0
logger.info(
    f"_call_claude: tokens — uncached={uncached} "
    f"cache_write={cache_write} cache_read={cache_read} "
    f"output={getattr(u, 'output_tokens', 0)}"
)
```

**Validation:** In `test_trade_decider.py`, add a test that mocks `messages.create` with a usage
object containing `cache_read_input_tokens=500`, `cache_creation_input_tokens=200`, and assert the
log contains "cache_read=500". All 280 tests must pass.

**Risk:** ZERO — pure logging. No behavior change.

_PENDING_REVIEW — coordinator must approve before self-apply._


---
<!-- DUPLICATE — see KAIZEN-015 above for the canonical entry -->
<!-- PENDING_REVIEW | KAIZEN-012 health audit 2026-06-04 -->
## KAIZEN-015 [CRITICAL] — `_get_existing_position_qty()` must SKIP on broker error (position de-dup bypass) [DUPLICATE]

**Discovered by:** coordinator (KAIZEN-012 health audit)  **Date:** 2026-06-04

**Symptom:** GS, LLY, QQQ, DAL each opened on every scan cycle from 09:04–10:19 ET on June 4 (8+ entries per ticker in ~75 min). `_get_existing_position_qty()` silently returns `(0, "")` when `broker.get_positions()` raises an exception (DNS failure at 08:41: `Failed to resolve 'paper-api.alpaca.markets'`). Guard sees `existing_qty=0`, concludes no open position, places another half-position entry every cycle.

**Fix (self-apply lane — no config.py, no order-path change):**

Change `_get_existing_position_qty()` except block to return `(-1, "UNKNOWN")` instead of `(0, "")`.
Add fail-safe check in `_calculate_position_size()`: if `existing_qty == -1`, log warning and return `None`.

```python
# In _get_existing_position_qty — change except block:
except Exception as e:
    logger.warning(f"{symbol}: broker.get_positions() failed: {e} — position state unknown, skipping entry")
    return -1, "UNKNOWN"

# In _calculate_position_size — immediately after existing_qty, existing_side assignment:
if existing_qty == -1:
    logger.warning(f"{symbol}: position state UNKNOWN (broker error) — skipping entry")
    return None
```

**Validation:** Add one new test: mock `broker.get_positions()` to raise `ConnectionError`; assert `_calculate_position_size()` returns `None` and a WARNING log was emitted. All 280 existing tests must still pass.

**Risk:** LOW — fail-safe only. Skips entries when position state is unknown. Never modifies existing orders or positions.

_PENDING_REVIEW — coordinator must approve before self-apply._

---
<!-- PENDING_REVIEW | KAIZEN-012 health audit 2026-06-04 -->
## KAIZEN-013 [HIGH] — Claude API connection retry with exponential backoff in `_call_claude()`

**Discovered by:** coordinator (KAIZEN-012 health audit)  **Date:** 2026-06-04

**Symptom:** 7/9 scan cycles on June 4 returned `ClaudeDecider: API error -- Connection error.` The Anthropic SDK fires one auto-retry (~1s delay) then raises. The outer handler in `scan_watchlist()` catches and sets `claude_candidates = []` — the macro decision layer was absent for 78% of morning scans.

**Fix (self-apply lane):**
In `_call_claude()`, wrap `self._client.messages.create()` with a retry loop: up to 3 additional attempts after the first failure, delays of 2s / 4s / 8s, only on `anthropic.APIConnectionError` / `anthropic.APITimeoutError`.

```python
import time as _time
_CONN_RETRY_DELAYS = (2, 4, 8)
last_exc = None
for _attempt, _delay in enumerate([0] + list(_CONN_RETRY_DELAYS)):
    if _delay:
        logger.warning(f"_call_claude: connection error (attempt {_attempt}) — retrying in {_delay}s")
        _time.sleep(_delay)
    try:
        response = self._client.messages.create(...)
        break
    except (anthropic.APIConnectionError, anthropic.APITimeoutError) as _e:
        last_exc = _e
        if _attempt == len(_CONN_RETRY_DELAYS):
            raise last_exc
```

**Validation:** Mock `messages.create` to raise `APIConnectionError` on first 2 calls and succeed on 3rd. Assert: (a) result is the successful response, (b) 2 WARNING log lines emitted. All 280 tests must pass.

**Risk:** LOW — only adds latency on genuine failures (max 14s extra per cycle). No change to decision logic, model routing, or prompt content.

_PENDING_REVIEW — coordinator must approve before self-apply._

---
<!-- PENDING_REVIEW | KAIZEN-012 health audit 2026-06-04 -->
## KAIZEN-014 [MED] — Log `cache_read_input_tokens` and `cache_creation_input_tokens` per call in `_call_claude()`

**Discovered by:** coordinator (KAIZEN-012 health audit)  **Date:** 2026-06-04

**Symptom:** `cache_control: ephemeral` is set correctly, but `_call_claude()` never logs the token breakdown from `response.usage`. Cache effectiveness (target 70–80% hit rate) is unverifiable.

**Fix (self-apply lane — pure logging addition):**

After successful `response = self._client.messages.create(...)`:

```python
u = response.usage
cache_read  = getattr(u, "cache_read_input_tokens", 0) or 0
cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
uncached    = getattr(u, "input_tokens", 0) or 0
total_in    = uncached + cache_read + cache_write
hit_rate    = f"{cache_read / total_in * 100:.0f}%" if total_in else "n/a"
logger.info(
    f"_call_claude: tokens — uncached={uncached} cache_write={cache_write} "
    f"cache_read={cache_read} output={getattr(u, 'output_tokens', 0)} hit_rate={hit_rate}"
)
```

**Validation:** Mock `messages.create` with a usage object where `cache_read_input_tokens=500`, `cache_creation_input_tokens=200`, `input_tokens=50`. Assert log contains `cache_read=500` and `hit_rate=67%`. All 280 tests must pass.

**Risk:** ZERO — pure logging, no behavior change.

_PENDING_REVIEW — coordinator must approve before self-apply._


<!-- KAIZEN-MARKER-TEST -->

---
<!-- PENDING_REVIEW | 2026-06-04T22:14:31.526295-04:00 -->
## Bluesky Credibility Discovery
Generated: 2026-06-04T22:15:41.841130-04:00

_All entries are PENDING_REVIEW. Coordinator must evaluate before any handle is added to signal feeds._

### Follow-Graph (one hop) — 1 new candidate(s)
- `alisonannyoung.bsky.social` (follows `lizessleywhyte.bsky.social`)

To grant credibility: edit `data/bluesky_credible_accounts.json` and change `status` from `PENDING_REVIEW` to `credible`.  Coordinator approval required.

---
<!-- PENDING_REVIEW | 2026-06-04T22:45:09.780456-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-05T05:53:00.734373-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=134.1%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=87.1%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=232.0%, reddit=bearish_and_quiet)
- **FDX** → SURFACE_TO_WATCHLIST
  - IV spike (iv=4.041 vs proxy=0.992, breach=307.4%)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=129.7%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=254.4%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=215.9%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.3%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---

<!-- PENDING_REVIEW | 2026-06-05 -->
## MOONSHOT-PLTR-001 — Palantir Short Thesis (flagged 2026-06-05)

**Status:** PENDING_REVIEW — research only, no orders, no config/watchlist changes.  
**Layer:** MOONSHOT  
**Instrument:** PLTR puts or short equity  
**Full thesis:** `logs/pltr_short_thesis.md`

### Catalyst summary

1. **Netherlands MoD (2026-06-02):** State Secretary Derk Boswijk told parliament a "fully fledged European alternative" must be available within two years. Palantir has been used since 2010 including by Dutch Special Operations Command. Two-track exit policy underway (KPN + Thales sovereign cloud).

2. **Broader EU de-Americanization trend:** Germany BfV chose ChapsVision/ArgonOS over Palantir (2025-2026). Switzerland rejected Palantir 9 times. Denmark evaluating alternatives. UK parliament called PLTR an "unacceptable point of weakness" (though UK MoD signed £240M 3-year deal Dec 2025 — committed). Euronews (2026-06-05) aggregating as a multi-country story — narrative formation accelerating.

3. **US political risk (primary risk):** 2026 midterms Nov 3, 2026. Polymarket: 73% probability Democrats take the House. Democrats formally demanded audits of Palantir-ICE contracts (Goldman, Wyden, Velázquez). ImmigrationOS ($145M+) is the highest-profile target. If Dems control Appropriations, ICE/DHS surveillance contracts face non-renewal pressure. US gov ~38% of PLTR FY2026 revenue (~$2.75B run rate).

### Valuation context

- Price ~$141.51, market cap ~$339.7B, P/S ~65-70x (176% above PLTR's own historical median of 25.6x)
- Down ~19-26% YTD vs. S&P 500 +10% — multiple compression already underway
- Michael Burry publicly short; calls stock a "sand castle" at ~16x intrinsic value
- One analyst bear target: $103.50 (51% downside)

### Suggested entry structure

- Jan 2027 or Apr 2027 puts, $110-120 strike (20-25% OTM)
- Captures both midterm catalyst (Nov 2026) and subsequent earnings cycle
- Allocation: 0.5-1% (MOONSHOT layer, defined risk)
- Thesis invalidation: US gov growth sustains >80% YoY for 2 consecutive quarters AND European alternatives fail to materialize AND Dem midterm probability falls below 50%

### SpaceX thesis interaction

Complementary but competing for capital. SpaceX short = missing-catalyst (index flows won't materialize, single event). PLTR short = active-catalyst-removal (multiple independent actors reducing demand, multi-year erosion). Both are bearish AI-adjacent. Suggested combined allocation ≤2%. PLTR is higher-conviction.

**Owner:** Coordinator (position approval) / quant-analyst (if backtesting a pairs or options structure is warranted)

---
<!-- PENDING_REVIEW | 2026-06-05T22:23:50.760157-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-05T22:23:50.759788-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.914 vs proxy=1.401, breach=108.0%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **FDX** → SURFACE_TO_WATCHLIST
  - IV spike (iv=4.048 vs proxy=0.987, breach=310.2%)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **JPM** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-05T23:15:29.689742-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-05T23:15:29.689139-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=2.914 vs proxy=1.401, breach=108.0%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **FDX** → SURFACE_TO_WATCHLIST
  - IV spike (iv=4.048 vs proxy=0.987, breach=310.2%)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **JPM** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-06T22:14:48.147031-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-06T22:14:48.146401-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.023 vs proxy=1.401, breach=115.9%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **FDX** → SURFACE_TO_WATCHLIST
  - IV spike (iv=4.372 vs proxy=0.987, breach=343.0%)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.636 vs proxy=0.416, breach=52.8%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.781 vs proxy=0.501, breach=55.8%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-07T00:00:00-04:00 -->
## N-009: KPLER_INTEGRATION — Real Vessel Flow Signals for Hormuz/China Theses

**Added:** 2026-06-07 by coordinator (research session)
**Status:** PENDING_REVIEW — enterprise credentials required before implementation
**Owner:** agent_macro (build) → coordinator (credential procurement + weight approval)

---

### Summary

Kpler provides real-time vessel tracking and commodity flow data via an official Python SDK. This task designs the integration of three Kpler data series into BattureBot's macro scoring stack as a direct upgrade to the existing `ais:hormuz_corridor` proxy in `macro_scorer.py`, which currently uses FRO/STNG/DHT equity basket prices as an indirect tanker signal — a stock-sentiment proxy for the underlying vessel flow data this integration provides directly.

**Bot context:** BattureBot holds energy longs (KTOS, VLO, VG, FANG) under the Hormuz/China demand thesis. Kpler real-time vessel flows confirm or contradict these theses in near-real-time versus the monthly official data currently available. The existing AIS signal (`ais:hormuz_corridor`) is acknowledged as a proxy; this is its intended replacement.

---

### Step 1 — API Access Status

| Item | Detail |
|------|--------|
| SDK | `kpler-sdk` v1.0.64 (released 2026-02-25) |
| Install | `pip install kpler-sdk` |
| License | Apache 2.0 |
| Maintainer | Kpler (official package) |
| Docs | https://python-sdk.dev.kpler.com |
| Auth model | `Configuration(Platform.Liquids, email, password)` |
| Free tier | **None** — enterprise subscription required |
| Trial access | Not publicly available; contact Kpler sales |
| Estimated pricing | Enterprise (undisclosed; market rate ~$2K–$10K+/month for full Liquids platform) |

**Access blocker:** `KPLER_EMAIL` and `KPLER_PASSWORD` must be procured before any implementation. No mock/sandbox available from Kpler. **This entire task is PENDING_REVIEW until coordinator procures credentials.**

Config keys to append to `config.py` after procurement (DO NOT add without coordinator sign-off — coordinator must fill in values after subscribing):
```python
# ── Kpler (commodity vessel flow data) ───────────────────────────────────────
# Enterprise subscription required. Contact: https://kpler.com/contact
# Platform.Liquids covers crude oil, refined products, tanker flows.
# NEVER commit this file to version control.
KPLER_EMAIL    = ""   # enterprise account email
KPLER_PASSWORD = ""   # enterprise account password
```

**Upgrade rationale over existing `ais:hormuz_corridor`:**
The current `ais:hormuz_corridor` criterion in `macro_scorer.py` fetches FRO, STNG, and DHT equity prices and compares them against their 30-day mean to infer tanker demand. This is two levels of indirection from the underlying signal — stock prices reflect investor sentiment about tanker earnings, not vessel counts or cargo volumes transiting the Strait. Kpler provides actual VLCC/Suezmax/Aframax throughput data in kbd directly from AIS vessel tracking, updated daily. This is the ground truth the proxy was approximating.

---

### Step 2 — Three Data Series and Signal Logic

All three use the `Flows` or `FleetUtilizationSeries` resources from the official SDK.
SDK enum imports used below: `FlowsDirection`, `FlowsPeriod`, `FlowsMeasurementUnit`, `VesselTypesOil` (all from `kpler.sdk`).

---

#### Signal 1: `kpler:hormuz_crude_flows`
**Resource:** `Flows` (Platform.Liquids)
**What it measures:** Weekly crude export volume (kbd) transiting the Strait of Hormuz on large crude tankers (VLCC, Suezmax, Aframax, ULCC)
**API call:**
```python
flows.get(
    flow_direction=[FlowsDirection.Export],
    from_zones=["Strait of Hormuz"],   # validate exact name via Zones().search("Hormuz") on first run
    products=["Crude"],
    granularity=[FlowsPeriod.Weekly],
    unit=[FlowsMeasurementUnit.KBD],
    vessel_types_alt=[
        VesselTypesOil.VLCC,
        VesselTypesOil.Suezmax,
        VesselTypesOil.Aframax,
        VesselTypesOil.ULCC,
    ],
    only_realized=[True],     # exclude forecast cargoes
    with_forecast=[False],
    start_date=date.today() - timedelta(weeks=10),
    end_date=date.today(),
)
```
**Signal logic:**
- `current_kbd` = most recent completed week, summed across all VesselType columns
- `mean_8w_kbd` = mean of prior 8 completed weeks (rows `[-9:-1]`)
- `disruption_active` = `current_kbd < mean_8w_kbd × 0.85` (≥15% throughput drop vs trailing mean)
- `passed` = `disruption_active` → confirms Hormuz disruption thesis, supports energy longs

**Threshold rationale:** 15% below 8-week mean is the minimum consistent with a meaningful supply disruption rather than normal week-to-week variance. Can be tightened (10%) or relaxed (20%) via `macro_theses.json` weight adjustment without code changes.

**TTL:** 24 hours (Kpler aggregates weekly flows daily; no value in sub-daily fetches)

---

#### Signal 2: `kpler:china_crude_imports`
**Resource:** `Flows` (Platform.Liquids)
**What it measures:** Weekly crude imports to China (all origins, all vessel types) in kbd
**API call:**
```python
flows.get(
    flow_direction=[FlowsDirection.Import],
    to_zones=["China"],
    products=["Crude"],
    granularity=[FlowsPeriod.Weekly],
    unit=[FlowsMeasurementUnit.KBD],
    only_realized=[True],
    with_forecast=[False],
    start_date=date.today() - timedelta(weeks=6),
    end_date=date.today(),
)
```
**Signal logic:**
- `current_kbd` = most recent completed week
- `mean_4w_kbd` = mean of prior 4 completed weeks
- `demand_elevated` = `current_kbd > mean_4w_kbd` (imports above recent baseline)
- `passed` = `demand_elevated` → confirms China demand thesis independent of Hormuz supply side

**Thesis alignment:** China is the world's largest crude importer. Elevated import volumes confirm demand-side support for crude prices even if the Hormuz supply disruption partially resolves.

**TTL:** 24 hours

---

#### Signal 3: `kpler:global_floating_storage`
**Resource:** `FleetUtilizationSeries` (Platform.Liquids, Aggregations tier)
**What it measures:** Weekly global crude oil floating storage volume (MT) — tankers at anchor with cargo aboard for >7 days, indicating supply held off market
**API approach:**
```python
from kpler.sdk.resources.fleet_utilization_series import FleetUtilizationSeries
fleet = FleetUtilizationSeries(config_obj)
df = fleet.get(
    products=["Crude"],
    start_date=date.today() - timedelta(weeks=6),
    end_date=date.today(),
)
# Filter for floating_storage status columns:
fs_cols = [c for c in df.columns if "floating" in str(c).lower() or "storage" in str(c).lower()]
```
**NOTE:** Exact `FleetUtilizationSeries` parameter schema requires validation at
https://python-sdk.dev.kpler.com/resources/fleet_utilization_series.html when credentials are
available. If `FleetUtilizationSeries` is not included in the subscription tier, fallback is
`Vessels.get(columns=["vessel_name","vessel_status","cargo_on_board_cubic_meters"])` filtered by
`vessel_status` containing "anchor" or "floating storage" — however this is a point-in-time snapshot,
not a time series. The time-series approach via `FleetUtilizationSeries` is strongly preferred.

**Signal logic:**
- `current_mt` = most recent week floating storage MT
- `mean_4w_mt` = mean of prior 4 completed weeks
- `storage_building` = `current_mt > mean_4w_mt × 1.10` (≥10% above recent mean)
- `passed` = `storage_building` → supply accumulation confirms crude price support

**Thesis alignment:** Rising floating storage indicates producers or traders are holding product off market (contango incentive or inability to discharge at destination), which reduces effective supply and supports prices. This is complementary to Signal 1 (which measures Hormuz throughput) — floating storage can build even when Hormuz is open if demand is slack at destination ports.

**TTL:** 24 hours

---

### Step 3 — Integration Architecture

#### 3a. New module: `kpler_signal.py`

**Location:** `C:\Users\kewjr\BattureBot\kpler_signal.py` (repo root, alongside `macro_scorer.py`)

**Module responsibilities:**
1. Cache management — `data/kpler_cache.json`, per-signal sub-dicts, 24h TTL (mirrors `macro_scorer._generic_cache_get`/`_generic_cache_set` pattern exactly)
2. Three private fetch functions: `_fetch_hormuz_flows()`, `_fetch_china_imports()`, `_fetch_floating_storage()`
3. Public dispatcher: `get_kpler_signal(signal_name: str) -> Tuple[dict, bool]`
4. Graceful degradation: all fetch functions return `({"passed": False, "error": "..."}, False)` on any exception — never crash `macro_scorer`
5. Lazy SDK import: `from kpler.sdk import ...` inside each fetch function body, not at module level — prevents `ImportError` crashes when `kpler-sdk` is not yet installed

**Cache file structure** (`data/kpler_cache.json`):
```json
{
  "hormuz_crude_flows": {
    "current_kbd": 12450.3,
    "mean_8w_kbd": 15820.7,
    "pct_of_mean": 0.787,
    "disruption_active": true,
    "passed": true,
    "cached_at": "2026-06-07T04:30:00+00:00"
  },
  "china_crude_imports": {
    "current_kbd": 11340.8,
    "mean_4w_kbd": 10920.1,
    "pct_of_mean": 1.038,
    "demand_elevated": true,
    "passed": true,
    "cached_at": "2026-06-07T04:30:00+00:00"
  },
  "global_floating_storage": {
    "current_mt": 98500000.0,
    "mean_4w_mt": 87200000.0,
    "pct_of_mean": 1.130,
    "storage_building": true,
    "passed": true,
    "cached_at": "2026-06-07T04:30:00+00:00"
  }
}
```

**Full `kpler_signal.py` skeleton:**
```python
"""
kpler_signal.py — Kpler SDK fetchers for macro_scorer integration.

Provides three signal fetchers:
  kpler:hormuz_crude_flows     — Strait of Hormuz weekly crude throughput (VLCC+Suezmax+Aframax+ULCC)
  kpler:china_crude_imports    — China weekly crude imports (all origins)
  kpler:global_floating_storage — Global crude floating storage (MT)

Auth:  KPLER_EMAIL + KPLER_PASSWORD from config.py (enterprise credentials required)
SDK:   pip install kpler-sdk  (v1.0.64, Kpler official, Apache 2.0)
Docs:  https://python-sdk.dev.kpler.com/resources/flows.html
TTL:   86400s (daily data; Kpler updates once/day)
Cache: data/kpler_cache.json
"""

import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.dirname(__file__)
KPLER_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "kpler_cache.json")
KPLER_TTL = 24 * 3600


# ── Cache helpers (mirror macro_scorer._generic_cache_get/_generic_cache_set) ──

def _kpler_cache_get(key: str) -> Optional[dict]:
    try:
        with open(KPLER_CACHE_PATH) as f:
            store = json.load(f)
        entry = store.get(key, {})
        cached_at = entry.get("cached_at")
        if not cached_at:
            return None
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(cached_at)).total_seconds()
        return entry if age < KPLER_TTL else None
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return None


def _kpler_cache_set(key: str, payload: dict) -> None:
    try:
        try:
            with open(KPLER_CACHE_PATH) as f:
                store = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            store = {}
        payload["cached_at"] = datetime.now(timezone.utc).isoformat()
        store[key] = payload
        with open(KPLER_CACHE_PATH, "w") as f:
            json.dump(store, f, indent=2)
    except Exception as e:
        logger.warning("kpler_cache_set failed: %s", e)


# ── SDK client factory ──────────────────────────────────────────────────────

def _make_flows_client(platform=None):
    """Construct authenticated Flows client. Raises on missing credentials or SDK."""
    try:
        from kpler.sdk import Configuration, Platform
        from kpler.sdk.resources.flows import Flows
    except ImportError:
        raise ImportError("kpler-sdk not installed: pip install kpler-sdk")
    try:
        import config as _cfg
        email = _cfg.KPLER_EMAIL
        password = _cfg.KPLER_PASSWORD
    except (ImportError, AttributeError):
        raise RuntimeError("KPLER_EMAIL / KPLER_PASSWORD not set in config.py")
    if not email or not password:
        raise RuntimeError("KPLER_EMAIL and KPLER_PASSWORD are empty — procure credentials first")
    cfg = Configuration(platform or Platform.Liquids, email, password)
    return Flows(cfg)


# ── Signal 1: Strait of Hormuz crude export flows ──────────────────────────

HORMUZ_LOOKBACK_WEEKS = 9  # current week + 8 trailing

def _fetch_hormuz_flows() -> Tuple[dict, bool]:
    CACHE_KEY = "hormuz_crude_flows"
    cached = _kpler_cache_get(CACHE_KEY)
    if cached:
        return cached, True
    try:
        from kpler.sdk import FlowsDirection, FlowsPeriod, FlowsMeasurementUnit, VesselTypesOil
        flows = _make_flows_client()
        end = date.today()
        start = end - timedelta(weeks=HORMUZ_LOOKBACK_WEEKS + 1)
        df = flows.get(
            flow_direction=[FlowsDirection.Export],
            from_zones=["Strait of Hormuz"],
            products=["Crude"],
            granularity=[FlowsPeriod.Weekly],
            unit=[FlowsMeasurementUnit.KBD],
            vessel_types_alt=[
                VesselTypesOil.VLCC, VesselTypesOil.Suezmax,
                VesselTypesOil.Aframax, VesselTypesOil.ULCC,
            ],
            only_realized=[True],
            with_forecast=[False],
            start_date=start,
            end_date=end,
        )
        if df is None or df.empty:
            return {"passed": False, "error": "empty_response"}, False
        total = df.select_dtypes("number").sum(axis=1).dropna()
        if len(total) < 2:
            return {"passed": False, "error": "insufficient_data"}, False
        current_kbd = float(total.iloc[-1])
        trailing = total.iloc[-HORMUZ_LOOKBACK_WEEKS:-1] if len(total) >= HORMUZ_LOOKBACK_WEEKS else total.iloc[:-1]
        mean_kbd = float(trailing.mean())
        disruption_active = current_kbd < mean_kbd * 0.85
        payload = {
            "current_kbd": current_kbd,
            "mean_8w_kbd": mean_kbd,
            "pct_of_mean": current_kbd / mean_kbd if mean_kbd else None,
            "disruption_active": disruption_active,
            "passed": disruption_active,
        }
        _kpler_cache_set(CACHE_KEY, payload)
        return payload, True
    except Exception as e:
        logger.error("kpler:hormuz_crude_flows fetch failed: %s", e)
        return {"passed": False, "error": str(e)}, False


# ── Signal 2: China crude imports ──────────────────────────────────────────

CHINA_LOOKBACK_WEEKS = 5  # current week + 4 trailing

def _fetch_china_imports() -> Tuple[dict, bool]:
    CACHE_KEY = "china_crude_imports"
    cached = _kpler_cache_get(CACHE_KEY)
    if cached:
        return cached, True
    try:
        from kpler.sdk import FlowsDirection, FlowsPeriod, FlowsMeasurementUnit
        flows = _make_flows_client()
        end = date.today()
        start = end - timedelta(weeks=CHINA_LOOKBACK_WEEKS + 1)
        df = flows.get(
            flow_direction=[FlowsDirection.Import],
            to_zones=["China"],
            products=["Crude"],
            granularity=[FlowsPeriod.Weekly],
            unit=[FlowsMeasurementUnit.KBD],
            only_realized=[True],
            with_forecast=[False],
            start_date=start,
            end_date=end,
        )
        if df is None or df.empty:
            return {"passed": False, "error": "empty_response"}, False
        total = df.select_dtypes("number").sum(axis=1).dropna()
        if len(total) < 2:
            return {"passed": False, "error": "insufficient_data"}, False
        current_kbd = float(total.iloc[-1])
        trailing = total.iloc[-CHINA_LOOKBACK_WEEKS:-1] if len(total) >= CHINA_LOOKBACK_WEEKS else total.iloc[:-1]
        mean_kbd = float(trailing.mean())
        demand_elevated = current_kbd > mean_kbd
        payload = {
            "current_kbd": current_kbd,
            "mean_4w_kbd": mean_kbd,
            "pct_of_mean": current_kbd / mean_kbd if mean_kbd else None,
            "demand_elevated": demand_elevated,
            "passed": demand_elevated,
        }
        _kpler_cache_set(CACHE_KEY, payload)
        return payload, True
    except Exception as e:
        logger.error("kpler:china_crude_imports fetch failed: %s", e)
        return {"passed": False, "error": str(e)}, False


# ── Signal 3: Global crude floating storage ────────────────────────────────

STORAGE_LOOKBACK_WEEKS = 5  # current week + 4 trailing

def _fetch_floating_storage() -> Tuple[dict, bool]:
    CACHE_KEY = "global_floating_storage"
    cached = _kpler_cache_get(CACHE_KEY)
    if cached:
        return cached, True
    try:
        from kpler.sdk import Platform, Configuration
        from kpler.sdk.resources.fleet_utilization_series import FleetUtilizationSeries
        import config as _cfg
        config_obj = Configuration(Platform.Liquids, _cfg.KPLER_EMAIL, _cfg.KPLER_PASSWORD)
        fleet = FleetUtilizationSeries(config_obj)
        end = date.today()
        start = end - timedelta(weeks=STORAGE_LOOKBACK_WEEKS + 1)
        # NOTE: validate exact parameter schema at
        # https://python-sdk.dev.kpler.com/resources/fleet_utilization_series.html
        df = fleet.get(products=["Crude"], start_date=start, end_date=end)
        if df is None or df.empty:
            return {"passed": False, "error": "empty_response"}, False
        fs_cols = [c for c in df.columns if "floating" in str(c).lower() or "storage" in str(c).lower()]
        if not fs_cols:
            fs_cols = df.select_dtypes("number").columns.tolist()
        total = df[fs_cols].sum(axis=1).dropna()
        if len(total) < 2:
            return {"passed": False, "error": "insufficient_data"}, False
        current_mt = float(total.iloc[-1])
        trailing = total.iloc[-STORAGE_LOOKBACK_WEEKS:-1] if len(total) >= STORAGE_LOOKBACK_WEEKS else total.iloc[:-1]
        mean_mt = float(trailing.mean())
        storage_building = current_mt > mean_mt * 1.10
        payload = {
            "current_mt": current_mt,
            "mean_4w_mt": mean_mt,
            "pct_of_mean": current_mt / mean_mt if mean_mt else None,
            "storage_building": storage_building,
            "passed": storage_building,
        }
        _kpler_cache_set(CACHE_KEY, payload)
        return payload, True
    except Exception as e:
        logger.error("kpler:global_floating_storage fetch failed: %s", e)
        return {"passed": False, "error": str(e)}, False


# ── Public dispatcher (called from macro_scorer._evaluate_criterion()) ──────

def get_kpler_signal(signal_name: str) -> Tuple[dict, bool]:
    """
    Dispatch to the appropriate Kpler fetcher.
    Usage in macro_scorer: payload, ok = get_kpler_signal("kpler:hormuz_crude_flows")
    """
    if signal_name == "kpler:hormuz_crude_flows":
        return _fetch_hormuz_flows()
    elif signal_name == "kpler:china_crude_imports":
        return _fetch_china_imports()
    elif signal_name == "kpler:global_floating_storage":
        return _fetch_floating_storage()
    else:
        logger.warning("get_kpler_signal: unknown signal '%s'", signal_name)
        return {"passed": False, "error": f"unknown_signal:{signal_name}"}, False
```

---

#### 3b. `macro_scorer.py` changes — `_evaluate_criterion()` dispatch

**Add near top of `macro_scorer.py`** (after existing imports):
```python
try:
    import kpler_signal as _kpler_signal
    _KPLER_AVAILABLE = True
except ImportError:
    _KPLER_AVAILABLE = False
```

**Add dispatch branch in `_evaluate_criterion()`** after the `elif source == "ais:hormuz_corridor":` block:
```python
elif source.startswith("kpler:"):
    if not _KPLER_AVAILABLE:
        logger.warning("kpler_signal not available — skipping %s", source)
        return _score_unknown(criterion)
    payload, ok = fetch_cache.setdefault(
        source, _kpler_signal.get_kpler_signal(source)
    )
    if not ok or not isinstance(payload, dict):
        return _score_unknown(criterion)
    passed = bool(payload.get("passed", False))
    return {
        "passed": passed,
        "score": criterion.get("weight", 1.0) if passed else 0.0,
        "detail": payload,
        "source": source,
    }
```

**This is a coordinator-gated code change** — modifies `macro_scorer.py` (strategy evaluation logic).

---

#### 3c. `macro_theses.json` additions — hormuz_structural thesis

Add these three criterion entries to the `scoring_criteria` list of the active Hormuz thesis. **Requires coordinator approval** (strategy parameter change per CLAUDE.md).

```json
{
  "name": "kpler_hormuz_flows",
  "weight": 1.5,
  "fetch_source": "kpler:hormuz_crude_flows",
  "description": "Strait of Hormuz weekly crude throughput ≥15% below 8-week mean (VLCC+Suezmax+Aframax+ULCC)"
},
{
  "name": "kpler_china_imports",
  "weight": 1.5,
  "fetch_source": "kpler:china_crude_imports",
  "description": "China weekly crude imports above 4-week trailing mean (demand elevated)"
},
{
  "name": "kpler_floating_storage",
  "weight": 1.5,
  "fetch_source": "kpler:global_floating_storage",
  "description": "Global crude floating storage >10% above 4-week mean (supply accumulation)"
}
```

**Weight rationale:** 1.5 per signal matches the tier of the existing `maritime_insurance_drop` criterion (a real operational signal, not a market-price proxy). Three Kpler signals contribute a maximum of +4.5 to the thesis score — meaningful but not dominant. Weight is adjustable via `macro_theses.json` without code changes.

---

#### 3d. `OPERATIONAL_CRITERIA` update in `macro_scorer.py`

The `OPERATIONAL_CRITERIA` frozenset drives the `noise_dip_flag` logic. Kpler signals are real operational/vessel-flow signals (same tier as `ais_tanker_transit`) and should be added when credentials are active.

**Proposed addition (coordinator-gated — strategy parameter):**
```python
OPERATIONAL_CRITERIA = frozenset({
    "ais_tanker_transit",
    "firms_refinery_activity",
    "maritime_insurance_drop",
    # Add these when Kpler is active and parallel-validated:
    "kpler_hormuz_flows",
    "kpler_china_imports",
    "kpler_floating_storage",
})
```

Do NOT apply this change until parallel validation is complete (see Step 4 below).

---

### Step 4 — Deployment Sequence (post-credential procurement)

1. **Coordinator:** Procure Kpler enterprise subscription; fill in `KPLER_EMAIL`/`KPLER_PASSWORD` in `config.py`
2. **Coordinator:** `pip install kpler-sdk` on BattureBot host machine
3. **Implementation:** Create `kpler_signal.py` per skeleton above
4. **Zone name validation:** Run `Zones(config_obj).search("Hormuz")` to confirm exact zone string used by Kpler; adjust `from_zones=["..."]` in `_fetch_hormuz_flows()` accordingly
5. **FleetUtilizationSeries schema validation:** Confirm available parameters and column names for floating storage split; adjust Signal 3 accordingly (or implement Vessels snapshot fallback if unavailable on subscription tier)
6. **Add dispatch branch** to `macro_scorer._evaluate_criterion()`
7. **Parallel validation — 2 weeks:** Add Kpler criteria to `macro_theses.json` BUT keep `ais:hormuz_corridor` active simultaneously; compare signal agreement. If Kpler and equity proxy agree >80% of trading days → proxy can be deprecated
8. **Backtest:** Run `python backtester.py --walkforward` with new signal combination. Must achieve ≥2.99 OOS Sharpe before going live. Per CLAUDE.md: implement the higher-tested result only
9. **Coordinator approval:** Review backtest results; approve final `macro_theses.json` weights and `OPERATIONAL_CRITERIA` addition
10. **Deprecate proxy:** Remove or zero-weight `ais:hormuz_corridor` criterion after Kpler is validated

---

### Step 5 — Coordinator Actions Required

| Action | Owner | Priority | Gate |
|--------|-------|----------|------|
| Procure Kpler enterprise subscription | Coordinator | HIGH | Blocks all implementation |
| Append KPLER_EMAIL/KPLER_PASSWORD to config.py | Coordinator (after procurement) | HIGH | Blocks implementation |
| Approve `macro_scorer.py` dispatch branch | Coordinator | HIGH | strategy code change |
| Approve proposed `macro_theses.json` weights (1.5 per signal) | Coordinator | MEDIUM | strategy parameter |
| Approve `OPERATIONAL_CRITERIA` addition | Coordinator | MEDIUM | strategy parameter |
| Approve parallel-validation plan (2 weeks) and backtest threshold | Coordinator | MEDIUM | |
| Review backtest results before live deployment | quant-analyst + coordinator | MEDIUM | per CLAUDE.md |

---

### Notes and Caveats

1. **Zone name validation:** `"Strait of Hormuz"` is the assumed Kpler zone string. The actual name in Kpler's taxonomy must be confirmed via `Zones(config_obj).search("Hormuz")` on first authenticated run. Alternatives may include "Persian Gulf" or a combination of origin sub-zones. The signal logic is robust to zone name correction — only the string in `from_zones=[...]` changes.

2. **`FleetUtilizationSeries` subscription tier:** This resource is listed under Aggregations in the SDK. It may require a higher subscription tier than basic Flows access. If unavailable, Signal 3 degrades to `Vessels.get()` snapshot — a point-in-time count of vessels in floating-storage status, not a time series. The time-series approach is preferred; the snapshot is a usable fallback.

3. **`VesselTypesOil` enum values (from SDK docs):** `Aframax`, `Panamax`, `ProductTanker`, `SmallTanker`, `Suezmax`, `ULCC`, `VLCC`. Signal 1 uses VLCC + Suezmax + Aframax + ULCC (the four classes that carry bulk crude in significant volumes; Panamax and smaller primarily carry products, not crude).

4. **`with_forecast=False` / `only_realized=True`:** Both set to exclude Kpler's in-house predicted cargoes. Macro signals should reflect confirmed vessel movements only.

5. **Data freshness and cost:** Each `Flows.get()` call counts against the subscription quota. The 24h cache ensures at most 3 API calls per day total across all three signals. This is negligible relative to any enterprise Kpler subscription tier.

6. **Backtest constraint:** Any `macro_theses.json` weight changes must be validated via `python backtester.py --walkforward` against the 2.99 OOS Sharpe baseline before going live. Per CLAUDE.md: "implement the higher-tested result." If all weight combinations degrade Sharpe below 2.80, report to coordinator — do not implement.

7. **Do NOT deprecate `ais:hormuz_corridor` until Kpler is validated:** The equity proxy is imperfect but operational. Keep it live during the parallel-validation window. The goal is improvement, not disruption.

---

**PENDING_REVIEW — Do NOT modify `config.py`, `macro_theses.json`, `macro_scorer.py`, or place any orders. Implementation is fully gated on enterprise credential procurement and coordinator approval of strategy weight changes per CLAUDE.md.**


---
<!-- PENDING_REVIEW | 2026-06-07T22:18:21.750563-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-07T22:18:21.749630-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.156 vs proxy=1.401, breach=125.3%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.679 vs proxy=0.416, breach=63.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.815 vs proxy=0.501, breach=62.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-07T23:04:57.936084-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-07T23:04:57.935193-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.156 vs proxy=1.401, breach=125.3%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.679 vs proxy=0.416, breach=63.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.815 vs proxy=0.501, breach=62.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-07T23:23:46.368809-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-07T23:23:46.367263-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.156 vs proxy=1.401, breach=125.3%)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.679 vs proxy=0.416, breach=63.0%)
- **XOVR** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.815 vs proxy=0.501, breach=62.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-08T00:59:15.073605-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-08T00:59:15.073013-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=108.7%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=98.4%, reddit=bearish_and_quiet)
- **DDOG** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.0%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=210.9%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=104.9%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=195.1%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=174.0%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=75.8%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=92.9%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-08T22:13:56.430480-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-08T22:13:56.429714-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=119.4%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.7%, reddit=bearish_and_quiet)
- **COTY** → SURFACE_TO_WATCHLIST
  - IV spike (iv=3.156 vs proxy=1.371, breach=130.3%)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=215.9%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=107.7%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=223.5%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.1%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=83.6%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=96.0%, reddit=bearish_and_quiet)
- **XLV** → SURFACE_TO_WATCHLIST
  - IV spike (iv=0.721 vs proxy=0.401, breach=79.6%)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

---
<!-- PENDING_REVIEW | 2026-06-08T22:14:40.720188-04:00 -->
## Bluesky Credibility Discovery
Generated: 2026-06-08T22:14:40.719911-04:00

_All entries are PENDING_REVIEW. Coordinator must evaluate before any handle is added to signal feeds._

### Follow-Graph (one hop) — 1 new candidate(s)
- `dgraham.bsky.social` (follows `richardrubindc.bsky.social`)

To grant credibility: edit `data/bluesky_credible_accounts.json` and change `status` from `PENDING_REVIEW` to `credible`.  Coordinator approval required.

---
<!-- PENDING_REVIEW | 2026-06-09T00:53:49.858414-04:00 -->
## Pre-Earnings Signal Surfacing
Generated: 2026-06-09T00:53:49.858099-04:00

_Detection-only signals — these flag candidates worth scoring, not trades._

- **AMD** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=119.4%, reddit=bearish_and_quiet)
- **CIEN** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=89.7%, reddit=bearish_and_quiet)
- **DELL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=215.9%, reddit=bearish_and_quiet)
- **HPE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=107.7%, reddit=bearish_and_quiet)
- **LDOS** → SURFACE_TO_WATCHLIST
  - analyst cluster (2 raises, max PT raise=0.0%)
- **MRVL** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=223.5%, reddit=bearish_and_quiet)
- **MU** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=201.1%, reddit=bearish_and_quiet)
- **OBE** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=83.6%, reddit=bearish_and_quiet)
- **USO** → SURFACE_TO_WATCHLIST
  - sentiment divergence (ytd=96.0%, reddit=bearish_and_quiet)

_PENDING_REVIEW — coordinator must approve before adding to watchlist.json._

<!-- PENDING_REVIEW | 2026-06-09T00:00:00-04:00 -->
## N-010: HEDGE_TENOR_BACKTEST — Near-Month vs 60-90 DTE Hedge Cost Drag (HIGH IV names)

**Status:** PENDING_REVIEW — validation backtest for a hedge-selection change ALREADY SHIPPED under coordinator sign-off (2026-06-09). Do NOT block; this quantifies/confirms the change after the fact.

**Context.** Coordinator-directed change (2026-06-09, XOVR/AAPL lesson): near-month (~30 DTE) protective puts on high-IV names burn theta too fast when the underlying trends away from the strike. `swing_trading_bot_v2._place_hedge` now selects hedge tenor by IV regime:
- HIGH IV (30d realized vol > 60% annualized **OR** IV rank > 75) → 60-90 DTE protective put (target ~75 DTE, search window [today+60, today+90]).
- NORMAL IV → unchanged nearest-monthly (~30 DTE) put.
New helpers: `_is_high_iv`, `_realized_vol_30d`, `_hedge_expiry_window`, `_third_friday_on_or_after`. Unit-tested in `tests/test_batturebot.py::TestHedgeTenorSelection` (9 tests, green).

**Task (quant-analyst).** Quantify the cost-drag difference between near-month and 60-90 DTE protective puts on high-IV underlyings, and validate that the 60-90 DTE rule reduces realized hedge cost drag without materially weakening downside protection.

1. **Universe:** historical high-IV hedge episodes — any underlying where 30d realized vol > 60% annualized at hedge-placement time. Reconstruct from `data/active_hedges.json` history + trade log, plus a synthetic sweep over S&P names that crossed the 60% RV threshold.
2. **Compare two policies** holding entry/strike (5% OTM) constant:
   - A: ~30 DTE near-month put (old behavior).
   - B: 60-90 DTE put (~75 DTE) (new behavior).
3. **Metrics per policy:** total premium paid, theta decay realized over the holding period (mark-to-expiry or mark-to-exit), protection payoff in down moves, and net hedge cost drag as % of underlying notional. Report distribution, not just means (high-IV tails matter).
4. **Decision criterion (per CLAUDE.md "implement the higher-tested result"):** if B reduces mean+median net cost drag at equal-or-better downside protection, the shipped change is confirmed. If B underperforms A on a risk-adjusted basis, flag for coordinator to revert/tune (e.g. adjust the DTE band or the 60%/75 thresholds). Also evaluate whether a defined-risk **put vertical** (buy ATM/slightly-OTM, sell ~5-10% further OTM) beats the single long put on net drag — the coordinator instruction allows a spread as an alternative; it is NOT yet implemented (single-leg only, to keep the live hedge-release path single-leg).
5. **Constraints:** Do NOT modify `config.py` or place orders. Backtest/research only. Use `WF_SPLIT_DATE = "2014-01-01"`. Write findings to your agent log under tag NIGHT_REVIEW and report the score-backed recommendation here.

_PENDING_REVIEW — coordinator reviews backtest results; the live code change is already in effect per sign-off and is not gated on this backtest._

---

<!-- PENDING_REVIEW | ROTATION ENGINE design 2026-06-09 -->
## N-011: Cross-layer conviction score STORAGE (prerequisite for rotation)

**Status:** PENDING_REVIEW — coordinator sign-off required before any live code (touches `swing_trading_bot_v2.py` startup path; new state file only, no `config.py`, no order paths).
**Design doc:** `agents/design_rotation_engine.md` §1. **Prerequisite for:** N-013.

**Problem (verified 2026-06-09):** `Position.score` exists only in-memory and is populated *only* when the running bot opens a position (`swing_trading_bot_v2.py:2906`). There is **no startup reconstruction** of `open_positions` from broker + `trade_log.jsonl`. After any restart (poison pill, NSSM reload, the daily 5 PM hard-exit, crash), `open_positions` is empty while equity positions stay live, so the existing conviction gate at `:2619` (`signal.confluence_score <= best_score*1.10`) silently no-ops — incumbent conviction is invisible most of the day.

**Task:**
1. Add a durable conviction store `data/position_conviction.json` keyed by `(layer, symbol)` with fields `{score, scale, entry_date, order_id, last_rescored, sector}` (see design §1.3 for schema).
2. Write to it on every confirmed entry across ALL layers (SWING/HOLD/MOONSHOT/FOREX-ETF/FOREX-OANDA), alongside the existing `trade_log` append.
3. Add `_reconcile_conviction_ledger()` running at startup *after* `_reconcile_bp_ledger()`. For each live broker position lacking a conviction entry, backfill `score` from the most recent matching `action:"entry"` line in `trade_log.jsonl`. If no log line exists (coordinator-directed manual trade), set `score: null` and tag `conviction_unknown: true`.
4. Hydrate `open_positions[symbol].score` from this file at startup so the `:2619` gate works immediately (not just same-session entries).
5. Rotation must use **live re-scored conviction when available, entry score as fallback**.
6. Unit tests in `tests/test_batturebot.py`: restart-survives-conviction, manual-trade-tagged-unknown, backfill-from-trade-log.

**Constraints:** New state file + startup reconcile only. No `config.py`, no order placement. Reuse the existing `trade_log.jsonl` read/write helpers (`:325`, `:334`). Validate from fresh broker state per CLAUDE.md.

_PENDING_REVIEW — prerequisite; build behind no behavior change (pure bookkeeping until N-013 consumes it)._

---

<!-- PENDING_REVIEW | ROTATION ENGINE design 2026-06-09 -->
## N-012: Equity SECTOR concentration limits (cross-layer)

**Status:** PENDING_REVIEW — coordinator sign-off required (adds `SECTOR_MAX_PCT` to `config.py`; new sector-map data file).
**Design doc:** `agents/design_rotation_engine.md` §4.

**Problem (verified 2026-06-09):** `concentration_guard.py` enforces only a per-*symbol* notional cap (10%/20%) for the overnight-hedge policy. There is **no sector concentration cap and no GICS/sector mapping for equities** anywhere in the repo. Nothing prevents the book from going 60%+ into a single sector (e.g. NVDA+AVGO+SMH+AMD all Technology).

**Task:**
1. Build `data/sector_map.json` ({symbol: GICS sector}) for all watchlist symbols. Source order: S&P 500 constituents file in `data/` if present → committed public GICS list → hand-curated for the ~60 watchlist names. ETFs → synthetic sector by dominant exposure (XLF→Financials, XLE→Energy, SMH/QQQ→Technology, SPY→Broad, GLD→Gold, FXY→FX).
2. Persist `sector` into `position_conviction.json` (N-011) at entry so it is available at runtime with no live lookup.
3. Add `SECTOR_MAX_PCT = 0.30` to `config.py`. Enforce: no more than 30% of **total portfolio equity** (cross-layer) in one sector. Check at the entry/rotation-target call site alongside the existing concentration check.
4. (Phase 2, optional) coarse correlation-cluster tagging so highly-correlated cross-sector names share a cluster cap. Start GICS-only; add clusters only if backtest shows GICS under-controls drawdown.
5. Unit tests: cap-blocks-overconcentrated-entry, ETF-sector-mapping, total-equity-cross-layer-denominator.

**Constraints:** `config.py` change is coordinator-gated (this task proposes it; do not self-apply). No order paths. Sector map is static data — no live feed dependency.

_PENDING_REVIEW — independent of N-013 internals, but N-013's rotation-target check consumes the sector cap._

---

<!-- PENDING_REVIEW | ROTATION ENGINE design 2026-06-09 -->
## N-013: Cross-layer ROTATION ENGINE (depends on N-011 + N-012)

**Status:** PENDING_REVIEW — coordinator sign-off required (adds rotation config block to `config.py`; modifies entry decision + adds exit/enter state machine in `swing_trading_bot_v2.py`). **Ships behind `ROTATION_ENABLED=False`.**
**Design doc:** `agents/design_rotation_engine.md` (full). **Depends on:** N-011 (conviction store), N-012 (sector cap).

**Task:**
1. **CI normalization** (`capital_ledger.py` or rotation module): threshold-anchored linear map to a 0–100 Conviction Index — entry threshold→CI 50, layer ceiling→CI 100 (design §2). Ceilings/thresholds from `ROTATION_LAYER_CEILINGS`/`ROTATION_LAYER_THRESHOLDS` config.
2. **`capital_ledger.py`** (pure read): `get_unified_capital()` netting Alpaca BP + `bp_encumbered.json` + hedge premium and OANDA `get_account()` margin into one view, without double-counting FX-ETF (Alpaca pool) vs OANDA gold (separate margin pool). Design §5.
3. **Rotation trigger** (design §3): fire only if `CI(C) - CI(weakest_incumbent) >= max(ROTATION_MIN_CI_DELTA=12, friction_hurdle)`, where friction_hurdle = spread + commission + gap-risk buffer + hedge-unwind cost **+ tax_adjusted_exit_cost** mapped to CI. **Rotation is the fallback only when free capital is insufficient** — if `total_available_usd` covers the candidate, just enter (no displacement). Evolve the existing `:2619` gate to *displace* rather than *block*.
   3a. **Tax-aware exit cost** (design §7A) — implement `tax_adjusted_exit_cost(position, current_price, cfg)`. Confirmed 2026-06-09: `entry_date` is in `trade_log` entry lines + `Position.entry_time`; unrealized P&L is computed live (`:4087` / broker `unrealized_plpc`), not persisted. Logic: gated by `TAX_AWARE` (default False on paper → hard 0); LTCG shaping makes the differential **higher** near/after 365 days with gains (charge avoidable short−long tax, ramped over the last ~60 days); losses return 0 cost but trigger the **wash-sale gate** (no re-entry of the same ticker within 30 days — use `data/wash_sale_block.json` + substitute instrument; applies to ALL entry paths); OANDA forex returns 0 (short-term by nature, standard friction only).
4. **Churn limits** (design §3.3): `ROTATION_MAX_PER_DAY=1` (persisted, restart-survives), 24h per-position cooldown, 2-cycle incumbent hysteresis, hard-exclude `conviction_unknown` / mid-exit / coordinator-directed positions, HOLD not a source by default, no new rotation in last 45 min.
5. **Execution state machine** (design §6): equities sequential exit-confirmed-then-enter via `data/pending_rotation.json` (durable, resumes/reverts across restart); step-4 re-validates the target still clears threshold+sector after the exit wait, else aborts and banks cash; forex near-simultaneous; **cross-broker rotation DISABLED phase 1** (`ROTATION_CROSS_BROKER=False`). Reuse the orphan-stop-cancel and hedge-release paths — do not reinvent (see [[orphan_hedge_breakeven_churn]]).
6. **Config block** in `config.py` per design §8, all coordinator-gated, master switch `ROTATION_ENABLED=False`. Includes tax block: `TAX_AWARE=False` (flip True on Schwab live — see migration checklist), `TAX_RATE_SHORT=0.37`, `TAX_RATE_LONG=0.20`, `LTCG_PROXIMITY_DAYS_START=305`, `WASH_SALE_WINDOW_DAYS=30`.
7. **Backtest gate** (per "implement the higher-tested result"): walk-forward (`WF_SPLIT_DATE="2014-01-01"`) of the rotation policy vs hold-the-book; must not degrade Sharpe/MDD before the flag flips live. Report score here. Unit tests in `tests/test_batturebot.py` for trigger math, churn caps, the state machine (including mid-rotation restart), and the tax layer (TAX_AWARE off = 0 cost; LTCG-proximity raises the hurdle near day 365; wash-sale gate blocks same-ticker re-entry within 30d; OANDA returns 0). The score-differential sweep that calibrates `ROTATION_MIN_CI_DELTA` is **N-014** (quant-analyst) — do not hard-set the delta live until N-014 reports.

**Constraints:** `config.py` and order-path changes are coordinator-gated — build behind the OFF flag, unit-test + backtest, do NOT enable live without sign-off. No simultaneous order-placing tasks (CLAUDE.md Hard rules). Validate broker state fresh before any exit/enter.

**Open questions for coordinator** (design §10): CI ceiling calibration; HOLD-as-source; cross-broker policy; exact `ROTATION_MIN_CI_DELTA` (12 CI ≈ 1.4 raw vs 13 CI ≈ 1.5 raw); the Sharpe/MDD bar for enabling.

_PENDING_REVIEW — design complete; implementation gated on coordinator sign-off and N-011/N-012 landing first._

---

<!-- PENDING_REVIEW | ROTATION ENGINE design 2026-06-09 -->
## N-014: Backtest the rotation score-differential threshold (quant-analyst)

**Status:** PENDING_REVIEW — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Design doc:** `agents/design_rotation_engine.md` §3, §7A.7. **Calibrates:** `ROTATION_MIN_CI_DELTA` for N-013; informs the `ROTATION_ENABLED` go-live decision.

**Question:** at what score differential does rotation create net value? Does the higher Sharpe from rotating into better setups outweigh (a) round-trip friction and (b) **missed continuation** from positions exited early?

**Task:**
1. Backtest the rotation policy at score differentials of **1.0, 1.5, 2.0, 2.5 raw SWING points** (map to CI for cross-layer; ~9, 13, 18, 22 CI). Use `backtester.py` walk-forward, `WF_SPLIT_DATE = "2014-01-01"`.
2. **Measure per threshold:** portfolio Sharpe & Sortino, max drawdown, turnover/rotations-per-year, realized friction drag, and — critically — **forgone return from exited positions** (track what each rotated-out position *would* have returned over the candidate's subsequent hold; this is the "missed continuation" cost the coordinator flagged). Net edge = (Sharpe gain from upgraded setups) − (friction + forgone continuation).
3. **Run each threshold twice:** with the tax-cost layer OFF (paper/`TAX_AWARE=False`) and ON (`TAX_AWARE=True`, 37%/20%). A higher optimal differential under TAX_AWARE is expected and acceptable — report both optima.
4. **Sensitivity:** how does the optimal differential shift with `ROTATION_MAX_PER_DAY` (1 vs 2) and with the HOLD-as-source flag on/off?
5. **Deliverable:** score-backed recommendation for `ROTATION_MIN_CI_DELTA` (paper and live values), the Sharpe/MDD bar rotation clears vs. hold-the-book, and a go/no-go on `ROTATION_ENABLED`. Per CLAUDE.md "implement the higher-tested result" — the live delta is whatever this backtest scores highest, not the §3 default of 12.

**Constraints:** Backtest/research only. Do NOT modify `config.py` or place orders. Write findings to `agents/agent_quant_log.md` under tag NIGHT_REVIEW and report the recommendation here.

_PENDING_REVIEW — depends on N-013 internals existing in backtestable form (or a standalone rotation-sim harness in `backtester.py`); coordinator reviews before any live delta is set._

---

<!-- PENDING_REVIEW | FOREX multi-pair expansion 2026-06-09 -->
## N-015: Backtest multi-pair forex vs XAU-only baseline (quant-analyst)

**Status:** PENDING_REVIEW — research/backtest only. NO `config.py`, NO orders. **Owner: `quant-analyst` agent.**
**Context:** Live `forex_bot.py` was expanded 2026-06-09 from single-instrument XAU_USD to a 9-instrument universe (XAU_USD, XAG_USD + 7 majors: EUR_USD, GBP_USD, USD_JPY, AUD_USD, USD_CAD, USD_CHF, NZD_USD) with concurrent positions and a **concentration-first** guard stack: (i) one position per instrument; (ii) a precious-metals **correlation bucket** — XAU/XAG max one open; (iii) a **net-directional concentration cap** — no STACKED currency (≥2 positions same direction) may exceed `CONCENTRATION_CAP_PCT = 0.33` of total open notional (`concentration_breach`); (iv) **conviction-ranked** greedy admission so the stronger of two correlated signals wins. DXY filter restricted to metals only. Each open position now persists an `entry_score` (the `conviction_score`, an ATR-normalised trend-strength heuristic) in `data/forex_bot_state.json["positions"]`. The source-of-truth backtester (`forex_backtester.py`) is still **XAU-only** and must be extended before this expansion can be validated.

**Cross-layer note (coordinator direction):** the `entry_score`-per-position contract is deliberate — a FUTURE cross-layer portfolio manager will compare forex `conviction_score` against equity/futures conviction for rotation. Do NOT build that manager here; just ensure any backtester extension carries the same per-position score so the policy is testable when that layer lands. This is the same conviction-index framing as the ROTATION ENGINE (N-013) / score-differential work (N-014) — forex is intended to plug into it.

**Question:** does the multi-pair universe improve risk-adjusted return vs trading XAU alone, after the concentration guard, or does it just add correlated USD beta? And does conviction-ranked selection beat naive first-come admission?

**Task:**
1. Extend `forex_backtester.py` to load and prepare the full 9-instrument universe (daily bars). Data: OANDA candles (preferred, matches live) or yfinance proxies (`EURUSD=X`, `GBPUSD=X`, `JPY=X`→USDJPY, `AUDUSD=X`, `CAD=X`, `CHF=X`, `NZDUSD=X`, `GC=F`/`XAUUSD=X`, `SI=F`/`XAGUSD=X`). Note the yfinance Stooq/quote caveats in MEMORY and `logs/forex_strategy_notes.md`.
2. Port the live concentration model into the sim EXACTLY (mirror `forex_bot.py` so live == source of truth): one-per-instrument, metals bucket (max 1 of XAU/XAG), `concentration_breach` (stacking-aware net-directional cap at `CONCENTRATION_CAP_PCT`), conviction-ranked greedy admission via `conviction_score`, DXY filter **metals-only**, all other gates (trend align, EMA200, second-touch, blackout, vol hedge) unchanged. Persist `entry_score` per simulated position.
3. Walk-forward: keep the forex IS/OOS split (`forex_backtester.START_DATE` / IS→2023-12-31 / OOS 2024→present). Report per-instrument and **portfolio** Sharpe, Sortino, max drawdown, profit factor, win rate, turnover, and realised per-currency concentration over time.
4. **Compare configs:** (a) XAU-only baseline (current); (b) full 9-instrument with the full concentration stack; (c) full 9-instrument **without** the concentration guard (isolate its contribution); (d) full 9-instrument with concentration but **naive first-come** admission instead of conviction-ranked (isolate the value of conviction ranking). Net edge = Sharpe(b) − Sharpe(a); guard effect = (b) − (c); conviction-ranking effect = (b) − (d).
5. **Calibrate `CONCENTRATION_CAP_PCT`** — sweep {0.25, 0.33, 0.50} for portfolio Sharpe at acceptable MDD; the live 0.33 is a prior, not a validated optimum. Also sweep the metals bucket (1 vs 2 metals).
6. **Validate `conviction_score`** — is ATR-normalised (EMA9−EMA21)+(EMA21−EMA50)+(Close−EMA200) actually monotonic with forward return? Propose a stronger conviction proxy if one scores better (this is the score the cross-layer PM will consume, so it must be sound).
7. **Tie-in to flagged item 18** (human_action_required.md): the FX-major notional-sizing fix is a prerequisite for a *realistic* multi-pair P&L AND for the concentration cap to bite correctly — the cap is notional-based, and under the current oz-based stub XAU notional dwarfs FX notional, so 0.33's effect is sizing-dependent. Run the comparison with the proposed risk-based FX sizing (1–2% per trade off the 1.5×ATR stop), not the oz stub, and report both. If sizing is left as-is, FX P&L is near zero, the cap mis-weights metals vs FX, and the comparison understates the universe's value.

**Constraints:** Backtest/research only. Do NOT modify `config.py`, the live `forex_bot.py` order path, or place orders. The live instrument-list + concentration change already shipped (tested, 413 green); this task **validates** it and feeds the sizing decision. Write findings to `agents/agent_quant_log.md` under tag NIGHT_REVIEW and report the recommendation here. Per CLAUDE.md "implement the higher-tested result" — if XAU-only scores higher than multi-pair, flag it for the coordinator to consider reverting the universe.

_PENDING_REVIEW — backtester extension required first; coordinator reviews before any sizing change or universe revert._

---
