## CONSTRAINT MODEL v2 -- Roth IRA $100K + 3-level active account

_Generated 2026-05-31 11:09 by `agents/scratch/sizing_multi_account.py` (research only -- no orders)._  
_Builds on the v1 `## $10K LIVE ACCOUNT CONSTRAINT MODEL` section. Prices: local `data/*.csv` where present, else `quotes_supplement.json` (live fetch). Premium = realized-vol estimate (sigma from ATR%); **confirm against a live chain** (`options_broker.py` / `_euad_put_chain.py`) before trading._

**STATUS: PENDING_REVIEW** -- watchlist/sizing/account-profile changes require sign-off.

### A. Active trading account -- $10K vs $15K vs $20K (taxable, directional equity)

Per-position cap = 15% of equity (v1 recommendation) = $1,500 / $2,250 / $3,000. `good`=cap buys >= 5 whole shares (usable granularity); `marg`=3-4; `coarse`<=2 (ETF-substitute). `CSP%`=one ATM put's collateral as % of account.

| SYM | Price | ATR% | mw@10k | mw@15k | mw@20k | Granularity 10/15/20 | 100-lot ok? (any) | Good-granularity at | CSP collat % 10/15/20 |
|-----|------:|-----:|-------:|-------:|-------:|:--------------------:|:-----------------:|:-------------------:|:---------------------:|
| EQIX | 1079.79 | 2.0% | 1 | 2 | 2 | coarse/coarse/coarse | no | >$20K (ETF) | 1080%/720%/540% |
| LLY | 1065.00 | 2.8% | 1 | 2 | 2 | coarse/coarse/coarse | no | >$20K (ETF) | 1065%/710%/532% |
| GEV | 1038.74 | 4.3% | 1 | 2 | 2 | coarse/coarse/coarse | no | >$20K (ETF) | 1039%/692%/519% |
| GS | 996.73 | 2.5% | 1 | 2 | 3 | coarse/coarse/marg | no | >$20K (ETF) | 997%/664%/498% |
| MU | 751.00 | 6.3% | 1 | 2 | 3 | coarse/coarse/marg | no | >$20K (ETF) | 751%/501%/376% |
| SPY | 745.64 | 1.0% | 2 | 3 | 4 | coarse/marg/marg | no | >$20K (ETF) | 746%/497%/373% |
| QQQ | 738.31 | 1.4% | 2 | 3 | 4 | coarse/marg/marg | no | >$20K (ETF) | 738%/492%/369% |
| META | 610.26 | 2.5% | 2 | 3 | 4 | coarse/marg/marg | no | >$20K (ETF) | 610%/407%/305% |
| SMH | 598.93 | 3.1% | 2 | 3 | 5 | coarse/marg/good | no | $20K | 599%/399%/299% |
| AMD | 467.51 | 5.4% | 3 | 4 | 6 | marg/marg/good | no | $20K | 468%/312%/234% |
| TSLA | 426.01 | 3.9% | 3 | 5 | 7 | marg/good/good | no | $15K | 426%/284%/213% |
| MSFT | 418.57 | 2.6% | 3 | 5 | 7 | marg/good/good | no | $15K | 419%/279%/209% |
| AVGO | 414.14 | 3.5% | 3 | 5 | 7 | marg/good/good | no | $15K | 414%/276%/207% |
| UNH | 388.47 | 2.4% | 3 | 5 | 7 | marg/good/good | no | $15K | 388%/259%/194% |
| GOOGL | 382.97 | 2.6% | 3 | 5 | 7 | marg/good/good | no | $15K | 383%/255%/191% |
| HD | 313.07 | 2.7% | 4 | 7 | 9 | marg/good/good | no | $15K | 313%/209%/157% |
| AAPL | 308.82 | 1.9% | 4 | 7 | 9 | marg/good/good | no | $15K | 309%/206%/154% |
| JPM | 306.38 | 2.0% | 4 | 7 | 9 | marg/good/good | no | $15K | 306%/204%/153% |
| CEG | 294.07 | 4.4% | 5 | 7 | 10 | good/good/good | no | $10K | 294%/196%/147% |
| IWM | 290.43 | 1.6% | 5 | 7 | 10 | good/good/good | no | $10K | 290%/194%/145% |
| AMZN | 266.32 | 2.5% | 5 | 8 | 11 | good/good/good | no | $10K | 266%/178%/133% |
| SNOW | 255.55 | 5.1% | 5 | 8 | 11 | good/good/good | no | $10K | 256%/170%/128% |
| ADSK | 240.99 | 3.6% | 6 | 9 | 12 | good/good/good | no | $10K | 241%/161%/120% |
| DDOG | 222.32 | 4.4% | 6 | 10 | 13 | good/good/good | no | $10K | 222%/148%/111% |
| NVDA | 215.33 | 3.5% | 6 | 10 | 13 | good/good/good | no | $10K | 215%/144%/108% |
| CVX | 191.43 | 2.4% | 7 | 11 | 15 | good/good/good | no | $10K | 191%/128%/96% |
| XOM | 154.92 | 2.9% | 9 | 14 | 19 | good/good/good | no | $10K | 155%/103%/77% |
| XLV | 149.47 | 1.4% | 10 | 15 | 20 | good/good/good | no | $10K | 149%/100%/75% |
| PLTR | 136.88 | 4.0% | 10 | 16 | 21 | good/good/good | no | $10K | 137%/91%/68% |
| USO | 129.09 | 5.2% | 11 | 17 | 23 | good/good/good | no | $10K | 129%/86%/65% |
| SBUX | 103.11 | 2.5% | 14 | 21 | 29 | good/good/good | no | $10K | 103%/69%/52% |
| UAL | 99.96 | 4.4% | 15 | 22 | 30 | good/good/good | no | $10K | 100%/67%/50% |
| IPAR | 94.37 | 3.3% | 15 | 23 | 31 | good/good/good | no | $10K | 94%/63%/47% |
| DAL | 76.14 | 3.5% | 19 | 29 | 39 | good/good/good | no | $10K | 76%/51%/38% |
| XLE | 56.29 | 2.4% | 26 | 39 | 53 | good/good/good | no | $10K | 56%/38%/28% |
| BAC | 51.80 | 2.1% | 28 | 43 | 57 | good/good/good | no | $10K | 52%/35%/26% |
| XLF | 51.58 | 1.3% | 29 | 43 | 58 | good/good/good | no | $10K | 52%/34%/26% |
| NKE | 44.67 | 2.8% | 33 | 50 | 67 | good/good/good | no | $10K | 45%/30%/22% |
| LUV | 40.86 | 4.0% | 36 | 55 | 73 | good/good/good | no | $10K | 41%/27%/20% |
| SMCI | 35.58 | 6.1% | 42 | 63 | 84 | good/good/good | no | $10K | 36%/24%/18% |
| CSGP | 33.95 | 4.7% | 44 | 66 | 88 | good/good/good | no | $10K | 34%/23%/17% |
| CCL | 25.98 | 4.8% | 57 | 86 | 115 | good/good/good | yes | $10K | 26%/17%/13% |
| COTY | 2.13 | 6.1% | 704 | 1056 | 1408 | good/good/good | yes | $10K | 2%/1%/1% |

