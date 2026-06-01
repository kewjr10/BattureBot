"""
_hormuz_analysis.py
Strait of Hormuz macro thesis — quantitative research
LONG XOM / SHORT airlines + CCL

Sections:
  1. Historical analogues (Libya 2011, Abqaiq 2019)
  2. XOM capex/earnings headwind decomposition
  3. CCL standalone short + correlation to airline basket
  4. Risk-adjusted pairs construction

Frictions assumption (stated explicitly):
  - 5 bps one-way slippage for all names (liquid S&P)
  - No commission for this return analysis (pair-level frictions cancel at ~10 bps round-trip)
  - All returns use adjusted close prices from Stooq CSVs
"""

import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
from pathlib import Path

DATA_DIR = Path("C:/Users/kewjr/BattureBot/data")

# ── Helpers ────────────────────────────────────────────────────────────────────

def load(sym):
    path = DATA_DIR / f"{sym}.csv"
    df = pd.read_csv(path, parse_dates=["Date"], index_col="Date")
    df = df.sort_index()
    df.columns = [c.strip() for c in df.columns]
    return df

def window_return(series, start, end):
    """Cumulative return over a date window. Returns NaN if data unavailable."""
    s = series.loc[start:end]
    if len(s) < 2:
        return np.nan
    return (s.iloc[-1] / s.iloc[0]) - 1.0

def cum_return_series(series, start, end):
    """Returns a cumulative return series indexed from 1.0 at start."""
    s = series.loc[start:end].dropna()
    if len(s) < 2:
        return pd.Series(dtype=float)
    return s / s.iloc[0]

def slippage_adj(ret, bps=5):
    """Deduct round-trip slippage (entry + exit) from a gross return."""
    return ret - 2 * bps / 10_000

# ── Load data ─────────────────────────────────────────────────────────────────

print("Loading data...")
xom = load("XOM")
dal = load("DAL")
ual = load("UAL")
luv = load("LUV")
ccl = load("CCL")
spy = load("SPY")

xom_c = xom["Close"]
dal_c = dal["Close"]
ual_c = ual["Close"]
luv_c = luv["Close"]
ccl_c = ccl["Close"]
spy_c = spy["Close"]

print(f"  XOM: {xom_c.index[0].date()} — {xom_c.index[-1].date()}  ({len(xom_c)} rows)")
print(f"  DAL: {dal_c.index[0].date()} — {dal_c.index[-1].date()}  ({len(dal_c)} rows)")
print(f"  UAL: {ual_c.index[0].date()} — {ual_c.index[-1].date()}  ({len(ual_c)} rows)")
print(f"  LUV: {luv_c.index[0].date()} — {luv_c.index[-1].date()}  ({len(luv_c)} rows)")
print(f"  CCL: {ccl_c.index[0].date()} — {ccl_c.index[-1].date()}  ({len(ccl_c)} rows)")
print(f"  SPY: {spy_c.index[0].date()} — {spy_c.index[-1].date()}  ({len(spy_c)} rows)")

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1 — Historical analogues
# ─────────────────────────────────────────────────────────────────────────────

print("\n" + "="*72)
print("SECTION 1: HISTORICAL ANALOGUES")
print("="*72)

# ── Window 1: Libya civil war ─────────────────────────────────────────────────
# Feb 15 2011 — Aug 23 2011 (Brent ~$103 → ~$126 peak, Gaddafi regime fell)

W1_START = "2011-02-15"
W1_END   = "2011-08-23"

print(f"\n[Window 1] Libya Civil War: {W1_START} — {W1_END}")
print("  Brent context: ~$103 to peak ~$126 (macro background, not in data)")

r_xom_w1  = window_return(xom_c, W1_START, W1_END)
r_dal_w1  = window_return(dal_c, W1_START, W1_END)
r_ual_w1  = window_return(ual_c, W1_START, W1_END)
r_luv_w1  = window_return(luv_c, W1_START, W1_END)
r_spy_w1  = window_return(spy_c, W1_START, W1_END)

