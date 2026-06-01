"""
CONSTRAINT MODEL v2  (research only -- no orders)
Adds two things on top of agents/scratch/sizing_10k_model.py:

  A) ACTIVE TRADING ACCOUNT at THREE levels: $10K / $15K / $20K (Schwab, taxable,
     directional equity).  Shows per-name what changes as the balance grows:
     whole-share granularity, round-lot feasibility, and CSP feasibility.

  B) ROTH IRA $100K (Schwab, separate account #, long-only, no margin, options
     Level 1/2 = cash-secured puts + covered calls only).  Models the EUAD
     DCA + wheel as the core and which watchlist names support a CSP/CC wheel.

Sizing mirrors config.py: stop=2.0xATR, ATR(14). Active per-position cap = 15%
(from the v1 $10K recommendation). Premium estimates are a realized-vol proxy --
confirm against a live chain (options_broker.py / _euad_put_chain.py).

Outputs:
  agents/scratch/multi_account.json
  agents/scratch/multi_account_section.md
  appends/replaces "## CONSTRAINT MODEL v2" in agents/agent_quant_log.md
"""
import json, os, math
import pandas as pd
import numpy as np
import datetime as _dt

DATA = "data"
STOP_MULT = 2.0
ATR_N = 14
ACTIVE_LEVELS = [10_000.0, 15_000.0, 20_000.0]
ACTIVE_CAP_PCT = 0.15            # v1 active recommendation
ROTH = 100_000.0
WHEEL_CAP_PCT = 0.15             # max single wheel lot as % of Roth = $15,000
GRAN_OK = 5                      # >=5 whole shares at cap = good granularity
GRAN_MARGINAL = 3               # 3-4 = marginal; <=2 = coarse

# wheel mechanics
CONTRACT = 100                   # shares per option contract
CSP_MAX_PCT_ACTIVE = 0.25        # a CSP that ties up >25% of a small acct is impractical
OTM_PREMIUM_FACTOR = 0.40        # ~30-delta OTM put earns ~0.4x the ATM premium

ETF_PROXY = {
    "NVDA": "SMH", "AMD": "SMH", "AVGO": "SMH", "MU": "SMH", "SMCI": "SMH",
    "AAPL": "QQQ", "MSFT": "QQQ", "GOOGL": "QQQ", "AMZN": "QQQ", "META": "QQQ",
    "ADSK": "QQQ", "SNOW": "QQQ", "DDOG": "QQQ", "PLTR": "QQQ", "TSLA": "QQQ",
    "LLY": "XLV", "UNH": "XLV", "JPM": "XLF", "GS": "XLF", "BAC": "XLF",
    "XOM": "XLE", "CVX": "XLE", "CEG": "XLE", "GEV": "XLE",
    "HD": "SPY", "NKE": "SPY", "SBUX": "SPY", "EQIX": "SPY", "CSGP": "SPY",
    "UAL": "IWM", "LUV": "IWM", "DAL": "IWM", "CCL": "IWM",
}


def load_csv(sym):
    p = os.path.join(DATA, f"{sym}.csv")
    if not os.path.exists(p):
        return None
    df = pd.read_csv(p)
    df = pd.DataFrame({"h": df["High"], "l": df["Low"], "c": df["Close"]}).dropna()
    return df if len(df) else None


def wilder_atr(df, n=ATR_N):
    h, l, c = df["h"].values, df["l"].values, df["c"].values
    prev = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    tr[0] = h[0] - l[0]
    a = tr[:n].mean()
    for i in range(n, len(tr)):
        a = (a * (n - 1) + tr[i]) / n
    return float(a)


def atm_put_yield_monthly(atr_pct):
    """Est. ATM ~30D put premium as % of collateral, from realized vol.
       sigma_ann = (ATR%/1.6)*sqrt(252); ATM put ~ 0.4*S*sigma_ann*sqrt(30/365)."""
    sigma_ann = (atr_pct / 100.0 / 1.6) * math.sqrt(252)
    prem_frac = 0.40 * sigma_ann * math.sqrt(30 / 365.0)
    return prem_frac * 100.0, sigma_ann * 100.0   # (% monthly, implied-ish vol %)