**$10K:** good-granularity 25 (CSGP, NVDA, AMZN, BAC, XLF, XOM, CVX, XLE, XLV, NKE, SBUX, IWM, SNOW, DDOG, PLTR, IPAR, COTY, CCL, UAL, LUV, DAL, USO, CEG, ADSK, SMCI); marginal 9; coarse/ETF-only 9. 100-share lots affordable: COTY. CSP collateral <= 25% of acct: COTY.
**$15K:** good-granularity 33 (AAPL, CSGP, MSFT, NVDA, GOOGL, AMZN, TSLA, JPM, BAC, XLF, XOM, CVX, XLE, UNH, XLV, AVGO, HD, NKE, SBUX, IWM, SNOW, DDOG, PLTR, IPAR, COTY, CCL, UAL, LUV, DAL, USO, CEG, ADSK, SMCI); marginal 5; coarse/ETF-only 5. 100-share lots affordable: COTY. CSP collateral <= 25% of acct: CSGP, COTY, CCL, SMCI.
**$20K:** good-granularity 35 (AAPL, CSGP, MSFT, NVDA, GOOGL, AMZN, TSLA, JPM, BAC, XLF, XOM, CVX, XLE, UNH, XLV, AMD, AVGO, SMH, HD, NKE, SBUX, IWM, SNOW, DDOG, PLTR, IPAR, COTY, CCL, UAL, LUV, DAL, USO, CEG, ADSK, SMCI); marginal 5; coarse/ETF-only 3. 100-share lots affordable: COTY, CCL. CSP collateral <= 25% of acct: CSGP, NKE, COTY, CCL, LUV, SMCI.