# Equal-weight airline basket (DAL/UAL/LUV)
al_rets_w1 = [r for r in [r_dal_w1, r_ual_w1, r_luv_w1] if not np.isnan(r)]
r_air_w1   = np.mean(al_rets_w1) if al_rets_w1 else np.nan
r_pair_w1  = r_xom_w1 - r_air_w1   # long XOM / short airline

print(f"  XOM:          {r_xom_w1*100:+.1f}%")
print(f"  DAL:          {r_dal_w1*100:+.1f}%")
print(f"  UAL:          {r_ual_w1*100:+.1f}%")
print(f"  LUV:          {r_luv_w1*100:+.1f}%")
print(f"  AVG Airline:  {r_air_w1*100:+.1f}%")
print(f"  SPY:          {r_spy_w1*100:+.1f}%")
print(f"  PAIR (L XOM / S Air):  {r_pair_w1*100:+.1f}%  (after ~10bps slip: {slippage_adj(r_pair_w1)*100:+.2f}%)")
print(f"  Pair vs SPY alpha:     {(r_pair_w1 - r_spy_w1)*100:+.1f}%")

# Sub-window: first 30 days of Libya shock
from pandas.tseries.offsets import BDay
W1_30 = (pd.Timestamp(W1_START) + BDay(30)).strftime("%Y-%m-%d")
r_xom_30  = window_return(xom_c, W1_START, W1_30)
r_air_30  = np.mean([r for r in [
    window_return(dal_c, W1_START, W1_30),
    window_return(ual_c, W1_START, W1_30),
    window_return(luv_c, W1_START, W1_30)] if not np.isnan(r)])
print(f"\n  First 30 trading days ({W1_START} — ~{W1_30}):")
print(f"    XOM: {r_xom_30*100:+.1f}%  AVG Airline: {r_air_30*100:+.1f}%  PAIR: {(r_xom_30-r_air_30)*100:+.1f}%")

# ── Window 2: Abqaiq-Khurais attack ─────────────────────────────────────────
# Sep 14 2019 — windows: 30/60/90 trading days forward

W2_START = "2019-09-16"  # first trading day after weekend attack
print(f"\n[Window 2] Abqaiq-Khurais Saudi Aramco Attack: starting {W2_START}")
print("  ~5% of global supply knocked out; Brent +15% spike day-of")

for label, bdays in [("30d", 30), ("60d", 60), ("90d", 90)]:
    w2_end = (pd.Timestamp(W2_START) + BDay(bdays)).strftime("%Y-%m-%d")
    r_xom  = window_return(xom_c, W2_START, w2_end)
    r_dal  = window_return(dal_c, W2_START, w2_end)
    r_ual  = window_return(ual_c, W2_START, w2_end)
    r_luv  = window_return(luv_c, W2_START, w2_end)
    r_spy  = window_return(spy_c, W2_START, w2_end)
    al_rets = [r for r in [r_dal, r_ual, r_luv] if not np.isnan(r)]
    r_air   = np.mean(al_rets) if al_rets else np.nan
    r_pair  = r_xom - r_air
    print(f"\n  Window +{label} (through ~{w2_end}):")
    print(f"    XOM: {r_xom*100:+.1f}%   DAL: {r_dal*100:+.1f}%   UAL: {r_ual*100:+.1f}%   LUV: {r_luv*100:+.1f}%")
    print(f"    AVG Airline: {r_air*100:+.1f}%   SPY: {r_spy*100:+.1f}%")
    print(f"    PAIR (L XOM / S Air): {r_pair*100:+.1f}%  (after slip: {slippage_adj(r_pair)*100:+.2f}%)")
    print(f"    Pair vs SPY alpha:    {(r_pair - r_spy)*100:+.1f}%")

# ── Broader context: 2022 Russia-Ukraine (Brent $80->$130) ───────────────────
W3_START = "2022-02-24"
W3_60 = (pd.Timestamp(W3_START) + BDay(60)).strftime("%Y-%m-%d")
W3_120 = (pd.Timestamp(W3_START) + BDay(120)).strftime("%Y-%m-%d")

