"""
_signal_research_backtest.py — standalone event-study harness for 4 candidate
swing-signal additions (research only; no orders, no config.py, no live wiring).

Screen methodology (first-pass alpha-existence test, per task spec):
  For each candidate signal, gather every (symbol, date) where the signal is
  ACTIVE and measure the 5-trading-day forward return (Close[t+H]/Close[t]-1).
  Compare the ACTIVE distribution against the NOT-ACTIVE baseline drawn from the
  same eligibility universe. A signal "adds alpha" when the ACTIVE mean forward
  return is positive AND exceeds the baseline mean with a defensible t-stat and
  sample size.

Data: data/*.csv (Stooq, split-adjusted). Columns: Date,Open,High,Low,Close,Volume.
No network. yfinance/Stooq fetch is down in this environment, so:
  - PEAD uses an EARNINGS-REACTION PROXY (a >5% single-session jump on >=2x volume
    is the daily-bar signature of a positive earnings surprise) rather than
    yfinance ticker.earnings_dates. Documented as a proxy.
  - Sector momentum builds SYNTHETIC equal-weight sector indices from local
    constituents via backtester.STOCK_SECTOR_MAP (no sector-ETF CSVs locally).
  - Analyst-cluster has no historical dataset and is not event-studyable here.

Run:  python _signal_research_backtest.py            # all signals, full + OOS
"""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"
FWD_H = 5                       # forward-return horizon (trading days)
OOS_SPLIT = pd.Timestamp("2014-01-01")
MIN_BARS = 260                  # need EMA200 warm-up + horizon headroom

# Reuse the production symbol->sector map so synthetic indices match live grouping.
try:
    from backtester import STOCK_SECTOR_MAP
except Exception:  # pragma: no cover - defensive
    STOCK_SECTOR_MAP = {}


# ── data loading ──────────────────────────────────────────────────────────────

def load_universe() -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for path in sorted(DATA_DIR.glob("*.csv")):
        sym = path.stem
        if sym.endswith("_dividends"):
            continue
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
        except Exception:
            continue
        if df is None or len(df) < MIN_BARS:
            continue
        if not {"Open", "High", "Low", "Close", "Volume"}.issubset(df.columns):
            continue
        df = df[~df.index.duplicated(keep="last")].sort_index()
        out[sym] = df
    return out


# ── indicator helpers (vectorized) ───────────────────────────────────────────

def ema(s: pd.Series, span: int) -> pd.Series:
    return s.ewm(span=span, adjust=False).mean()


def add_common(df: pd.DataFrame) -> pd.DataFrame:
    cl = df["Close"].astype(float)
    df = df.copy()
    df["ema20"] = ema(cl, 20)
    df["ema50"] = ema(cl, 50)
    df["ema200"] = ema(cl, 200)
    df["vol20"] = df["Volume"].astype(float).rolling(20).mean()
    df["typ"] = (df["High"] + df["Low"] + df["Close"]) / 3.0
    df["fwd"] = cl.shift(-FWD_H) / cl - 1.0     # H-day forward return
    return df


# ── signal detectors (return boolean Series aligned to df.index) ──────────────

def sig_pead(df: pd.DataFrame) -> pd.Series:
    """PEAD earnings-reaction proxy: within the last 10 trading days a >5% single
    session jump on >=2x average volume (positive-surprise signature) occurred AND
    the stock is still in an uptrend (EMA20 > EMA50)."""
    cl = df["Close"].astype(float)
    daily_ret = cl / cl.shift(1) - 1.0
    vol_spike = df["Volume"].astype(float) >= 2.0 * df["vol20"]
    beat_react = (daily_ret > 0.05) & vol_spike
    # "occurred in the last 10 trading days" => rolling-any over a 10-bar window,
    # shifted by 1 so the reaction day itself is in the lookback, not the eval day.
    recent_beat = beat_react.shift(1).fillna(False).rolling(10, min_periods=1).max().astype(bool)
    uptrend = df["ema20"] > df["ema50"]
    return (recent_beat & uptrend).fillna(False)