**What changes as the active account grows (the decision the user is making):**
- **$10K -> $15K** moves into good granularity: AAPL, MSFT, GOOGL, TSLA, JPM, UNH, AVGO, HD.
- **$15K -> $20K** moves into good granularity: AMD, SMH.
- **Round-lot rule never resolves** at any of these levels -- 100 shares needs the price below 15%-of-account ($1,500/$2,250/$3,000 -> price <= $15/$22.50/$30); essentially no watchlist single-name qualifies. Keep the whole-share (odd-lot) rule at all three.
- **CSPs do not work at $10K-$20K.** One ATM contract = 100x strike collateral, which is a huge fraction of a small account even for the cheapest names; you cannot run a diversified wheel. CSPs/wheel are a Roth-account (>=~$50K) strategy, not an active-small account one. The active account should stay **directional equity, whole-share, no options.**
- **Net:** the larger the active balance, the more mid-priced ($150-450) names regain usable granularity instead of needing an ETF proxy -- but the structural rules (no round lots, no options, 15% cap, no hedge) are identical at all three. The choice is purely *how many single names you can trade with clean sizing*, not *which rules apply*.

### B. Roth IRA $100K -- long-only + CSP/CC wheel (EUAD core)

Rules modeled: long-only (shorts removed), no margin, options Level 1/2 (cash-secured puts + covered calls only; no spreads, no naked). All gains/premium tax-free. One wheel lot = 100 shares / 1 contract = 100x price collateral. `WHEEL OK` = 1 contract <= 15% ($15K); concentrated = 15-30%; no-wheel = >30%.

**B1. IRA-incompatible current watchlist positions (FLAGGED):**
- **Short positions removed (long-only):** CCL, LUV, UAL. (These are the Hormuz short-basket legs.)
- **DAL:** currently a **long** (Berkshire thesis), NOT a short -- so it is IRA-compatible and stays. The task listed DAL among shorts to remove; flagging that DAL is long. If the intent is to drop the whole airline basket, that's a separate call.
- **USO:** commodity-pool ETF (issues a K-1 and can generate **UBTI**). UBTI > $1,000 in an IRA is taxable to the IRA via Form 990-T -- it can pierce the tax-free wrapper. Prefer expressing crude via equities (XOM/CVX) or a 1099 ETF; flag USO for the Roth.
- **No margin / no naked / no spreads:** the wheel (CSP then CC) is fully Level 1/2 compliant; no change needed beyond disabling spread/naked order paths for this profile.

**B2. Wheel-eligibility of watchlist + proxies at $100K:**

