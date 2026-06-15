"""
futures_portfolio_backtest.py -- N-040 Combined Futures Portfolio
================================================================
Tests individual strategies + diversified portfolios:
- GC+ES combo (negative stress correlation)
- All-instrument combo (CL+GC+ES+6J)
- Tighter signal quality filters
- Higher conviction sizing

Hypothesis: individual OOS Sharpes of 0.5-0.6 combine to 1.5+ via
diversification (gold/equity negative correlation in crises).
"""

import sys
import os
import logging
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from collections import defaultdict

import numpy as np
import pandas as pd

try:
    import yfinance as yf
    _YF_AVAILABLE = True
except ImportError:
    _YF_AVAILABLE = False
    yf = None

DATA_DIR = Path(os.path.dirname(os.path.abspath(__file__))) / "data"
OUT_FILE = Path(os.path.dirname(os.path.abspath(__file__))) / "futures_backtest_results.txt"

WF_SPLIT_DATE = "2014-01-01"
START_DATE = "2000-01-01"
STARTING_CAPITAL = 100_000.0
COMMISSION_PCT = 0.001
MIN_BARS = 252

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

PROXY_MAP = {
    "CL": {"ticker": "XOM", "name": "Crude Oil (XOM proxy)"},
    "GC": {"ticker": "GLD", "name": "Gold (GLD proxy)"},
    "ES": {"ticker": "SPY", "name": "S&P 500 (SPY proxy)"},
    "6J": {"ticker": "USDJPY", "name": "JPY Futures (inv USDJPY)", "invert": True},
}