# ---- load watchlist + short/long directions ----
wl = json.load(open("watchlist.json"))
symbols = wl["symbols"]
shorts = set()
longs_explicit = set()
for k, v in wl.items():
    if k.startswith("_additions") and isinstance(v, list):
        for e in v:
            if isinstance(e, dict) and e.get("symbol"):
                if e.get("direction") == "short":
                    shorts.add(e["symbol"])
                elif e.get("direction") == "long":
                    longs_explicit.add(e["symbol"])

# ---- supplement quotes for no-CSV symbols ----
supp = {}
sp = "agents/scratch/quotes_supplement.json"
if os.path.exists(sp):
    supp = json.load(open(sp))

# ETFs / wheel-core we want priced even if not in symbols[]
EXTRA = ["EUAD", "SHLD", "SMH", "QQQ", "XLF", "XLE", "XLV", "IWM", "USO", "SPY"]
universe = list(dict.fromkeys(symbols + EXTRA))

rows, nodata = [], []
for sym in universe:
    price = atr = None
    df = load_csv(sym)
    if df is not None and len(df) >= ATR_N + 2:
        price, atr = float(df["c"].iloc[-1]), wilder_atr(df)
    elif sym in supp:
        price, atr = supp[sym]["price"], supp[sym]["atr"]
    if price is None or atr is None:
        nodata.append(sym); continue
    atr_pct = atr / price * 100
    rps = STOP_MULT * atr
    prem_pct, ivish = atm_put_yield_monthly(atr_pct)

    rec = dict(sym=sym, price=round(price, 2), atr=round(atr, 2),
               atr_pct=round(atr_pct, 2), rps=round(rps, 2),
               in_watchlist=sym in symbols,
               is_short=sym in shorts,
               proxy=ETF_PROXY.get(sym, ""),
               csp_collateral=round(CONTRACT * price, 0),         # ~ATM
               est_csp_atm_yield_pct=round(prem_pct, 2),
               est_csp_atm_prem_usd=round(CONTRACT * price * prem_pct / 100, 0),
               ivish=round(ivish, 0))

    # active account, per level
    for lvl in ACTIVE_LEVELS:
        cap = ACTIVE_CAP_PCT * lvl
        mw = int(math.floor(cap / price))
        rec[f"mw_{int(lvl/1000)}k"] = mw
        rec[f"gran_{int(lvl/1000)}k"] = ("good" if mw >= GRAN_OK else
                                         "marg" if mw >= GRAN_MARGINAL else "coarse")
        rec[f"lot100_{int(lvl/1000)}k_ok"] = (CONTRACT * price) <= cap
        rec[f"csp_{int(lvl/1000)}k_pct"] = round(CONTRACT * price / lvl * 100, 0)
    # min active level for good granularity
    best = None
    for lvl in ACTIVE_LEVELS:
        if math.floor(ACTIVE_CAP_PCT * lvl / price) >= GRAN_OK:
            best = int(lvl / 1000); break
    rec["good_at_kusd"] = best  # None => still coarse at $20K
    rows.append(rec)

priced = {r["sym"]: r for r in rows}

# ---------- ROTH IRA $100K long-only wheel classification ----------
roth_cap = WHEEL_CAP_PCT * ROTH        # $15,000 per wheel lot
wheel_rows = []
for r in rows:
    if not r["in_watchlist"] and r["sym"] not in EXTRA:
        continue
    coll = r["csp_collateral"]
    pct = coll / ROTH * 100
    if r["is_short"]:
        verdict = "REMOVE (short -- IRA long-only)"
    elif coll <= roth_cap:
        verdict = "WHEEL OK"          # 1 contract <= 15%
    elif coll <= 0.30 * ROTH:
        verdict = "WHEEL 1-lot (concentrated 15-30%)"
    else:
        verdict = "NO WHEEL (1 contract > 30%) -> DCA shares or ETF"
    wheel_rows.append({**r, "csp_pct_roth": round(pct, 1), "wheel_verdict": verdict})

wheel_ok = [w for w in wheel_rows if w["wheel_verdict"] == "WHEEL OK"]
wheel_conc = [w for w in wheel_rows if w["wheel_verdict"].startswith("WHEEL 1-lot")]
wheel_no = [w for w in wheel_rows if w["wheel_verdict"].startswith("NO WHEEL")]
removed = [w for w in wheel_rows if w["wheel_verdict"].startswith("REMOVE")]