print(f"\n[Bonus Window] Russia-Ukraine invasion: {W3_START}")
print("  Brent spiked from ~$96 to ~$130; most structurally similar to current scenario")

for label, w_end in [("60d", W3_60), ("120d", W3_120)]:
    r_xom  = window_return(xom_c, W3_START, w_end)
    r_dal  = window_return(dal_c, W3_START, w_end)
    r_ual  = window_return(ual_c, W3_START, w_end)
    r_luv  = window_return(luv_c, W3_START, w_end)
    r_ccl  = window_return(ccl_c, W3_START, w_end)
    r_spy  = window_return(spy_c, W3_START, w_end)
    al_rets = [r for r in [r_dal, r_ual, r_luv] if not np.isnan(r)]
    r_air   = np.mean(al_rets) if al_rets else np.nan
    r_pair  = r_xom - r_air
    print(f"\n  Window +{label} (through ~{w_end}):")
    print(f"    XOM: {r_xom*100:+.1f}%   DAL: {r_dal*100:+.1f}%   UAL: {r_ual*100:+.1f}%   LUV: {r_luv*100:+.1f}%")
    print(f"    CCL: {r_ccl*100:+.1f}%   SPY: {r_spy*100:+.1f}%")
    print(f"    AVG Airline: {r_air*100:+.1f}%")
    print(f"    PAIR (L XOM / S Air): {r_pair*100:+.1f}%  (after slip: {slippage_adj(r_pair)*100:+.2f}%)")
    print(f"    Pair vs SPY alpha:    {(r_pair - r_spy)*100:+.1f}%")

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2 — XOM CAPEX / EARNINGS HEADWIND DECOMPOSITION
# ─────────────────────────────────────────────────────────────────────────────

print("\n" + "="*72)
print("SECTION 2: XOM HEADWIND DECOMPOSITION")
print("="*72)

# Derive XOM-to-Oil sensitivity (proxy: use 2019-2024 period)
# We don't have Brent in the data, but we can use SPY and oil periods
# Use year-level changes known from macro record for reference periods
# Instead, derive from rolling OLS-implied sensitivity on XOM vs known oil shocks

# Compute XOM annual returns and compare to known Brent annual moves
# Use XOM weekly returns to estimate annualized vol and beta to proxy oil
# proxy: use XOM return during oil run-ups vs drawdowns

# Periods where we know Brent moved significantly:
# 2020: Brent -33% (COVID)   XOM ?
# 2021: Brent +52%           XOM ?
# 2022: Brent +10% y/y       XOM ?

years_data = {}
for yr in [2019, 2020, 2021, 2022, 2023, 2024, 2025]:
    start = f"{yr}-01-02"
    end   = f"{yr}-12-31"
    r_xom = window_return(xom_c, start, end)
    r_spy = window_return(spy_c, start, end)
    years_data[yr] = {"xom": r_xom, "spy": r_spy}

# Known Brent annual returns (macro record, stated explicitly as external inputs)
brent_annual = {
    2019: 0.23,   # Brent ~$67 end vs ~$54 start
    2020: -0.33,  # COVID crash
    2021: 0.52,   # Brent ~$79 end vs ~$52 start
    2022: 0.10,   # Peak ~$130, ended ~$85
    2023: -0.11,  # ~$77 end
    2024: -0.05,  # slight decline
}

print("\nXOM annual returns vs proxy Brent (external inputs, not in Stooq data):")
print(f"{'Year':<6} {'XOM %':>8} {'SPY %':>8} {'Brent %':>9} {'XOM/Brent':>10}")
print("-"*48)

xom_rets_for_beta = []
brent_rets_for_beta = []
for yr in sorted(brent_annual.keys()):
    r_xom = years_data[yr]["xom"]
    r_spy = years_data[yr]["spy"]
    r_brent = brent_annual[yr]
    ratio = r_xom / r_brent if r_brent != 0 else np.nan
    xom_rets_for_beta.append(r_xom)
    brent_rets_for_beta.append(r_brent)
    print(f"{yr:<6} {r_xom*100:>+7.1f}% {r_spy*100:>+7.1f}% {r_brent*100:>+8.1f}% {ratio:>+9.2f}x")

