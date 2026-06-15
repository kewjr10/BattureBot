"""P4 — MOONSHOT pairs: cointegration + z-score mean reversion (2026-06-15).

No statsmodels available → manual Engle-Granger:
  1. OLS hedge ratio beta: log(Pa) = alpha + beta*log(Pb) + spread   (fit IN-SAMPLE)
  2. Dickey-Fuller t-stat on the spread (constant, no trend) to rank stationarity.
Then backtest the top-K pairs OUT-OF-SAMPLE with a rolling z-score:
  enter when |z| > 2.0, exit when |z| < 0.5; mean-reversion direction.
Pairs selected on IS only (no OOS lookahead); beta fixed from IS; z uses a rolling
window on OOS. Reports the equal-weight pairs-portfolio Sharpe (new metric) and its
correlation to SPY (diversification proxy vs the SPY-beta SWING sleeve).

Usage: python _p4_pairs.py
"""
import json, itertools, time
from datetime import date
import numpy as np
import pandas as pd
import backtester as bt

t0 = time.time()
def log(m): print(f"[{time.time()-t0:6.1f}s] {m}", flush=True)

SPLIT = pd.Timestamp(bt.WF_SPLIT_DATE)
DATA = bt.DATA_DIR
ZWIN = 60        # rolling z-score window (trading days)
Z_IN, Z_OUT = 2.0, 0.5
TOPK = 5


def load_close(sym):
    p = DATA / f"{sym}.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p, parse_dates=["Date"]).set_index("Date").sort_index()
    return df["Close"].astype(float)


def df_tstat(y):
    """Dickey-Fuller t-stat (constant, no trend) on series y. << -2.86 => stationary."""
    y = np.asarray(y, float)
    dy = y[1:] - y[:-1]
    ylag = y[:-1]
    X = np.column_stack([np.ones_like(ylag), ylag])
    beta, *_ = np.linalg.lstsq(X, dy, rcond=None)
    resid = dy - X @ beta
    dof = len(dy) - 2
    if dof <= 0:
        return 0.0
    s2 = (resid @ resid) / dof
    cov = s2 * np.linalg.inv(X.T @ X)
    se = np.sqrt(cov[1, 1])
    return float(beta[1] / se) if se > 0 else 0.0


def eg_fit(la, lb):
    """OLS la = a + b*lb + spread. Returns (alpha, beta, spread series)."""
    X = np.column_stack([np.ones(len(lb)), lb.values])
    coef, *_ = np.linalg.lstsq(X, la.values, rcond=None)
    a, b = coef
    spread = la - (a + b * lb)
    return a, b, spread


def backtest_pair(a, b, ca, cb, beta):
    """OOS z-score mean-reversion daily returns for one pair (beta fixed from IS)."""
    px = pd.DataFrame({a: ca, b: cb}).dropna()
    lpx = np.log(px)
    spread = lpx[a] - beta * lpx[b]
    z = (spread - spread.rolling(ZWIN).mean()) / spread.rolling(ZWIN).std()
    spread_ret = (px[a].pct_change() - beta * px[b].pct_change()) / (1.0 + abs(beta))
    pos = pd.Series(0.0, index=px.index)
    state = 0
    zv = z.values
    for i in range(1, len(zv)):
        if state == 0:
            if zv[i] > Z_IN:    state = -1   # spread rich -> short spread
            elif zv[i] < -Z_IN: state = 1    # spread cheap -> long spread
        elif abs(zv[i]) < Z_OUT:
            state = 0
        pos.iloc[i] = state
    r = (pos.shift(1) * spread_ret).fillna(0.0)
    oos = px.index >= SPLIT
    flips = int((pos.diff().abs() > 0)[oos].sum())
    return r[oos], flips


def main():
    wl = json.load(open("watchlist.json"))
    syms = [s for s in wl["symbols"] if (DATA / f"{s}.csv").exists()]
    closes = {s: load_close(s) for s in syms}
    closes = {s: c for s, c in closes.items() if c is not None and len(c) > 500}
    log(f"{len(closes)} symbols with data")

    # Rank pairs by IS Dickey-Fuller t on the EG spread — aligned PAIRWISE so a
    # recent IPO never collapses everyone else's history.
    cands = []
    for a, b in itertools.combinations(list(closes), 2):
        df = pd.DataFrame({a: closes[a], b: closes[b]}).dropna()
        df = df[df.index >= pd.Timestamp("2005-01-01")]
        isd = df[df.index < SPLIT]
        if len(isd) < 250:
            continue
        la, lb = np.log(isd[a]), np.log(isd[b])
        _, beta, spread = eg_fit(la, lb)
        if beta <= 0:
            continue
        t = df_tstat(spread.values)
        cands.append((t, a, b, beta))
    cands.sort(key=lambda x: x[0])      # most negative = most stationary
    log(f"ranked {len(cands)} candidate pairs")
    print("\nTop cointegrated pairs (IS Dickey-Fuller t, <-3.43 ~ 1pct):")
    for t, a, b, beta in cands[:12]:
        print(f"  {a:>5}/{b:<5}  DF_t={t:>7.2f}  beta={beta:>6.3f}")

    top = cands[:TOPK]
    pair_rets = {}
    for t, a, b, beta in top:
        r, flips = backtest_pair(a, b, closes[a], closes[b], beta)
        pair_rets[f"{a}/{b}"] = r
        m = bt.portfolio_curve_metrics((1 + r).cumprod())
        log(f"  OOS {a}/{b}: Sharpe={m['sharpe']:.2f} MDD={m['max_drawdown_pct']:.1f}% flips~{flips}")

    # Equal-weight pairs portfolio (outer-join on OOS dates)
    port = pd.DataFrame(pair_rets).fillna(0.0).mean(axis=1)
    mp = bt.portfolio_curve_metrics((1 + port).cumprod())
    spy = load_close("SPY").pct_change().reindex(port.index).fillna(0.0)
    corr = float(np.corrcoef(port.values, spy.values)[0, 1]) if len(port) > 2 else float("nan")

    print("\n" + "=" * 70)
    print("P4 PAIRS PORTFOLIO - OOS 2014-2026 (equal-weight top-5)")
    print("=" * 70)
    print(f"  Sharpe (portfolio metric) : {mp['sharpe']:.2f}")
    print(f"  Max drawdown              : {mp['max_drawdown_pct']:.1f}%")
    print(f"  Ann return / vol          : {mp['ann_return_pct']:.1f}% / {mp['ann_vol_pct']:.1f}%")
    print(f"  Correlation to SPY        : {corr:+.2f}   (low => diversifies SWING)")
    print("=" * 70)


if __name__ == "__main__":
    main()