# ---------- markdown ----------
ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
L = []; ap = L.append
ap("## CONSTRAINT MODEL v2 -- Roth IRA $100K + 3-level active account")
ap("")
ap(f"_Generated {ts} by `agents/scratch/sizing_multi_account.py` (research only -- no orders)._  ")
ap("_Builds on the v1 `## $10K LIVE ACCOUNT CONSTRAINT MODEL` section. Prices: local "
   "`data/*.csv` where present, else `quotes_supplement.json` (live fetch). Premium = "
   "realized-vol estimate (sigma from ATR%); **confirm against a live chain** "
   "(`options_broker.py` / `_euad_put_chain.py`) before trading._")
ap("")
ap("**STATUS: PENDING_REVIEW** -- watchlist/sizing/account-profile changes require sign-off.")
ap("")

# ---- Part A: active 3 levels ----
ap("### A. Active trading account -- $10K vs $15K vs $20K (taxable, directional equity)")
ap("")
ap(f"Per-position cap = 15% of equity (v1 recommendation) = $1,500 / $2,250 / $3,000. "
   f"`good`=cap buys >= {GRAN_OK} whole shares (usable granularity); `marg`=3-4; "
   f"`coarse`<=2 (ETF-substitute). `CSP%`=one ATM put's collateral as % of account.")
ap("")
ap("| SYM | Price | ATR% | mw@10k | mw@15k | mw@20k | Granularity 10/15/20 | 100-lot ok? (any) | Good-granularity at | CSP collat % 10/15/20 |")
ap("|-----|------:|-----:|-------:|-------:|-------:|:--------------------:|:-----------------:|:-------------------:|:---------------------:|")
act = [r for r in rows if r["in_watchlist"]]
for r in sorted(act, key=lambda x: -x["price"]):
    lot_any = any(r[f"lot100_{k}k_ok"] for k in (10, 15, 20))
    good = f"${r['good_at_kusd']}K" if r["good_at_kusd"] else ">$20K (ETF)"
    ap(f"| {r['sym']} | {r['price']:.2f} | {r['atr_pct']:.1f}% | {r['mw_10k']} | {r['mw_15k']} | "
       f"{r['mw_20k']} | {r['gran_10k']}/{r['gran_15k']}/{r['gran_20k']} | "
       f"{'yes' if lot_any else 'no'} | {good} | "
       f"{r['csp_10k_pct']:.0f}%/{r['csp_15k_pct']:.0f}%/{r['csp_20k_pct']:.0f}% |")
ap("")
# level summaries
for lvl in ACTIVE_LEVELS:
    k = int(lvl / 1000)
    good = [r["sym"] for r in act if r[f"gran_{k}k"] == "good"]
    marg = [r["sym"] for r in act if r[f"gran_{k}k"] == "marg"]
    coarse = [r["sym"] for r in act if r[f"gran_{k}k"] == "coarse"]
    lot = [r["sym"] for r in act if r[f"lot100_{k}k_ok"]]
    csp_ok = [r["sym"] for r in act if r[f"csp_{k}k_pct"] <= CSP_MAX_PCT_ACTIVE * 100]
    ap(f"**${k}K:** good-granularity {len(good)} ({', '.join(good) or 'none'}); "
       f"marginal {len(marg)}; coarse/ETF-only {len(coarse)}. "
       f"100-share lots affordable: {', '.join(lot) or 'NONE'}. "
       f"CSP collateral <= {int(CSP_MAX_PCT_ACTIVE*100)}% of acct: {', '.join(csp_ok) or 'NONE'}.")
ap("")
ap("**What changes as the active account grows (the decision the user is making):**")
flips_15 = [r["sym"] for r in act if r["gran_10k"] != "good" and r["gran_15k"] == "good"]
flips_20 = [r["sym"] for r in act if r["gran_15k"] != "good" and r["gran_20k"] == "good"]
ap(f"- **$10K -> $15K** moves into good granularity: {', '.join(flips_15) or 'none'}.")
ap(f"- **$15K -> $20K** moves into good granularity: {', '.join(flips_20) or 'none'}.")
ap("- **Round-lot rule never resolves** at any of these levels -- 100 shares needs the price "
   "below 15%-of-account ($1,500/$2,250/$3,000 -> price <= $15/$22.50/$30); essentially no "
   "watchlist single-name qualifies. Keep the whole-share (odd-lot) rule at all three.")
ap("- **CSPs do not work at $10K-$20K.** One ATM contract = 100x strike collateral, which is "
   "a huge fraction of a small account even for the cheapest names; you cannot run a "
   "diversified wheel. CSPs/wheel are a Roth-account (>=~$50K) strategy, not an active-small "
   "account one. The active account should stay **directional equity, whole-share, no options.**")