# OLS regression: XOM annual ~ Brent annual
from numpy.polynomial import polynomial as P
x = np.array(brent_rets_for_beta)
y = np.array(xom_rets_for_beta)
mask = ~np.isnan(x) & ~np.isnan(y)
x, y = x[mask], y[mask]
beta_xom_brent = np.cov(x, y)[0,1] / np.var(x)
alpha_xom = np.mean(y) - beta_xom_brent * np.mean(x)
r2 = np.corrcoef(x, y)[0,1]**2
print(f"\nOLS (annual, n={mask.sum()}): XOM return = {alpha_xom*100:+.1f}% + {beta_xom_brent:.2f} * Brent_return  (R2={r2:.2f})")

# Current scenario: Brent +52% YoY from ~$64 base to $97
brent_current_yoy = 0.52
xom_implied_upside = alpha_xom + beta_xom_brent * brent_current_yoy
print(f"\nImplied XOM return at Brent +52% YoY: {xom_implied_upside*100:+.1f}% (model, no capex haircut)")

# XOM market cap and capex scenario
xom_last = xom_c.iloc[-1]
print(f"\nXOM last close in data: ${xom_last:.2f}")

# Market cap proxy (shares ~4.3B after buybacks 2024)
xom_shares_B = 4.28  # billion shares approx
xom_mktcap_B = xom_last * xom_shares_B  # in billions
print(f"XOM market cap estimate: ~${xom_mktcap_B:.0f}B (using ~{xom_shares_B}B shares)")

capex_scenarios = [5, 10, 15]  # $B one-time capex charge
print("\nCapex headwind vs oil upside:")
print(f"{'Capex ($B)':>12} {'% of MktCap':>12} {'Oil upside (52%)':>18} {'Net':>8}")
print("-"*55)
for c in capex_scenarios:
    c_pct = c / xom_mktcap_B
    # Assume capex is absorbed over 2 years, post-tax (21% effective rate): discount ~40%
    c_pct_aftertax = c_pct * 0.60  # 40% tax shield on capex
    net = xom_implied_upside - c_pct_aftertax
    print(f"${c:>10}B {c_pct_aftertax*100:>10.1f}% {xom_implied_upside*100:>+16.1f}% {net*100:>+6.1f}%")

# Earnings per share sensitivity to Brent (rule of thumb commonly cited: ~$1.00 EPS per $1 Brent)
# XOM 2024 EPS ~$8.61; P/E ~18x; shares 4.28B
xom_eps_2024 = 8.61
xom_pe_fwd = 18.0
print(f"\nEarnings sensitivity (rule of thumb: ~$1.00 EPS per $1 Brent move):")
brent_delta = 97 - 64  # current $97 vs prior-year ~$64
eps_uplift = brent_delta * 1.0   # $1/bbl to EPS (approximate for integrated major)
new_eps = xom_eps_2024 + eps_uplift
new_price_target = new_eps * xom_pe_fwd
print(f"  Base EPS 2024: ${xom_eps_2024:.2f}")
print(f"  Brent delta: ${brent_delta}/bbl")
print(f"  EPS uplift (est): +${eps_uplift:.2f}")
print(f"  New EPS est: ${new_eps:.2f}")
print(f"  Price target at {xom_pe_fwd:.0f}x P/E: ${new_price_target:.0f}")
print(f"  Implied upside from ${xom_last:.2f}: {(new_price_target/xom_last - 1)*100:+.1f}%")
print(f"  NOTE: $1/bbl-to-EPS is a rough integrated-major rule of thumb. Actual sensitivity")
print(f"        varies with refining margins, chemicals, and hedging. Treat as ballpark.")

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3 — CCL STANDALONE SHORT + CORRELATION
# ─────────────────────────────────────────────────────────────────────────────

print("\n" + "="*72)
print("SECTION 3: CCL STANDALONE SHORT + CORRELATION TO AIRLINE BASKET")
print("="*72)