def sig_vpoc(df: pd.DataFrame, lookback: int = 20, bins: int = 20) -> pd.Series:
    """Volume-profile breakout: today's close crosses ABOVE the 20-day volume
    point-of-control (the typical-price bucket holding the most volume over the
    trailing window) with today's volume >= 2x the 20-day average.

    VPOC from daily bars is a proxy for intraday volume-at-price: each day's
    volume is attributed to that day's typical price (H+L+C)/3, bucketed into
    `bins` levels across the window's price range; the fullest bucket's center
    is the VPOC. Evaluation is restricted to volume-spike days (sparse) so the
    rolling-histogram cost stays low.
    """
    cl = df["Close"].astype(float).to_numpy()
    prev_cl = np.concatenate([[np.nan], cl[:-1]])
    typ = df["typ"].astype(float).to_numpy()
    vol = df["Volume"].astype(float).to_numpy()
    vol20 = df["vol20"].astype(float).to_numpy()
    n = len(cl)
    out = np.zeros(n, dtype=bool)
    spike = vol >= 2.0 * vol20
    for t in range(lookback, n):
        if not spike[t] or not np.isfinite(vol20[t]):
            continue
        w_typ = typ[t - lookback:t]      # window EXCLUDES today (no look-ahead)
        w_vol = vol[t - lookback:t]
        lo, hi = np.nanmin(w_typ), np.nanmax(w_typ)
        if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
            continue
        edges = np.linspace(lo, hi, bins + 1)
        idx = np.clip(np.digitize(w_typ, edges) - 1, 0, bins - 1)
        vol_by_bin = np.zeros(bins)
        for b, v in zip(idx, w_vol):
            vol_by_bin[b] += v
        vpoc = (edges[np.argmax(vol_by_bin)] + edges[np.argmax(vol_by_bin) + 1]) / 2.0
        if prev_cl[t] <= vpoc < cl[t]:   # crosses above the VPOC today
            out[t] = True
    return pd.Series(out, index=df.index)


# ── synthetic sector indices (offline replacement for sector ETFs) ───────────

def build_sector_indices(univ: Dict[str, pd.DataFrame]) -> Dict[str, pd.DataFrame]:
    """Equal-weight cumulative-return index per sector from local constituents.

    A sector's index level on day d is the mean across its constituents of each
    constituent's price normalized to its own first observation (so different
    price scales contribute equally). This closely tracks the real SPDR sector
    ETF's EMA-cross regime, which is all the sector-momentum gate needs.
    """
    by_sector: Dict[str, List[pd.Series]] = defaultdict(list)
    for sym, df in univ.items():
        etf = STOCK_SECTOR_MAP.get(sym)
        if not etf:
            continue
        cl = df["Close"].astype(float)
        norm = cl / cl.dropna().iloc[0] if len(cl.dropna()) else cl
        by_sector[etf].append(norm.rename(sym))

    indices: Dict[str, pd.DataFrame] = {}
    for etf, series_list in by_sector.items():
        if len(series_list) < 3:        # need a few names for a stable index
            continue
        mat = pd.concat(series_list, axis=1)
        idx_level = mat.mean(axis=1, skipna=True)
        sidf = pd.DataFrame({"level": idx_level})
        sidf["ema20"] = ema(sidf["level"], 20)
        indices[etf] = sidf
    return indices


# ── event study ───────────────────────────────────────────────────────────────

def _stats(active: np.ndarray, base: np.ndarray) -> dict:
    active = active[np.isfinite(active)]
    base = base[np.isfinite(base)]
    res = {
        "n_active": int(active.size),
        "n_base": int(base.size),
        "mean_active": float(np.mean(active)) if active.size else float("nan"),
        "mean_base": float(np.mean(base)) if base.size else float("nan"),
        "med_active": float(np.median(active)) if active.size else float("nan"),
        "hit_active": float(np.mean(active > 0)) if active.size else float("nan"),
        "hit_base": float(np.mean(base > 0)) if base.size else float("nan"),
    }
    # Welch's t for difference of means
    if active.size > 30 and base.size > 30:
        va, vb = np.var(active, ddof=1), np.var(base, ddof=1)
        se = math.sqrt(va / active.size + vb / base.size)
        res["edge"] = res["mean_active"] - res["mean_base"]
        res["t"] = res["edge"] / se if se > 0 else float("nan")
    else:
        res["edge"] = float("nan")
        res["t"] = float("nan")
    return res