ap("- **Net:** the larger the active balance, the more mid-priced ($150-450) names regain "
   "usable granularity instead of needing an ETF proxy -- but the structural rules "
   "(no round lots, no options, 15% cap, no hedge) are identical at all three. The choice is "
   "purely *how many single names you can trade with clean sizing*, not *which rules apply*.")
ap("")

# ---- Part B: Roth IRA wheel ----
ap("### B. Roth IRA $100K -- long-only + CSP/CC wheel (EUAD core)")
ap("")
ap("Rules modeled: long-only (shorts removed), no margin, options Level 1/2 "
   "(cash-secured puts + covered calls only; no spreads, no naked). All gains/premium "
   "tax-free. One wheel lot = 100 shares / 1 contract = 100x price collateral. "
   f"`WHEEL OK` = 1 contract <= 15% ($15K); concentrated = 15-30%; no-wheel = >30%.")
ap("")
ap("**B1. IRA-incompatible current watchlist positions (FLAGGED):**")
ap(f"- **Short positions removed (long-only):** "
   + (", ".join(sorted(w["sym"] for w in removed)) or "none")
   + ". (These are the Hormuz short-basket legs.)")
ap("- **DAL:** currently a **long** (Berkshire thesis), NOT a short -- so it is IRA-compatible "
   "and stays. The task listed DAL among shorts to remove; flagging that DAL is long. If the "
   "intent is to drop the whole airline basket, that's a separate call.")
ap("- **USO:** commodity-pool ETF (issues a K-1 and can generate **UBTI**). UBTI > $1,000 in "
   "an IRA is taxable to the IRA via Form 990-T -- it can pierce the tax-free wrapper. Prefer "
   "expressing crude via equities (XOM/CVX) or a 1099 ETF; flag USO for the Roth.")
ap("- **No margin / no naked / no spreads:** the wheel (CSP then CC) is fully Level 1/2 "
   "compliant; no change needed beyond disabling spread/naked order paths for this profile.")
ap("")
ap("**B2. Wheel-eligibility of watchlist + proxies at $100K:**")
ap("")
ap("| SYM | Price | ATR% | ~IV | CSP collat | % of $100K | Est ATM 30D prem $/mo | Est yield/mo | Wheel verdict |")
ap("|-----|------:|-----:|----:|-----------:|-----------:|----------------------:|-------------:|:--------------|")
shown = [w for w in wheel_rows if (w["in_watchlist"] or w["sym"] in ("EUAD", "SMH", "XLF", "XLE", "XLV", "IWM", "USO"))]
for w in sorted(shown, key=lambda x: (x["wheel_verdict"], x["price"])):
    ap(f"| {w['sym']} | {w['price']:.2f} | {w['atr_pct']:.1f}% | {w['ivish']:.0f}% | "
       f"${w['csp_collateral']:,.0f} | {w['csp_pct_roth']:.0f}% | "
       f"${w['est_csp_atm_prem_usd']:,.0f} | {w['est_csp_atm_yield_pct']:.1f}% | {w['wheel_verdict']} |")
ap("")
ap(f"**Wheel-ready now (1 contract <= 15% of account): {len(wheel_ok)}** -- "
   + ", ".join(w["sym"] for w in sorted(wheel_ok, key=lambda x: -x["price"])))
ap(f"**Concentrated 1-lot only (15-30%): {len(wheel_conc)}** -- "
   + ", ".join(w["sym"] for w in sorted(wheel_conc, key=lambda x: -x["price"])))
ap(f"**Not wheelable (>30%/contract) -> hold as DCA shares or ETF: {len(wheel_no)}** -- "
   + ", ".join(w["sym"] for w in sorted(wheel_no, key=lambda x: -x["price"])))