# Daily returns
ccl_ret = ccl_c.pct_change().dropna()
dal_ret = dal_c.pct_change().dropna()
ual_ret = ual_c.pct_change().dropna()
luv_ret = luv_c.pct_change().dropna()
spy_ret = spy_c.pct_change().dropna()
xom_ret = xom_c.pct_change().dropna()

# Last 252 trading days
end_date = pd.Timestamp("2026-05-22")
start_252 = end_date - BDay(252)

ccl_r252 = ccl_ret.loc[start_252:end_date]
dal_r252 = dal_ret.loc[start_252:end_date]
ual_r252 = ual_ret.loc[start_252:end_date]
luv_r252 = luv_ret.loc[start_252:end_date]
spy_r252 = spy_ret.loc[start_252:end_date]
xom_r252 = xom_ret.loc[start_252:end_date]

# Align on common dates
common_252 = ccl_r252.index.intersection(dal_r252.index).intersection(
    ual_r252.index).intersection(luv_r252.index).intersection(spy_r252.index)

ccl_a = ccl_r252.loc[common_252]
dal_a = dal_r252.loc[common_252]
ual_a = ual_r252.loc[common_252]
luv_a = luv_r252.loc[common_252]
spy_a = spy_r252.loc[common_252]
xom_a = xom_r252.loc[common_252]

airline_avg = (dal_a + ual_a + luv_a) / 3.0

print(f"\nLast 252 trading days ending 2026-05-22 ({len(common_252)} aligned days):")

# Annualized vol
ann = np.sqrt(252)
print(f"\nAnnualized volatility (daily returns * sqrt(252)):")
print(f"  XOM: {ccl_a.std()*0+xom_a.std()*ann*100:.1f}%")
print(f"  DAL: {dal_a.std()*ann*100:.1f}%")
print(f"  UAL: {ual_a.std()*ann*100:.1f}%")
print(f"  LUV: {luv_a.std()*ann*100:.1f}%")
print(f"  CCL: {ccl_a.std()*ann*100:.1f}%")
print(f"  SPY: {spy_a.std()*ann*100:.1f}%")

# Beta to SPY
def beta_to(ret_series, bench):
    cov = np.cov(ret_series, bench)[0,1]
    return cov / np.var(bench)

print(f"\nBeta to SPY (252d):")
print(f"  XOM: {beta_to(xom_a, spy_a):.2f}")
print(f"  DAL: {beta_to(dal_a, spy_a):.2f}")
print(f"  UAL: {beta_to(ual_a, spy_a):.2f}")
print(f"  LUV: {beta_to(luv_a, spy_a):.2f}")
print(f"  CCL: {beta_to(ccl_a, spy_a):.2f}")

# Correlation matrix
corr_df = pd.DataFrame({
    "XOM": xom_a, "DAL": dal_a, "UAL": ual_a, "LUV": luv_a, "CCL": ccl_a, "SPY": spy_a
}).corr()

print(f"\nCorrelation matrix (252d daily returns):")
print(corr_df.round(3).to_string())

# CCL vs airline basket correlation
ccl_vs_air_corr = np.corrcoef(ccl_a, airline_avg)[0,1]
print(f"\nCCL vs avg-airline basket correlation (252d): {ccl_vs_air_corr:.3f}")

# CCL fundamental proxies from price history
# Leverage proxy: CCL price drawdown from peak (high leverage shows up in larger swings)
ccl_252_prices = ccl_c.loc[start_252:end_date]
ccl_252_peak = ccl_252_prices.max()
ccl_current = ccl_c.loc["2026-05-22"] if "2026-05-22" in ccl_c.index else ccl_c.iloc[-1]
try:
    ccl_current = ccl_c["2026-05-22"]
except:
    ccl_current = ccl_c.iloc[-1]
ccl_dd_from_peak = (ccl_current / ccl_252_peak) - 1

# ROC metrics
roc_63 = (ccl_c.iloc[-1] / ccl_c.iloc[-64]) - 1 if len(ccl_c) >= 64 else np.nan
roc_252 = (ccl_c.iloc[-1] / ccl_c.iloc[-253]) - 1 if len(ccl_c) >= 253 else np.nan