def run_event_study(
    univ: Dict[str, pd.DataFrame],
    detector,
    eligibility=None,
    label: str = "",
    sector_indices: Optional[Dict[str, pd.DataFrame]] = None,
) -> dict:
    """Collect forward returns for ACTIVE vs NOT-ACTIVE days across the universe.

    `eligibility(df)` -> bool Series defines the comparison universe (default:
    rows with a finite forward return). Baseline = eligible & ~active.
    """
    rows_full = {"active": [], "base": []}
    rows_oos = {"active": [], "base": []}
    for sym, raw in univ.items():
        df = add_common(raw)
        if sector_indices is not None:
            active = detector(df, sym, sector_indices)
        else:
            active = detector(df)
        active = active.reindex(df.index).fillna(False).astype(bool)
        elig = eligibility(df) if eligibility else df["fwd"].notna()
        elig = elig.reindex(df.index).fillna(False).astype(bool) & df["fwd"].notna()
        fwd = df["fwd"]
        a_mask = elig & active
        b_mask = elig & ~active
        rows_full["active"].append(fwd[a_mask].to_numpy())
        rows_full["base"].append(fwd[b_mask].to_numpy())
        oos = df.index >= OOS_SPLIT
        rows_oos["active"].append(fwd[a_mask & oos].to_numpy())
        rows_oos["base"].append(fwd[b_mask & oos].to_numpy())

    def cat(d):
        return np.concatenate(d) if d else np.array([])

    return {
        "label": label,
        "full": _stats(cat(rows_full["active"]), cat(rows_full["base"])),
        "oos": _stats(cat(rows_oos["active"]), cat(rows_oos["base"])),
    }


def _fmt(res: dict) -> str:
    def line(tag, s):
        return (
            f"  {tag:5s} active n={s['n_active']:>7d} mean={s['mean_active']*100:+.3f}% "
            f"med={s['med_active']*100:+.3f}% hit={s['hit_active']*100:4.1f}%  |  "
            f"base mean={s['mean_base']*100:+.3f}% hit={s['hit_base']*100:4.1f}%  |  "
            f"edge={s['edge']*100:+.3f}%  t={s['t']:+.2f}"
        )
    return (
        f"\n=== {res['label']} (forward {FWD_H}d return) ===\n"
        + line("FULL", res["full"]) + "\n"
        + line("OOS", res["oos"])
    )


# ── sector-momentum detector closure (needs the sector indices) ──────────────

def make_sector_detector(conditioned_on_uptrend: bool):
    def detector(df: pd.DataFrame, sym: str, sector_indices: Dict[str, pd.DataFrame]) -> pd.Series:
        etf = STOCK_SECTOR_MAP.get(sym)
        if etf is None or etf not in sector_indices:
            return pd.Series(False, index=df.index)
        si = sector_indices[etf]
        sector_bull = (si["level"] > si["ema20"]).reindex(df.index).fillna(False)
        if conditioned_on_uptrend:
            stock_up = (df["ema20"] > df["ema50"]) & (df["ema50"] > df["ema200"])
            return (sector_bull & stock_up).fillna(False)
        return sector_bull.astype(bool)
    return detector


def main() -> None:
    print(f"Loading universe from {DATA_DIR} ...")
    univ = load_universe()
    print(f"Loaded {len(univ)} symbols with >= {MIN_BARS} bars.")

    out_lines: List[str] = []

    # 1) PEAD (earnings-reaction proxy)
    r = run_event_study(univ, sig_pead, label="PEAD (earnings-reaction proxy, >5% jump+2x vol within 10d & EMA20>50)")
    out_lines.append(_fmt(r))

    # 3) VPOC breakout
    r = run_event_study(univ, sig_vpoc, label="VPOC breakout (close crosses 20d volume-POC, vol>=2x avg)")
    out_lines.append(_fmt(r))

    # 4) Sector momentum — build synthetic sector indices, then two variants
    sector_indices = build_sector_indices(univ)
    print(f"Built {len(sector_indices)} synthetic sector indices: {sorted(sector_indices)}")

    # uptrend-only universe so the comparison mirrors live use (bonus applies to
    # swing-BUY candidates, which already require the EMA stack).
    def uptrend_elig(df):
        return (df["ema20"] > df["ema50"]) & (df["ema50"] > df["ema200"])

    r = run_event_study(
        univ, make_sector_detector(False), eligibility=uptrend_elig,
        label="Sector momentum (sector idx>EMA20 | among stock-uptrend days)",
        sector_indices=sector_indices,
    )
    out_lines.append(_fmt(r))

    report = "\n".join(out_lines)
    print(report)
    Path(__file__).resolve().parent.joinpath("_signal_research_results.txt").write_text(
        report + "\n", encoding="utf-8"
    )
    print("\nWrote _signal_research_results.txt")


if __name__ == "__main__":
    main()