ap("")
ap("**B3. EUAD DCA + wheel core:**")
euad = priced.get("EUAD")
if euad:
    n_lots = int(ROTH * WHEEL_CAP_PCT / (CONTRACT * euad["price"]))
    coll1 = CONTRACT * euad["price"]
    prem1 = euad["est_csp_atm_prem_usd"]
    ap(f"- EUAD ~${euad['price']:.2f}, ATR% {euad['atr_pct']:.1f}%, est IV ~{euad['ivish']:.0f}%. "
       f"One CSP contract = ${coll1:,.0f} collateral ({coll1/ROTH*100:.0f}% of $100K). "
       f"A 15% sleeve = **{n_lots} contract(s)**.")
    ap(f"- Est ATM 30D premium ~${prem1:,.0f}/contract/mo ({euad['est_csp_atm_yield_pct']:.1f}%); "
       f"a ~30-delta OTM wheel put ~${prem1*OTM_PREMIUM_FACTOR:,.0f}/mo. Tax-free in the Roth.")
    ap("- DCA leg: accumulate EUAD shares on schedule; once at >=100-share blocks, overwrite "
       "with covered calls (Level 1). Sell CSPs with idle cash to acquire the next 100 block "
       "at a discount (premium-financed DCA). This is the canonical wheel and is fully IRA-legal.")
else:
    ap("- **EUAD price unavailable** (no local CSV and live fetch did not return it). Run "
       "`python agents/scratch/fetch_missing_quotes.py` with network access, then re-run this "
       "model. EUAD structurally fits the wheel as long as 100 shares stays a modest % of "
       "$100K (true for any sub-~$150 ETF).")
ap("")
ap("**B4. Roth IRA recommended profile (PENDING_REVIEW):**")
ap("- **Universe:** long-only. Remove short legs ("
   + (", ".join(sorted(w["sym"] for w in removed)) or "none") + "); flag USO (UBTI).")
ap("- **Core:** EUAD DCA + wheel; extend the wheel to other sub-$150 names/ETFs listed "
   "'WHEEL OK' above (SMH/XLF/XLE/IWM if priced, plus PLTR/SBUX/BAC/NKE/CSGP/SMCI tier).")
ap("- **High-priced names (LLY/EQIX/GS/GEV/MU/META/AVGO/AMD/MSFT/GOOGL/AAPL/TSLA/UNH/HD):** "
   "cannot be wheeled (1 contract > 15-30% of account). Hold as fractional/whole DCA shares "
   "or via QQQ/SMH/XLV/XLF -- and you CAN write covered calls on the ETF once you own 100 "
   "shares of it (e.g., 100 SMH/XLF).")
ap("- **No margin, no spreads, no naked.** Position cap per name ~10-15% even though wheel lots "
   "are chunky; cap concurrent wheels so total CSP collateral <= ~60-70% of the account "
   "(keep dry powder for assignment).")
ap("- **Two profiles, one bot:** Roth (long-only, wheel-on, margin-off, UBTI-screen) and "
   "Active (directional, options-off, whole-share) share the Schwab custodian but different "
   "account numbers -> separate config profiles (`config_roth.py` vs `config_active.py`).")
ap("")

section = "\n".join(L)
os.makedirs("agents/scratch", exist_ok=True)
open("agents/scratch/multi_account_section.md", "w", encoding="utf-8").write(section)
json.dump({"rows": rows, "wheel": wheel_rows, "nodata": nodata,
           "summary": {"wheel_ok": [w["sym"] for w in wheel_ok],
                       "wheel_conc": [w["sym"] for w in wheel_conc],
                       "wheel_no": [w["sym"] for w in wheel_no],
                       "removed_shorts": sorted(w["sym"] for w in removed)}},
          open("agents/scratch/multi_account.json", "w", encoding="utf-8"), indent=2)

# idempotent append into the log
LOG = "agents/agent_quant_log.md"
HEADER = "## CONSTRAINT MODEL v2 -- Roth IRA $100K + 3-level active account"
existing = open(LOG, encoding="utf-8").read() if os.path.exists(LOG) else ""
if HEADER in existing:
    pre = existing.split(HEADER)[0].rstrip()
    after = existing.split(HEADER, 1)[1]
    nxt = after.find("\n## ")
    tail = after[nxt:] if nxt != -1 else ""
    new_log = pre + "\n\n" + section + "\n" + tail
else:
    new_log = existing.rstrip() + "\n\n---\n\n" + section + "\n"
open(LOG, "w", encoding="utf-8").write(new_log)

print(f"OK priced={len(rows)} nodata={nodata}")
print(f"wheel_ok={[w['sym'] for w in wheel_ok]}")
print(f"wheel_conc={[w['sym'] for w in wheel_conc]}")
print(f"wheel_no={len(wheel_no)} removed_shorts={sorted(w['sym'] for w in removed)}")
print("[written] multi_account_section.md, multi_account.json; [updated] agent_quant_log.md")