| SYM | Price | ATR% | ~IV | CSP collat | % of $100K | Est ATM 30D prem $/mo | Est yield/mo | Wheel verdict |
|-----|------:|-----:|----:|-----------:|-----------:|----------------------:|-------------:|:--------------|
| JPM | 306.38 | 2.0% | 19% | $30,638 | 31% | $684 | 2.2% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| AAPL | 308.82 | 1.9% | 19% | $30,882 | 31% | $676 | 2.2% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| HD | 313.07 | 2.7% | 27% | $31,307 | 31% | $953 | 3.0% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| GOOGL | 382.97 | 2.6% | 26% | $38,297 | 38% | $1,125 | 2.9% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| UNH | 388.47 | 2.4% | 24% | $38,847 | 39% | $1,051 | 2.7% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| AVGO | 414.14 | 3.5% | 35% | $41,414 | 41% | $1,672 | 4.0% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| MSFT | 418.57 | 2.6% | 26% | $41,857 | 42% | $1,251 | 3.0% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| TSLA | 426.01 | 3.9% | 38% | $42,601 | 43% | $1,869 | 4.4% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| AMD | 467.51 | 5.4% | 54% | $46,751 | 47% | $2,872 | 6.1% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| SMH | 598.93 | 3.1% | 31% | $59,893 | 60% | $2,129 | 3.5% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| META | 610.26 | 2.5% | 25% | $61,026 | 61% | $1,746 | 2.9% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| QQQ | 738.31 | 1.4% | 14% | $73,831 | 74% | $1,179 | 1.6% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| SPY | 745.64 | 1.0% | 10% | $74,564 | 75% | $867 | 1.2% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| MU | 751.00 | 6.3% | 63% | $75,100 | 75% | $5,394 | 7.2% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| GS | 996.73 | 2.5% | 25% | $99,673 | 100% | $2,894 | 2.9% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| GEV | 1038.74 | 4.3% | 42% | $103,874 | 104% | $5,056 | 4.9% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| LLY | 1065.00 | 2.8% | 28% | $106,500 | 106% | $3,434 | 3.2% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| EQIX | 1079.79 | 2.0% | 19% | $107,979 | 108% | $2,412 | 2.2% | NO WHEEL (1 contract > 30%) -> DCA shares or ETF |
| CCL | 25.98 | 4.8% | 47% | $2,598 | 3% | $141 | 5.4% | REMOVE (short -- IRA long-only) |
| LUV | 40.86 | 4.0% | 40% | $4,086 | 4% | $186 | 4.5% | REMOVE (short -- IRA long-only) |
| UAL | 99.96 | 4.4% | 43% | $9,996 | 10% | $496 | 5.0% | REMOVE (short -- IRA long-only) |
| XOM | 154.92 | 2.9% | 28% | $15,492 | 16% | $505 | 3.3% | WHEEL 1-lot (concentrated 15-30%) |
| CVX | 191.43 | 2.4% | 24% | $19,143 | 19% | $530 | 2.8% | WHEEL 1-lot (concentrated 15-30%) |
| NVDA | 215.33 | 3.5% | 35% | $21,533 | 22% | $863 | 4.0% | WHEEL 1-lot (concentrated 15-30%) |
| DDOG | 222.32 | 4.4% | 43% | $22,232 | 22% | $1,105 | 5.0% | WHEEL 1-lot (concentrated 15-30%) |
| ADSK | 240.99 | 3.6% | 35% | $24,099 | 24% | $981 | 4.1% | WHEEL 1-lot (concentrated 15-30%) |
| SNOW | 255.55 | 5.1% | 50% | $25,555 | 26% | $1,470 | 5.8% | WHEEL 1-lot (concentrated 15-30%) |
| AMZN | 266.32 | 2.5% | 25% | $26,632 | 27% | $758 | 2.9% | WHEEL 1-lot (concentrated 15-30%) |
| IWM | 290.43 | 1.6% | 16% | $29,043 | 29% | $545 | 1.9% | WHEEL 1-lot (concentrated 15-30%) |
| CEG | 294.07 | 4.4% | 44% | $29,407 | 29% | $1,480 | 5.0% | WHEEL 1-lot (concentrated 15-30%) |
| COTY | 2.13 | 6.1% | 61% | $213 | 0% | $15 | 6.9% | WHEEL OK |
| CSGP | 33.95 | 4.7% | 46% | $3,395 | 3% | $181 | 5.3% | WHEEL OK |
| SMCI | 35.58 | 6.1% | 61% | $3,558 | 4% | $249 | 7.0% | WHEEL OK |
| EUAD | 42.61 | 2.5% | 24% | $4,261 | 4% | $119 | 2.8% | WHEEL OK |
| NKE | 44.67 | 2.8% | 27% | $4,467 | 4% | $140 | 3.1% | WHEEL OK |
| XLF | 51.58 | 1.3% | 13% | $5,158 | 5% | $75 | 1.5% | WHEEL OK |
| BAC | 51.80 | 2.1% | 21% | $5,180 | 5% | $122 | 2.4% | WHEEL OK |
| XLE | 56.29 | 2.4% | 24% | $5,629 | 6% | $152 | 2.7% | WHEEL OK |
| DAL | 76.14 | 3.5% | 35% | $7,614 | 8% | $302 | 4.0% | WHEEL OK |
| IPAR | 94.37 | 3.3% | 33% | $9,437 | 9% | $353 | 3.7% | WHEEL OK |
| SBUX | 103.11 | 2.5% | 24% | $10,311 | 10% | $289 | 2.8% | WHEEL OK |
| USO | 129.09 | 5.2% | 52% | $12,909 | 13% | $763 | 5.9% | WHEEL OK |
| PLTR | 136.88 | 4.0% | 40% | $13,688 | 14% | $629 | 4.6% | WHEEL OK |
| XLV | 149.47 | 1.4% | 14% | $14,947 | 15% | $238 | 1.6% | WHEEL OK |