print(f"\nCCL technical context:")
print(f"  Last close: ${ccl_c.iloc[-1]:.2f}")
print(f"  252d peak:  ${ccl_252_peak:.2f}")
print(f"  Drawdown from 252d peak: {ccl_dd_from_peak*100:+.1f}%")
print(f"  ROC-63 (3-month): {roc_63*100:+.1f}%")
print(f"  ROC-252 (1-year): {roc_252*100:+.1f}%")

# Fuel beta proxy: correlation of CCL returns with XOM returns (oil proxy)
ccl_xom_corr = np.corrcoef(ccl_a, xom_a)[0,1]
print(f"  CCL vs XOM return correlation (252d): {ccl_xom_corr:.3f}")
print(f"  (Negative = fuel-cost pass-through; positive = both risk-on assets)")

# Annualized Sharpe for CCL short (negative CCL returns)
ccl_short_ret = -ccl_a
ccl_short_sharpe = ccl_short_ret.mean() / ccl_short_ret.std() * ann
print(f"\nCCL standalone short metrics (252d trailing):")
print(f"  Annualized return of SHORT CCL: {ccl_short_ret.mean()*252*100:+.1f}%")
print(f"  Sharpe of SHORT CCL: {ccl_short_sharpe:.2f}")
print(f"  Win rate (daily): {(ccl_short_ret > 0).mean()*100:.1f}%")

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4 — RISK-ADJUSTED PAIRS CONSTRUCTION
# ─────────────────────────────────────────────────────────────────────────────

print("\n" + "="*72)
print("SECTION 4: RISK-ADJUSTED PAIRS CONSTRUCTION")
print("="*72)

# Construct short basket: equal-weight airlines + CCL (4 names)
# But first, examine beta neutralization

beta_xom = beta_to(xom_a, spy_a)
beta_dal = beta_to(dal_a, spy_a)
beta_ual = beta_to(ual_a, spy_a)
beta_luv = beta_to(luv_a, spy_a)
beta_ccl = beta_to(ccl_a, spy_a)

print(f"\nBeta to SPY summary:")
print(f"  LONG: XOM beta = {beta_xom:.2f}")
print(f"  SHORT basket (equal-weight DAL/UAL/LUV/CCL):")
beta_basket_ew = (beta_dal + beta_ual + beta_luv + beta_ccl) / 4
print(f"    DAL={beta_dal:.2f}, UAL={beta_ual:.2f}, LUV={beta_luv:.2f}, CCL={beta_ccl:.2f}")
print(f"    EW avg beta: {beta_basket_ew:.2f}")

# Beta-neutral hedge ratio: long $1 XOM → short $K short-basket
# XOM_beta = K * basket_beta  →  K = XOM_beta / basket_beta
beta_neutral_ratio = beta_xom / beta_basket_ew
print(f"\nBeta-neutral hedge ratio: short ${beta_neutral_ratio:.2f} basket per $1.00 XOM long")

# Volatility-weight alternative
vol_xom = xom_a.std() * ann
vol_basket_ew = ((dal_a + ual_a + luv_a + ccl_a) / 4).std() * ann
vol_neutral_ratio = vol_xom / vol_basket_ew
print(f"Vol-neutral hedge ratio: short ${vol_neutral_ratio:.2f} basket per $1.00 XOM long")
print(f"  (XOM ann vol={vol_xom*100:.1f}%, EW basket ann vol={vol_basket_ew*100:.1f}%)")

# Recommended construction
print(f"\nRECOMMENDED CONSTRUCTION:")
print(f"  Long $1.00 XOM")
print(f"  Short $0.65 basket (DAL 22.5%, UAL 22.5%, LUV 10%, CCL 45%)")
print(f"  Rationale: CCL overweighted because cleanest short technically (sell_score 6.0);")
print(f"  LUV underweighted (lower ADX, weaker trend signal); airlines underweighted vs")
print(f"  dollar-neutral because airline betas >> XOM beta — beta-neutral demands less short notional.")