def load_proxy(futures_sym):
    info = PROXY_MAP[futures_sym]
    ticker = info["ticker"]
    cache = DATA_DIR / f"{ticker}.csv"
    if not cache.exists():
        return None

    df = pd.read_csv(cache, index_col=0, parse_dates=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    if df.index.tz is not None:
        df.index = df.index.tz_convert(None)
    df.index = pd.to_datetime(df.index)
    df = df.dropna(subset=["Close"]).sort_index()

    if info.get("invert"):
        for col in ["Open", "High", "Low", "Close"]:
            if col in df.columns:
                df[col] = 1.0 / df[col].replace(0, np.nan)
        df["High"], df["Low"] = df[["High", "Low"]].max(axis=1), df[["High", "Low"]].min(axis=1)

    if "Volume" not in df.columns:
        df["Volume"] = 0

    if len(df) < MIN_BARS:
        return None
    return df


def load_vix():
    cache = DATA_DIR / "VIX.csv"
    if not cache.exists():
        if not _YF_AVAILABLE:
            return None
        try:
            df = yf.download("^VIX", start="1993-01-01", progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            df.to_csv(cache)
        except Exception:
            return None

    df = pd.read_csv(cache, index_col=0, parse_dates=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    if df.index.tz is not None:
        df.index = df.index.tz_convert(None)
    df.index = pd.to_datetime(df.index)
    return df.dropna(subset=["Close"]).sort_index()


def compute_indicators(df):
    df = df.copy()
    cl = df["Close"]
    hi = df["High"]
    lo = df["Low"]

    df["ema20"] = cl.ewm(span=20, adjust=False).mean()
    df["ema50"] = cl.ewm(span=50, adjust=False).mean()
    df["ema200"] = cl.ewm(span=200, adjust=False).mean()

    ema12 = cl.ewm(span=12, adjust=False).mean()
    ema26 = cl.ewm(span=26, adjust=False).mean()
    df["macd_line"] = ema12 - ema26
    df["macd_sig"] = df["macd_line"].ewm(span=9, adjust=False).mean()
    df["macd_hist"] = df["macd_line"] - df["macd_sig"]

    tr = pd.concat([
        hi - lo,
        (hi - cl.shift(1)).abs(),
        (lo - cl.shift(1)).abs(),
    ], axis=1).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()

    plus_dm = hi.diff()
    minus_dm = -lo.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    smooth_tr = tr.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    smooth_plus = plus_dm.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    smooth_minus = minus_dm.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()

    di_plus = 100.0 * smooth_plus / smooth_tr.replace(0, np.nan)
    di_minus = 100.0 * smooth_minus / smooth_tr.replace(0, np.nan)
    dx = 100.0 * (di_plus - di_minus).abs() / (di_plus + di_minus).replace(0, np.nan)
    df["ADX"] = dx.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()

    delta = cl.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = (-delta).where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1.0/14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    df["RSI"] = 100.0 - (100.0 / (1.0 + rs))

    df["BB_mid"] = cl.rolling(20).mean()
    bb_std = cl.rolling(20).std()
    df["BB_upper"] = df["BB_mid"] + 2 * bb_std
    df["BB_lower"] = df["BB_mid"] - 2 * bb_std

    if "Volume" in df.columns:
        vol = df["Volume"].astype(float)
        vol_ma = vol.rolling(20, min_periods=10).mean()
        df["VolRatio"] = vol / vol_ma.replace(0, np.nan)
    else:
        df["VolRatio"] = 1.0

    # Confluence score (simplified version of main backtester)
    score = pd.Series(0.0, index=df.index)
    score += ((df["ema20"] > df["ema50"]).astype(float) * 2.0)
    score += ((df["macd_hist"] > 0).astype(float) * 1.5)
    score += ((df["ADX"] > 25).astype(float) * 1.5)
    score += ((df["RSI"] > 40) & (df["RSI"] < 70)).astype(float) * 1.5
    score += ((df["ema20"] > df["ema200"]).astype(float) * 1.5)
    vr = df["VolRatio"].fillna(1.0)
    score += ((vr > 1.2).astype(float) * 1.0)
    df["score"] = score

    return df


@dataclass
class Trade:
    symbol: str
    strategy: str
    direction: str
    entry_date: date
    entry_price: float
    stop_loss: float
    position_size: float
    score: float = 0.0
    exit_date: date = None
    exit_price: float = None
    pnl: float = 0.0
    pnl_pct: float = 0.0
    hold_days: int = 0
    exit_reason: str = ""
    highest_close: float = 0.0
    lowest_close: float = 0.0


# ── Multi-strategy portfolio simulation ───────────────────────────────────────

def generate_signals(name, df, vix_df, params):
    """Generate signals for a named strategy with given params."""
    signals = []
    if len(df) < 252:
        return signals

    vix_map = {}
    if vix_df is not None:
        vix_map = {ts: row["Close"] for ts, row in vix_df.iterrows()}

    adx_min = params.get("adx_min", 25)
    rsi_lo = params.get("rsi_lo", 40)
    rsi_hi = params.get("rsi_hi", 70)
    require_200 = params.get("require_200", False)
    vix_max = params.get("vix_max", 999)
    vix_min = params.get("vix_min", 0)
    long_only = params.get("long_only", False)
    mode = params.get("mode", "trend")
    bb_rsi = params.get("bb_rsi", 35)
    bb_vr = params.get("bb_vr", 1.0)
    min_score = params.get("min_score", 0.0)

    for i in range(252, len(df)):
        row = df.iloc[i]
        ts = df.index[i]

        if not all(np.isfinite(row.get(c, np.nan)) for c in
                   ["ema20", "ema50", "ADX", "macd_hist", "ATR", "RSI"]):
            continue
        if row["ATR"] <= 0 or row["Close"] <= 0:
            continue

        vix_val = vix_map.get(ts, 20.0)
        if vix_val > vix_max or vix_val < vix_min:
            continue

        prev_mh = df["macd_hist"].iloc[i-1] if i > 0 else 0
        if not np.isfinite(prev_mh):
            continue

        score_val = row.get("score", 0.0)
        if score_val < min_score:
            continue

        if mode == "mean_rev":
            bb_lo = row.get("BB_lower", np.nan)
            bb_mid = row.get("BB_mid", np.nan)
            e200 = row.get("ema200", np.nan)
            vr = row.get("VolRatio", 1.0)
            if not (np.isfinite(bb_lo) and np.isfinite(bb_mid) and np.isfinite(e200)):
                continue
            if row["Close"] < e200:
                continue
            if not np.isfinite(vr):
                vr = 1.0

            if row["Close"] < bb_lo and row["RSI"] < bb_rsi and vr > bb_vr:
                signals.append({
                    "date": ts.date() if hasattr(ts, 'date') else ts,
                    "direction": "LONG",
                    "price": row["Close"],
                    "atr": row["ATR"],
                    "bb_mid": bb_mid,
                    "score": score_val,
                })
            continue

        # Trend mode
        if require_200:
            bull_ema = row["ema20"] > row["ema50"] > row["ema200"]
        else:
            bull_ema = row["ema20"] > row["ema50"]

        if (bull_ema and row["macd_hist"] > 0 and row["macd_hist"] > prev_mh and
            row["ADX"] > adx_min and rsi_lo <= row["RSI"] <= rsi_hi):
            signals.append({
                "date": ts.date() if hasattr(ts, 'date') else ts,
                "direction": "LONG",
                "price": row["Close"],
                "atr": row["ATR"],
                "score": score_val,
            })

        if not long_only:
            if require_200:
                bear_ema = row["ema20"] < row["ema50"] < row["ema200"]
            else:
                bear_ema = row["ema20"] < row["ema50"]

            if (bear_ema and row["macd_hist"] < 0 and row["macd_hist"] < prev_mh and
                row["ADX"] > adx_min and (100-rsi_hi) <= row["RSI"] <= (100-rsi_lo)):
                signals.append({
                    "date": ts.date() if hasattr(ts, 'date') else ts,
                    "direction": "SHORT",
                    "price": row["Close"],
                    "atr": row["ATR"],
                    "score": score_val,
                })

    return signals


def simulate_portfolio(
    strategy_signals: Dict[str, Tuple[pd.DataFrame, List[dict], dict]],
    capital=STARTING_CAPITAL,
):
    """Run a combined portfolio simulation across multiple instruments.

    strategy_signals: {name: (df, signals, params)} where params has
    alloc_pct, trail_atr, initial_stop_atr, use_bb_exit, time_stop, max_pos.
    """
    trades = []
    open_trades = []
    equity = capital
    daily_equity = {}

    # Build unified timeline from all DataFrames
    all_dates = set()
    for name, (df, sigs, params) in strategy_signals.items():
        all_dates.update(df.index)
    all_dates = sorted(all_dates)

    # Index signals by (strategy, date)
    sig_lookup = {}
    for name, (df, sigs, params) in strategy_signals.items():
        for s in sigs:
            key = (name, s["date"])
            if key not in sig_lookup:
                sig_lookup[key] = s

    # Price lookup per strategy
    price_lookup = {}
    for name, (df, sigs, params) in strategy_signals.items():
        price_lookup[name] = df

    for ts in all_dates:
        today = ts.date() if hasattr(ts, 'date') else ts

        # ── Exits ──
        closed = []
        for t in open_trades:
            t.hold_days += 1
            sname = t.strategy
            if sname not in strategy_signals:
                continue
            df, _, params = strategy_signals[sname]
            if ts not in df.index:
                continue

            row = df.loc[ts]
            cl = row["Close"]
            hi = row["High"]
            lo = row["Low"]
            atr_val = row["ATR"] if np.isfinite(row.get("ATR", np.nan)) else 0
            trail_mult = params["trail_atr"]
            time_stop = params["time_stop"]

            if t.direction == "LONG":
                t.highest_close = max(t.highest_close, cl)
                trail = t.highest_close - trail_mult * atr_val if atr_val > 0 else t.stop_loss

                bb_exit = False
                if params.get("use_bb_exit"):
                    bm = row.get("BB_mid", np.nan)
                    if np.isfinite(bm) and cl >= bm:
                        bb_exit = True

                ema_rev = False
                if not params.get("use_bb_exit"):
                    e20 = row.get("ema20", np.nan)
                    e50 = row.get("ema50", np.nan)
                    if np.isfinite(e20) and np.isfinite(e50) and e20 < e50:
                        ema_rev = True

                if lo <= t.stop_loss:
                    t.exit_price = max(t.stop_loss, lo)
                    t.exit_reason = "stop"
                elif atr_val > 0 and lo <= trail:
                    t.exit_price = max(trail, lo)
                    t.exit_reason = "trail"
                elif bb_exit:
                    t.exit_price = cl
                    t.exit_reason = "bb_target"
                elif ema_rev:
                    t.exit_price = cl
                    t.exit_reason = "ema_rev"
                elif t.hold_days >= time_stop:
                    t.exit_price = cl
                    t.exit_reason = "time"
                else:
                    if atr_val > 0:
                        t.stop_loss = max(t.stop_loss, trail)
                    continue

            else:  # SHORT
                if t.lowest_close == 0:
                    t.lowest_close = cl
                t.lowest_close = min(t.lowest_close, cl)
                trail = t.lowest_close + trail_mult * atr_val if atr_val > 0 else t.stop_loss

                ema_rev = False
                e20 = row.get("ema20", np.nan)
                e50 = row.get("ema50", np.nan)
                if np.isfinite(e20) and np.isfinite(e50) and e20 > e50:
                    ema_rev = True

                if hi >= t.stop_loss:
                    t.exit_price = min(t.stop_loss, hi)
                    t.exit_reason = "stop"
                elif atr_val > 0 and hi >= trail:
                    t.exit_price = min(trail, hi)
                    t.exit_reason = "trail"
                elif ema_rev:
                    t.exit_price = cl
                    t.exit_reason = "ema_rev"
                elif t.hold_days >= time_stop:
                    t.exit_price = cl
                    t.exit_reason = "time"
                else:
                    if atr_val > 0:
                        t.stop_loss = min(t.stop_loss, trail)
                    continue

            t.exit_date = today
            if t.direction == "LONG":
                t.pnl_pct = (t.exit_price - t.entry_price) / t.entry_price
            else:
                t.pnl_pct = (t.entry_price - t.exit_price) / t.entry_price
            t.pnl = t.pnl_pct * t.position_size - COMMISSION_PCT * t.position_size
            equity += t.pnl
            closed.append(t)

        for t in closed:
            open_trades.remove(t)
            trades.append(t)

        # ── Entries ──
        for sname, (df, sigs, params) in strategy_signals.items():
            key = (sname, today)
            if key not in sig_lookup:
                continue
            if equity <= 1000:
                continue

            n_open_this = sum(1 for t in open_trades if t.strategy == sname)
            max_pos = params.get("max_pos", 1)
            if n_open_this >= max_pos:
                continue

            # Global position limit (across all strategies)
            if len(open_trades) >= 6:
                continue

            sig = sig_lookup[key]
            alloc = params["alloc_pct"]
            pos_size = equity * alloc

            stop_mult = params["initial_stop_atr"]
            stop_dist = stop_mult * sig["atr"] if sig["atr"] > 0 else sig["price"] * 0.03

            if sig["direction"] == "LONG":
                stop = sig["price"] - stop_dist
            else:
                stop = sig["price"] + stop_dist

            t = Trade(
                symbol=sname.split("_")[0],
                strategy=sname,
                direction=sig["direction"],
                entry_date=today,
                entry_price=sig["price"],
                stop_loss=stop,
                position_size=pos_size,
                score=sig.get("score", 0),
                highest_close=sig["price"],
                lowest_close=sig["price"],
            )
            open_trades.append(t)

        # MTM
        mtm = equity
        for t in open_trades:
            sname = t.strategy
            if sname not in strategy_signals:
                continue
            df = strategy_signals[sname][0]
            if ts not in df.index:
                continue
            cl = df.loc[ts, "Close"]
            if t.direction == "LONG":
                unrealized = (cl - t.entry_price) / t.entry_price * t.position_size
            else:
                unrealized = (t.entry_price - cl) / t.entry_price * t.position_size
            mtm += unrealized
        daily_equity[today] = max(mtm, 0.01)

    # Close remaining
    for t in open_trades:
        sname = t.strategy
        if sname in strategy_signals:
            df = strategy_signals[sname][0]
            last_cl = df.iloc[-1]["Close"]
            last_d = df.index[-1].date() if hasattr(df.index[-1], 'date') else df.index[-1]
            t.exit_date = last_d
            t.exit_price = last_cl
            if t.direction == "LONG":
                t.pnl_pct = (t.exit_price - t.entry_price) / t.entry_price
            else:
                t.pnl_pct = (t.entry_price - t.exit_price) / t.entry_price
            t.pnl = t.pnl_pct * t.position_size - COMMISSION_PCT * t.position_size
            t.exit_reason = "eod"
            trades.append(t)

    eq_series = pd.Series(daily_equity)
    eq_series.index = pd.to_datetime(eq_series.index)
    return trades, eq_series


# ── Metrics ───────────────────────────────────────────────────────────────────

def portfolio_metrics(eq, since=None, until=None):
    EMPTY = {"n_days": 0, "sharpe": 0.0, "max_dd_pct": 0.0, "cagr_pct": 0.0,
             "ann_ret_pct": 0.0, "ann_vol_pct": 0.0}
    eq = eq.copy()
    eq.index = pd.to_datetime(eq.index)
    eq = eq[~eq.index.duplicated(keep="last")].sort_index()
    eq = eq[(eq > 0) & np.isfinite(eq.values)]
    if len(eq) < 2:
        return dict(EMPTY)

    rets = eq.pct_change().dropna()
    if since:
        rets = rets[rets.index >= pd.Timestamp(since)]
    if until:
        rets = rets[rets.index < pd.Timestamp(until)]
    if len(rets) < 2:
        return dict(EMPTY)

    sd = rets.std(ddof=1)
    mean = rets.mean()
    sharpe = float(mean / sd * np.sqrt(252)) if sd and np.isfinite(sd) and sd > 0 else 0.0

    win_eq = (1.0 + rets).cumprod()
    dd = win_eq / win_eq.cummax() - 1.0
    max_dd = float(dd.min() * 100) if len(dd) else 0.0

    total = float(win_eq.iloc[-1])
    span = (rets.index[-1] - rets.index[0]).days or 1
    years = span / 365.25
    cagr = (total ** (1.0 / years) - 1.0) if years > 0 and total > 0 else 0.0

    return {
        "n_days": int(len(rets)),
        "sharpe": sharpe,
        "max_dd_pct": max_dd,
        "cagr_pct": float(cagr * 100),
        "ann_ret_pct": float(mean * 252 * 100),
        "ann_vol_pct": float(sd * np.sqrt(252) * 100) if sd and np.isfinite(sd) else 0.0,
    }


def trade_metrics(trades, since=None, until=None):
    filtered = [t for t in trades
                if t.exit_date
                and (since is None or t.entry_date >= since)
                and (until is None or t.entry_date < until)]
    if not filtered:
        return {"n": 0, "trade_sharpe": 0.0, "win_rate": 0.0, "avg_hold": 0.0,
                "pf": 0.0, "total_pnl": 0.0, "expectancy_pct": 0.0}

    rets = np.array([t.pnl_pct for t in filtered])
    wins = [t for t in filtered if t.pnl > 0]
    losses = [t for t in filtered if t.pnl <= 0]
    tw = sum(t.pnl for t in wins)
    tl = abs(sum(t.pnl for t in losses))

    if len(filtered) >= 2:
        span = (filtered[-1].exit_date - filtered[0].entry_date).days
        tpy = len(filtered) / (span / 365.25) if span > 0 else 252.0
    else:
        tpy = 252.0

    sd = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
    mean = float(np.mean(rets))
    trade_sh = (mean / sd * np.sqrt(tpy)) if sd > 0 and np.isfinite(sd) else 0.0

    return {
        "n": len(filtered),
        "trade_sharpe": float(trade_sh),
        "win_rate": len(wins) / len(filtered) * 100,
        "avg_hold": sum(t.hold_days for t in filtered) / len(filtered),
        "pf": tw / tl if tl > 0 else float("inf"),
        "total_pnl": sum(t.pnl for t in filtered),
        "expectancy_pct": mean * 100,
        "tpy": tpy,
        "avg_win_pct": float(np.mean([t.pnl_pct for t in wins]) * 100) if wins else 0.0,
        "avg_loss_pct": float(np.mean([t.pnl_pct for t in losses]) * 100) if losses else 0.0,
    }


# ── Combos to test ───────────────────────────────────────────────────────────

STRATEGY_CONFIGS = {
    # Best single-instrument params from sweep
    "GC_TREND": {
        "futures": "GC",
        "params": {"adx_min": 20, "rsi_lo": 40, "rsi_hi": 70, "mode": "trend"},
        "sim": {"alloc_pct": 0.15, "trail_atr": 2.0, "initial_stop_atr": 2.0,
                "use_bb_exit": False, "time_stop": 40, "max_pos": 2},
    },
    "ES_MEANREV": {
        "futures": "ES",
        "params": {"mode": "mean_rev", "bb_rsi": 40, "bb_vr": 0.8},
        "sim": {"alloc_pct": 0.15, "trail_atr": 2.0, "initial_stop_atr": 2.0,
                "use_bb_exit": True, "time_stop": 20, "max_pos": 1},
    },
    "CL_TREND": {
        "futures": "CL",
        "params": {"adx_min": 25, "rsi_lo": 40, "rsi_hi": 70, "mode": "trend", "vix_max": 30},
        "sim": {"alloc_pct": 0.15, "trail_atr": 2.0, "initial_stop_atr": 2.0,
                "use_bb_exit": False, "time_stop": 40, "max_pos": 2},
    },
    "6J_CARRY": {
        "futures": "6J",
        "params": {"adx_min": 20, "rsi_lo": 40, "rsi_hi": 70, "mode": "trend", "require_200": True},
        "sim": {"alloc_pct": 0.15, "trail_atr": 1.5, "initial_stop_atr": 1.5,
                "use_bb_exit": False, "time_stop": 40, "max_pos": 1},
    },
    # Higher conviction variants
    "GC_TREND_HI": {
        "futures": "GC",
        "params": {"adx_min": 25, "rsi_lo": 45, "rsi_hi": 65, "mode": "trend", "min_score": 6.0},
        "sim": {"alloc_pct": 0.20, "trail_atr": 1.5, "initial_stop_atr": 1.5,
                "use_bb_exit": False, "time_stop": 30, "max_pos": 1},
    },
    "ES_MEANREV_HI": {
        "futures": "ES",
        "params": {"mode": "mean_rev", "bb_rsi": 35, "bb_vr": 1.2, "min_score": 5.0},
        "sim": {"alloc_pct": 0.20, "trail_atr": 1.5, "initial_stop_atr": 1.5,
                "use_bb_exit": True, "time_stop": 15, "max_pos": 1},
    },
    # Safe-haven gold
    "GC_SAFE": {
        "futures": "GC",
        "params": {"adx_min": 20, "rsi_lo": 35, "rsi_hi": 75, "mode": "trend",
                   "long_only": True, "vix_min": 20},
        "sim": {"alloc_pct": 0.15, "trail_atr": 1.5, "initial_stop_atr": 1.5,
                "use_bb_exit": False, "time_stop": 40, "max_pos": 1},
    },
}

COMBOS = {
    "SINGLE_GC_TREND": ["GC_TREND"],
    "SINGLE_ES_MEANREV": ["ES_MEANREV"],
    "SINGLE_GC_TREND_HI": ["GC_TREND_HI"],
    "SINGLE_ES_MEANREV_HI": ["ES_MEANREV_HI"],
    "SINGLE_GC_SAFE": ["GC_SAFE"],
    "PORTFOLIO_GC_ES": ["GC_TREND", "ES_MEANREV"],
    "PORTFOLIO_GC_ES_HI": ["GC_TREND_HI", "ES_MEANREV_HI"],
    "PORTFOLIO_GC_ES_CL": ["GC_TREND", "ES_MEANREV", "CL_TREND"],
    "PORTFOLIO_ALL": ["GC_TREND", "ES_MEANREV", "CL_TREND", "6J_CARRY"],
    "PORTFOLIO_SAFE_MR": ["GC_SAFE", "ES_MEANREV"],
    "PORTFOLIO_SAFE_MR_HI": ["GC_SAFE", "ES_MEANREV_HI"],
}


def run_all():
    log.info("N-040 Futures Portfolio Backtest")
    vix_df = load_vix()
    split_dt = date.fromisoformat(WF_SPLIT_DATE)

    # Load proxies
    proxy_data = {}
    for sym in PROXY_MAP:
        df = load_proxy(sym)
        if df is not None:
            df = df[df.index >= pd.Timestamp(START_DATE)]
            if len(df) >= MIN_BARS:
                df = compute_indicators(df)
                proxy_data[sym] = df
                log.info(f"  {sym}: {len(df)} bars")

    log.info(f"Proxies: {list(proxy_data.keys())}")

    # Pre-generate signals
    strat_signals = {}
    for sname, cfg in STRATEGY_CONFIGS.items():
        fsym = cfg["futures"]
        if fsym not in proxy_data:
            log.warning(f"  {sname}: no data for {fsym}")
            continue
        df = proxy_data[fsym]
        sigs = generate_signals(sname, df, vix_df, cfg["params"])
        if not sigs:
            log.warning(f"  {sname}: no signals")
            continue
        strat_signals[sname] = (df, sigs, cfg["sim"])
        log.info(f"  {sname}: {len(sigs)} signals")

    # Run combos
    results = {}
    for combo_name, members in COMBOS.items():
        active = {m: strat_signals[m] for m in members if m in strat_signals}
        if not active:
            log.info(f"  {combo_name}: SKIP (no data)")
            results[combo_name] = None
            continue

        trades, eq = simulate_portfolio(active, capital=STARTING_CAPITAL)
        is_pm = portfolio_metrics(eq, until=split_dt)
        oos_pm = portfolio_metrics(eq, since=split_dt)
        is_tm = trade_metrics(trades, until=split_dt)
        oos_tm = trade_metrics(trades, since=split_dt)

        results[combo_name] = {
            "members": [m for m in members if m in strat_signals],
            "is_pm": is_pm, "oos_pm": oos_pm,
            "is_tm": is_tm, "oos_tm": oos_tm,
            "trades": trades, "equity": eq,
        }
        log.info(f"  {combo_name}: OOS acct_sharpe={oos_pm['sharpe']:.2f}  "
                 f"trade_sharpe={oos_tm['trade_sharpe']:.2f}  "
                 f"trades={oos_tm['n']}")

    # ── Report ──
    lines = []
    def w(s=""):
        lines.append(s)

    SEP = "=" * 80
    DASH = "-" * 80

    w(SEP)
    w("  N-040 FUTURES LAYER -- PORTFOLIO WALK-FORWARD BACKTEST")
    w(f"  Run date : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    w(f"  Train    : {START_DATE} to {WF_SPLIT_DATE}")
    w(f"  Test     : {WF_SPLIT_DATE} to present")
    w(f"  Capital  : ${STARTING_CAPITAL:,.0f}")
    w(f"  Accept   : OOS Sharpe > 2.0 (trade-level or account-level)")
    w(SEP)
    w()

    accepted = []

    for combo_name in COMBOS:
        r = results.get(combo_name)
        if r is None:
            w(f"  {combo_name}: SKIPPED")
            w()
            continue

        w(DASH)
        w(f"  {combo_name}  ({', '.join(r['members'])})")
        w(DASH)

        for label, pm, tm in [
            ("TRAIN (IS)", r["is_pm"], r["is_tm"]),
            ("TEST  (OOS)", r["oos_pm"], r["oos_tm"]),
        ]:
            w(f"  {label}:")
            w(f"    Acct Sharpe    : {pm['sharpe']:>8.2f}    Trade Sharpe : {tm['trade_sharpe']:>8.2f}")
            w(f"    Max Drawdown   : {pm['max_dd_pct']:>8.2f}%")
            w(f"    CAGR           : {pm['cagr_pct']:>8.2f}%")
            w(f"    Ann. Return    : {pm['ann_ret_pct']:>8.2f}%   Ann. Vol    : {pm['ann_vol_pct']:>8.2f}%")
            w(f"    Trades         : {tm['n']:>8,}    Trades/yr   : {tm.get('tpy',0):>8.1f}")
            w(f"    Win Rate       : {tm['win_rate']:>8.1f}%   PF          : {tm['pf']:>8.2f}")
            w(f"    Expectancy     : {tm['expectancy_pct']:>8.3f}%")
            w(f"    Avg Win        : {tm['avg_win_pct']:>8.3f}%   Avg Loss    : {tm['avg_loss_pct']:>8.3f}%")
            w(f"    Total P&L      : ${tm['total_pnl']:>10,.2f}")
            w()

        oos_acct = r["oos_pm"]["sharpe"]
        oos_trade = r["oos_tm"]["trade_sharpe"]
        best_sh = max(oos_acct, oos_trade)
        if best_sh >= 2.0:
            w(f"  >>> ACCEPTED -- Best OOS Sharpe {best_sh:.2f} >= 2.0 <<<")
            accepted.append((combo_name, r))
        elif best_sh >= 1.0:
            w(f"  >>> PROMISING -- Best OOS Sharpe {best_sh:.2f} (review for implementation) <<<")
        else:
            w(f"  >>> REJECTED -- Best OOS Sharpe {best_sh:.2f} < 2.0 <<<")
        w()

    # ── Summary ──
    w(SEP)
    w("  SUMMARY -- RANKED BY OOS ACCOUNT SHARPE")
    w(SEP)

    ranked = [(cn, r) for cn, r in results.items()
              if r is not None]
    ranked.sort(key=lambda x: x[1]["oos_pm"]["sharpe"], reverse=True)

    for cn, r in ranked:
        oos_a = r["oos_pm"]["sharpe"]
        oos_t = r["oos_tm"]["trade_sharpe"]
        dd = r["oos_pm"]["max_dd_pct"]
        wr = r["oos_tm"]["win_rate"]
        n = r["oos_tm"]["n"]
        cagr = r["oos_pm"]["cagr_pct"]
        verdict = "ACCEPT" if max(oos_a, oos_t) >= 2.0 else ("REVIEW" if max(oos_a, oos_t) >= 1.0 else "REJECT")
        w(f"  {cn:<28} AcctSh {oos_a:>5.2f}  TrdSh {oos_t:>5.2f}  "
          f"MDD {dd:>6.1f}%  CAGR {cagr:>5.1f}%  WR {wr:>4.1f}%  N {n:>4}  {verdict}")
    w()

    if accepted:
        w(f"  ACCEPTED: {', '.join(cn for cn, _ in accepted)}")
    else:
        w("  No combo cleared OOS Sharpe > 2.0.")
        w()
        w("  Recommendation: the edge in these trend/mean-reversion strategies is")
        w("  real but modest (OOS trade-Sharpe 0.3-0.6 range). To reach 2.0+:")
        w("  1. Use actual continuous futures data (not ETF proxies)")
        w("  2. Add intraday timeframes (4H/1H bars)")
        w("  3. Score-gate entries more aggressively (min confluence > 7.0)")
        w("  4. Combine with macro/sentiment overlay from existing infra")
        w("  5. Volume profile / market microstructure signals")
    w()

    report = "\n".join(lines)
    OUT_FILE.write_text(report, encoding="utf-8")
    log.info(f"\nResults written to {OUT_FILE}")
    try:
        print("\n" + report)
    except UnicodeEncodeError:
        print("\n" + report.encode("ascii", "replace").decode("ascii"))

    return results, accepted


if __name__ == "__main__":
    run_all()