**Wheel-ready now (1 contract <= 15% of account): 15** -- XLV, PLTR, USO, SBUX, IPAR, DAL, SHLD, XLE, BAC, XLF, NKE, EUAD, SMCI, CSGP, COTY
**Concentrated 1-lot only (15-30%): 9** -- CEG, IWM, AMZN, SNOW, ADSK, DDOG, NVDA, CVX, XOM
**Not wheelable (>30%/contract) -> hold as DCA shares or ETF: 18** -- EQIX, LLY, GEV, GS, MU, SPY, QQQ, META, SMH, AMD, TSLA, MSFT, AVGO, UNH, GOOGL, HD, AAPL, JPM

**B3. EUAD DCA + wheel core:**
- EUAD ~$42.61, ATR% 2.5%, est IV ~24%. One CSP contract = $4,261 collateral (4% of $100K). A 15% sleeve = **3 contract(s)**.
- Est ATM 30D premium ~$119/contract/mo (2.8%); a ~30-delta OTM wheel put ~$48/mo. Tax-free in the Roth.
- DCA leg: accumulate EUAD shares on schedule; once at >=100-share blocks, overwrite with covered calls (Level 1). Sell CSPs with idle cash to acquire the next 100 block at a discount (premium-financed DCA). This is the canonical wheel and is fully IRA-legal.

**B4. Roth IRA recommended profile (PENDING_REVIEW):**
- **Universe:** long-only. Remove short legs (CCL, LUV, UAL); flag USO (UBTI).
- **Core:** EUAD DCA + wheel; extend the wheel to other sub-$150 names/ETFs listed 'WHEEL OK' above (SMH/XLF/XLE/IWM if priced, plus PLTR/SBUX/BAC/NKE/CSGP/SMCI tier).
- **High-priced names (LLY/EQIX/GS/GEV/MU/META/AVGO/AMD/MSFT/GOOGL/AAPL/TSLA/UNH/HD):** cannot be wheeled (1 contract > 15-30% of account). Hold as fractional/whole DCA shares or via QQQ/SMH/XLV/XLF -- and you CAN write covered calls on the ETF once you own 100 shares of it (e.g., 100 SMH/XLF).
- **No margin, no spreads, no naked.** Position cap per name ~10-15% even though wheel lots are chunky; cap concurrent wheels so total CSP collateral <= ~60-70% of the account (keep dry powder for assignment).
- **Two profiles, one bot:** Roth (long-only, wheel-on, margin-off, UBTI-screen) and Active (directional, options-off, whole-share) share the Schwab custodian but different account numbers -> separate config profiles (`config_roth.py` vs `config_active.py`).