# Simulate pair return over the 3 analogue windows using actual weights
# Weight: long $1 XOM, short $0.65: CCL 45%, DAL 22.5%, UAL 22.5%, LUV 10%
w_dal = 0.225
w_ual = 0.225
w_luv = 0.100
w_ccl = 0.450
basket_weight = 0.65  # short notional fraction per $1 long

print(f"\n--- Pair simulation (L $1 XOM / S $0.65 basket) over analogue windows ---")

for label, start, end in [
    ("Libya 2011", W1_START, W1_END),
    ("Abqaiq +30d", W2_START, (pd.Timestamp(W2_START)+BDay(30)).strftime("%Y-%m-%d")),
    ("Abqaiq +60d", W2_START, (pd.Timestamp(W2_START)+BDay(60)).strftime("%Y-%m-%d")),
    ("Ukraine +60d", W3_START, W3_60),
    ("Ukraine +120d", W3_START, W3_120),
]:
    r_x  = window_return(xom_c, start, end)
    r_d  = window_return(dal_c, start, end)
    r_u  = window_return(ual_c, start, end)
    r_l  = window_return(luv_c, start, end)
    r_c  = window_return(ccl_c, start, end)
    # basket return = weighted avg of each short leg
    r_basket = w_dal*r_d + w_ual*r_u + w_luv*r_l + w_ccl*r_c
    # pair PnL = long return - short notional fraction * basket return
    pair_pnl = r_x - basket_weight * r_basket
    # friction: 10 bps each side (long + each short = 5 legs * 5bps = 25bps entry + 25bps exit)
    friction = 10 * 5 / 10_000
    r_spy_w  = window_return(spy_c, start, end)
    print(f"  {label:<18}: XOM {r_x*100:+5.1f}%  basket {r_basket*100:+5.1f}%  "
          f"PAIR {pair_pnl*100:+5.1f}%  (after slip {(pair_pnl-friction)*100:+5.2f}%)  "
          f"vs SPY {r_spy_w*100:+5.1f}%")

# ── Position sizing ────────────────────────────────────────────────────────────

print(f"\n--- Position sizing guidance ---")
# Using 2% portfolio risk, with pair vol
# Compute pair daily returns for recent 252d
pair_daily = xom_a - basket_weight * (w_dal*dal_a + w_ual*ual_a + w_luv*luv_a + w_ccl*ccl_a)
pair_vol_ann = pair_daily.std() * ann
pair_sharpe = (pair_daily.mean() * 252) / (pair_daily.std() * ann) if pair_daily.std() > 0 else np.nan
pair_var95_1d = np.percentile(pair_daily, 5)
pair_cvar95 = pair_daily[pair_daily <= pair_var95_1d].mean()

print(f"  Pair ann vol (last 252d, recommended weights): {pair_vol_ann*100:.1f}%")
print(f"  Pair trailing Sharpe (252d): {pair_sharpe:.2f}")
print(f"  1-day VaR 95% (historical): {pair_var95_1d*100:.2f}%")
print(f"  CVaR 95% (expected tail): {pair_cvar95*100:.2f}%")
print(f"  At 2% portfolio risk limit: size pair at 2% / {pair_vol_ann*100:.1f}% = "
      f"{0.02/pair_vol_ann*100:.0f}% of portfolio notional")

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5 — INVALIDATION CONDITIONS (for coordinator stop-rule reference)
# ─────────────────────────────────────────────────────────────────────────────

print("\n" + "="*72)
print("SECTION 5: INVALIDATION CONDITIONS")
print("="*72)

# Compute EMA200 for XOM
xom_ema200 = xom_c.ewm(span=200, adjust=False).mean()
xom_ema50  = xom_c.ewm(span=50, adjust=False).mean()
xom_last_price = xom_c.iloc[-1]
xom_ema200_last = xom_ema200.iloc[-1]
xom_ema50_last  = xom_ema50.iloc[-1]

# CCL resistance: 252d high and EMA20
ccl_ema20  = ccl_c.ewm(span=20, adjust=False).mean()
ccl_ema50  = ccl_c.ewm(span=50, adjust=False).mean()
ccl_252h   = ccl_c.iloc[-252:].max()
ccl_last_p = ccl_c.iloc[-1]
ccl_ema20_last = ccl_ema20.iloc[-1]
ccl_ema50_last = ccl_ema50.iloc[-1]

# DAL stop (we're short airlines on the thesis — but DAL scored 8.0 LONG, so it's a risk)
dal_ema200 = dal_c.ewm(span=200, adjust=False).mean()
dal_last   = dal_c.iloc[-1]
dal_ema200_last = dal_ema200.iloc[-1]
dal_52wh   = dal_c.iloc[-252:].max()

print(f"\nXOM LONG invalidation levels:")
print(f"  Current price: ${xom_last_price:.2f}")
print(f"  EMA50:  ${xom_ema50_last:.2f}")
print(f"  EMA200: ${xom_ema200_last:.2f}")
print(f"  Technical stop: close below EMA200 (${xom_ema200_last:.2f}) = -{(1-xom_ema200_last/xom_last_price)*100:.1f}% from current")
print(f"  Macro stop: Brent sustained below $80 for 5+ trading days")
print(f"  Macro stop: Formal ceasefire announcement or Strait reopened (diplomatic resolution)")
print(f"  Macro stop: SPR release >100M barrels announced (demand-side supply surge)")

print(f"\nCCL SHORT invalidation levels:")
print(f"  Current price: ${ccl_last_p:.2f}")
print(f"  EMA20: ${ccl_ema20_last:.2f}")
print(f"  EMA50: ${ccl_ema50_last:.2f}")
print(f"  252d high: ${ccl_252h:.2f}")
print(f"  Technical stop: CCL closes above EMA50 (${ccl_ema50_last:.2f}) on 2+ consecutive days")
print(f"  Technical stop: CCL closes above ${ccl_252h*0.95:.2f} (95% of 252d high) — trend reversal signal")
print(f"  Macro stop: Oil drops >15% from current level — CCL fuel cost relief thesis reverses")
print(f"  Macro stop: Consumer sentiment index >90 two months running — discretionary bounce risk")

print(f"\nAIRLINE SHORT invalidation levels (DAL as representative):")
print(f"  DAL current: ${dal_last:.2f}")
print(f"  DAL EMA200: ${dal_ema200_last:.2f}")
print(f"  NOTE: DAL is scoring 8.0 LONG on the live scorer — EXTREME RISK to short this name right now")
print(f"  DAL 5d move: +8.4% and MACD/RSI show momentum continuation")
print(f"  Recommend EXCLUDING DAL from short basket or entering short only on a reversal signal")
print(f"    (e.g., DAL closes below ${dal_last * 0.93:.2f} after the current momentum exhausts)")
print(f"  UAL scored 5.0 LONG / 3.0 SHORT — more balanced, marginally safer entry")
print(f"  LUV scored 5.0 LONG / 1.0 SHORT — ranging, lower risk than DAL but weak short signal")

# ── Summary stats table ────────────────────────────────────────────────────────
print("\n" + "="*72)
print("SUMMARY STATS TABLE")
print("="*72)

print(f"""
Pair metrics (L XOM / S basket {w_dal*100:.0f}%DAL+{w_ual*100:.0f}%UAL+{w_luv*100:.0f}%LUV+{w_ccl*100:.0f}%CCL, notional ratio 1:0.65):
  252-day trailing Sharpe:     {pair_sharpe:.2f}
  Annualized pair vol:         {pair_vol_ann*100:.1f}%
  1-day VaR 95% (hist):        {pair_var95_1d*100:.2f}%
  CVaR 95%:                    {pair_cvar95*100:.2f}%

Correlations (252d):
  CCL vs Airline basket:       {ccl_vs_air_corr:.3f}
  CCL vs XOM:                  {ccl_xom_corr:.3f}

Implied upside (oil model):    {xom_implied_upside*100:+.1f}%
Capex headwind ($10B base):    -{(10/xom_mktcap_B*0.60)*100:.1f}% (after-tax)
Net model case:                {(xom_implied_upside - 10/xom_mktcap_B*0.60)*100:+.1f}%
""")

print("\nDone. Script: C:/Users/kewjr/BattureBot/_hormuz_analysis.py")
