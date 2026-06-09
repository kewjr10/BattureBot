"""
scalp_signal_research.py — Intraday signal stack backtest for SCALP layer
==========================================================================
Tests 5 strategies on 60 days of 5-min yfinance data across 20 liquid names.
Frictions: 5 bps commission + 2 bps slippage (round-trip = 7 bps total).

Run: python agents/scratch/scalp_signal_research.py
Output: agents/scratch/scalp_research_results.json
"""

import json
import warnings
from datetime import datetime, timedelta, date
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

# ── Universe & Config ────────────────────────────────────────────────────────
UNIVERSE = [
    "SPY", "QQQ", "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN",
    "META", "TSLA", "AVGO", "JPM", "GS", "AMD", "NFLX",
    "CRM", "HD", "UNH", "XOM", "BAC", "LLY",
]
FRICTION_RT_BPS = 7          # 5 bps commission + 2 bps slippage, round-trip
MIN_TRADES      = 5          # minimum trades per symbol to include in aggregate
ANNUALIZE       = 252        # trading days / year

OUTPUT_FILE = Path(__file__).parent / "scalp_research_results.json"


# ── Data fetch ───────────────────────────────────────────────────────────────
def fetch_5m(symbol: str, days: int = 58) -> pd.DataFrame:
    """Fetch 5-min bars (yfinance limit ~60 calendar days)."""
    end   = datetime.now()
    start = end - timedelta(days=days)
    try:
        df = yf.download(symbol, interval="5m", start=start, end=end,
                         auto_adjust=True, progress=False)
        if df.empty:
            return pd.DataFrame()
        # Flatten MultiIndex columns if present
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        df.index = pd.to_datetime(df.index)
        # Localise to ET
        try:
            df.index = df.index.tz_convert("America/New_York")
        except Exception:
            try:
                df.index = df.index.tz_localize("UTC").tz_convert("America/New_York")
            except Exception:
                pass
        df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
        return df
    except Exception as e:
        print(f"  fetch error {symbol}: {e}")
        return pd.DataFrame()


# ── Metrics helper ───────────────────────────────────────────────────────────
def compute_metrics(trades: list[dict]) -> dict:
    """Compute win rate, avg hold, Sharpe, MDD, profit factor from trade list."""
    if len(trades) < 2:
        return {}

    df = pd.DataFrame(trades)
    # Apply round-trip friction
    df["pnl_net"] = df["pnl_raw"] - df["entry_price"] * df.get("shares", 1) * (FRICTION_RT_BPS / 10_000)

    wins   = df[df["pnl_net"] > 0]
    losses = df[df["pnl_net"] <= 0]
    win_rate     = len(wins) / len(df) * 100
    avg_hold_min = df["hold_min"].mean()

    # Daily P&L for Sharpe
    df["date"] = pd.to_datetime(df["date"])
    daily = df.groupby("date")["pnl_net"].sum()
    sharpe = 0.0
    if daily.std() > 0:
        sharpe = round(daily.mean() / daily.std() * np.sqrt(ANNUALIZE), 3)

    # Equity curve MDD
    cum = df["pnl_net"].cumsum().values
    running_max = np.maximum.accumulate(cum)
    dd = (cum - running_max)
    mdd = float(dd.min()) if len(dd) else 0.0

    gross_wins   = wins["pnl_net"].sum()
    gross_losses = abs(losses["pnl_net"].sum())
    pf = round(gross_wins / gross_losses, 3) if gross_losses > 0 else float("inf")

    return {
        "trade_count":  len(df),
        "win_rate_pct": round(win_rate, 1),
        "avg_hold_min": round(avg_hold_min, 1),
        "sharpe":       sharpe,
        "max_dd":       round(mdd, 4),
        "profit_factor":pf,
    }


# ── Strategy 1: ORB (Opening Range Breakout) ─────────────────────────────────
def strategy_orb(df: pd.DataFrame, symbol: str) -> list[dict]:
    """15-min opening range. Enter on breakout with volume confirmation."""
    trades = []

    for day, grp in df.groupby(df.index.date):
        grp = grp.sort_index()
        # 9:30–9:44 (first 3 × 5-min bars) = opening range
        session_start = pd.Timestamp(day, tz=grp.index.tz) + pd.Timedelta(hours=9, minutes=30)
        session_end   = pd.Timestamp(day, tz=grp.index.tz) + pd.Timedelta(hours=15, minutes=50)
        or_end        = pd.Timestamp(day, tz=grp.index.tz) + pd.Timedelta(hours=9, minutes=45)

        range_bars = grp[grp.index < or_end]
        if len(range_bars) < 2:
            continue
        or_high = range_bars["High"].max()
        or_low  = range_bars["Low"].min()
        or_mid  = (or_high + or_low) / 2

        post_bars = grp[grp.index >= or_end]
        if post_bars.empty:
            continue

        vol_ref = post_bars["Volume"].rolling(5, min_periods=1).mean().shift(1)
        in_trade = False

        for i, (ts, row) in enumerate(post_bars.iterrows()):
            if ts >= session_end:
                if in_trade:
                    exit_p  = row["Close"]
                    pnl_raw = (exit_p - entry_p) * shares
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "ORB",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": (ts - entry_ts).seconds // 60,
                        "exit_reason": "EOD",
                    })
                    in_trade = False
                break

            if in_trade:
                # Stop: OR midpoint; Target: entry + 2*(entry-stop)
                stop_p   = or_mid
                target_p = entry_p + 2 * (entry_p - stop_p)
                if row["Low"] <= stop_p:
                    exit_p  = stop_p
                    pnl_raw = (exit_p - entry_p) * shares
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "ORB",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": (ts - entry_ts).seconds // 60,
                        "exit_reason": "stop",
                    })
                    in_trade = False
                elif row["High"] >= target_p:
                    exit_p  = target_p
                    pnl_raw = (exit_p - entry_p) * shares
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "ORB",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": (ts - entry_ts).seconds // 60,
                        "exit_reason": "target",
                    })
                    in_trade = False
            else:
                vol_avg_i = vol_ref.iloc[i] if i < len(vol_ref) else 0
                vol_ok = (row["Volume"] >= 1.5 * vol_avg_i) if vol_avg_i > 0 else False
                if row["Close"] > or_high and vol_ok:
                    entry_p  = row["Close"]
                    entry_ts = ts
                    shares   = 1
                    in_trade = True

    return trades


# ── Strategy 2: VWAP Reclaim ─────────────────────────────────────────────────
def strategy_vwap_reclaim(df: pd.DataFrame, symbol: str) -> list[dict]:
    """Price dips below VWAP then closes back above with volume surge."""
    trades = []

    for day, grp in df.groupby(df.index.date):
        grp = grp.sort_index()
        session_end = pd.Timestamp(day, tz=grp.index.tz) + pd.Timedelta(hours=15, minutes=50)

        if len(grp) < 5:
            continue

        # Compute VWAP
        tp     = (grp["High"] + grp["Low"] + grp["Close"]) / 3
        cum_tp = (tp * grp["Volume"]).cumsum()
        cum_v  = grp["Volume"].cumsum()
        vwap   = cum_tp / cum_v

        vol_ma20 = grp["Volume"].rolling(20, min_periods=5).mean().shift(1)
        session_low = grp["Low"].min()

        in_trade = False
        below_vwap = False

        for i, (ts, row) in enumerate(grp.iterrows()):
            if ts >= session_end:
                if in_trade:
                    exit_p  = row["Close"]
                    pnl_raw = (exit_p - entry_p) * shares
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "VWAP_RECLAIM",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": (ts - entry_ts).seconds // 60,
                        "exit_reason": "EOD",
                    })
                    in_trade = False
                break

            v = vwap.iloc[i]

            if in_trade:
                stop_p = session_low
                if row["Low"] <= stop_p:
                    exit_p  = stop_p
                    pnl_raw = (exit_p - entry_p) * shares
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "VWAP_RECLAIM",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": (ts - entry_ts).seconds // 60,
                        "exit_reason": "stop",
                    })
                    in_trade = False
                    below_vwap = False
            else:
                # Track when price dips below VWAP
                if row["Close"] < v:
                    below_vwap = True
                # Reclaim: close above VWAP after being below, with volume surge
                if below_vwap and row["Close"] > v:
                    vol_ref_i = vol_ma20.iloc[i] if i < len(vol_ma20) else 0
                    vol_surge = (row["Volume"] >= 1.5 * vol_ref_i) if vol_ref_i > 0 else False
                    if vol_surge:
                        entry_p   = row["Close"]
                        entry_ts  = ts
                        shares    = 1
                        in_trade  = True
                        below_vwap = False

    return trades


# ── Strategy 3: EMA Momentum ─────────────────────────────────────────────────
def ema(series: pd.Series, n: int) -> pd.Series:
    return series.ewm(span=n, adjust=False).mean()


def adx_14(df: pd.DataFrame, n: int = 14) -> pd.Series:
    high, low, close = df["High"], df["Low"], df["Close"]
    tr  = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=n, adjust=False).mean()

    dm_plus  = (high - high.shift()).clip(lower=0)
    dm_minus = (low.shift() - low).clip(lower=0)
    dm_plus  = dm_plus.where(dm_plus > dm_minus, 0)
    dm_minus = dm_minus.where(dm_minus > dm_plus, 0)

    di_plus  = 100 * dm_plus.ewm(span=n, adjust=False).mean()  / atr
    di_minus = 100 * dm_minus.ewm(span=n, adjust=False).mean() / atr
    dx       = 100 * (di_plus - di_minus).abs() / (di_plus + di_minus + 1e-9)
    return dx.ewm(span=n, adjust=False).mean()


def strategy_ema_momentum(df: pd.DataFrame, symbol: str) -> list[dict]:
    """EMA9 x EMA21 crossover on 5-min with ADX > 20."""
    trades = []

    e9  = ema(df["Close"], 9)
    e21 = ema(df["Close"], 21)
    adx = adx_14(df)

    cross_up   = (e9 > e21) & (e9.shift() <= e21.shift())
    cross_down = (e9 < e21) & (e9.shift() >= e21.shift())

    in_trade = False

    for i, (ts, row) in enumerate(df.iterrows()):
        if i < 22:
            continue

        # EOD close
        if in_trade:
            is_eod = ts.hour == 15 and ts.minute >= 50
            if is_eod:
                exit_p  = row["Close"]
                pnl_raw = (exit_p - entry_p) * shares
                trades.append({
                    "symbol": symbol, "date": ts.date(), "strategy": "EMA_MOMENTUM",
                    "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                    "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                    "exit_reason": "EOD",
                })
                in_trade = False
                continue
            # Stop: prior swing low (3-bar low)
            stop_p = df["Low"].iloc[i-3:i].min() if i >= 3 else entry_p * 0.98
            if row["Low"] <= stop_p:
                exit_p  = stop_p
                pnl_raw = (exit_p - entry_p) * shares
                trades.append({
                    "symbol": symbol, "date": ts.date(), "strategy": "EMA_MOMENTUM",
                    "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                    "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                    "exit_reason": "stop",
                })
                in_trade = False
            elif cross_down.iloc[i]:
                exit_p  = row["Close"]
                pnl_raw = (exit_p - entry_p) * shares
                trades.append({
                    "symbol": symbol, "date": ts.date(), "strategy": "EMA_MOMENTUM",
                    "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                    "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                    "exit_reason": "cross_down",
                })
                in_trade = False
        else:
            if cross_up.iloc[i] and adx.iloc[i] > 20:
                entry_p   = row["Close"]
                entry_ts  = ts
                shares    = 1
                in_trade  = True

    return trades


# ── Strategy 4: Gap Fill ─────────────────────────────────────────────────────
def strategy_gap_fill(df: pd.DataFrame, symbol: str) -> list[dict]:
    """Gap up > 1.5% at open — fade with target at prior close."""
    trades = []

    days = sorted(df.index.date)
    daily_close: dict[date, float] = {}

    # Compute prior-day close from daily bars
    try:
        daily_raw = yf.download(symbol, period="65d", interval="1d",
                                auto_adjust=True, progress=False)
        if isinstance(daily_raw.columns, pd.MultiIndex):
            daily_raw.columns = daily_raw.columns.droplevel(1)
        for d, row in daily_raw.iterrows():
            daily_close[pd.Timestamp(d).date()] = float(row["Close"])
    except Exception:
        pass

    for day in days:
        grp = df[df.index.date == day].sort_index()
        if grp.empty:
            continue
        session_end = pd.Timestamp(day, tz=grp.index.tz) + pd.Timedelta(hours=15, minutes=50)

        prev_day = date.fromordinal(day.toordinal() - 1)
        # Walk back to find the prior trading day
        for offset in range(1, 8):
            candidate = date.fromordinal(day.toordinal() - offset)
            if candidate in daily_close:
                prior_close = daily_close[candidate]
                break
        else:
            continue

        # Day open = first bar open
        day_open = float(grp.iloc[0]["Open"])
        gap_pct  = (day_open - prior_close) / prior_close * 100

        if gap_pct < 1.5:
            continue

        in_trade = False

        for i, (ts, row) in enumerate(grp.iterrows()):
            if ts >= session_end:
                if in_trade:
                    exit_p  = row["Close"]
                    pnl_raw = (prior_close - exit_p) * shares   # short
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "GAP_FILL",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                        "exit_reason": "EOD",
                    })
                    in_trade = False
                break

            if in_trade:
                # Target: prior close (gap fill), stop: day high
                if row["Low"] <= prior_close:
                    exit_p  = prior_close
                    pnl_raw = (entry_p - exit_p) * shares  # short
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "GAP_FILL",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                        "exit_reason": "target",
                    })
                    in_trade = False
                elif row["High"] >= day_high_so_far:
                    exit_p  = day_high_so_far
                    pnl_raw = (entry_p - exit_p) * shares  # short, loss
                    trades.append({
                        "symbol": symbol, "date": day, "strategy": "GAP_FILL",
                        "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                        "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                        "exit_reason": "stop",
                    })
                    in_trade = False
                else:
                    day_high_so_far = max(day_high_so_far, row["High"])
            elif i == 0:
                # Enter short when first bar closes below open
                if row["Close"] < day_open:
                    entry_p  = row["Close"]
                    entry_ts = ts
                    shares   = 1
                    day_high_so_far = float(grp["High"].max())
                    in_trade = True

    return trades


# ── Strategy 5: Momentum Continuation ───────────────────────────────────────
def rsi(series: pd.Series, n: int = 14) -> pd.Series:
    delta  = series.diff()
    gain   = delta.clip(lower=0).ewm(span=n, adjust=False).mean()
    loss   = (-delta.clip(upper=0)).ewm(span=n, adjust=False).mean()
    rs     = gain / (loss + 1e-9)
    return 100 - 100 / (1 + rs)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    high, low, close = df["High"], df["Low"], df["Close"]
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(span=n, adjust=False).mean()


def strategy_momentum_continuation(df: pd.DataFrame, symbol: str) -> list[dict]:
    """RSI(14) crosses above 55 from below while EMA9 > EMA21. Target = 1.5×ATR."""
    trades = []

    rsi14  = rsi(df["Close"])
    e9     = ema(df["Close"], 9)
    e21    = ema(df["Close"], 21)
    atr14  = atr(df)

    rsi_cross = (rsi14 > 55) & (rsi14.shift() <= 55)

    in_trade = False

    for i, (ts, row) in enumerate(df.iterrows()):
        if i < 22:
            continue

        if in_trade:
            is_eod = ts.hour == 15 and ts.minute >= 50
            if is_eod:
                exit_p  = row["Close"]
                pnl_raw = (exit_p - entry_p) * shares
                trades.append({
                    "symbol": symbol, "date": ts.date(), "strategy": "MOMENTUM_CONT",
                    "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                    "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                    "exit_reason": "EOD",
                })
                in_trade = False
                continue
            # Stop: prior bar low
            stop_p   = df["Low"].iloc[i - 1]
            target_p = entry_p + 1.5 * atr_at_entry

            if row["Low"] <= stop_p:
                exit_p  = stop_p
                pnl_raw = (exit_p - entry_p) * shares
                trades.append({
                    "symbol": symbol, "date": ts.date(), "strategy": "MOMENTUM_CONT",
                    "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                    "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                    "exit_reason": "stop",
                })
                in_trade = False
            elif row["High"] >= target_p:
                exit_p  = target_p
                pnl_raw = (exit_p - entry_p) * shares
                trades.append({
                    "symbol": symbol, "date": ts.date(), "strategy": "MOMENTUM_CONT",
                    "entry_price": entry_p, "exit_price": exit_p, "shares": shares,
                    "pnl_raw": pnl_raw, "hold_min": int((ts - entry_ts).total_seconds() // 60),
                    "exit_reason": "target",
                })
                in_trade = False
        else:
            if rsi_cross.iloc[i] and e9.iloc[i] > e21.iloc[i]:
                entry_p      = row["Close"]
                entry_ts     = ts
                shares       = 1
                atr_at_entry = float(atr14.iloc[i])
                in_trade     = True

    return trades


# ── Main ─────────────────────────────────────────────────────────────────────
def run_all():
    strategies = {
        "ORB":             strategy_orb,
        "VWAP_RECLAIM":    strategy_vwap_reclaim,
        "EMA_MOMENTUM":    strategy_ema_momentum,
        "GAP_FILL":        strategy_gap_fill,
        "MOMENTUM_CONT":   strategy_momentum_continuation,
    }

    all_trades: dict[str, list] = {s: [] for s in strategies}

    for symbol in UNIVERSE:
        print(f"  Fetching {symbol}...", end=" ", flush=True)
        df = fetch_5m(symbol)
        if df.empty or len(df) < 50:
            print("skipped (insufficient data)")
            continue
        print(f"{len(df)} bars", end="")

        for strat_name, strat_fn in strategies.items():
            try:
                trades = strat_fn(df.copy(), symbol)
                if len(trades) >= MIN_TRADES:
                    all_trades[strat_name].extend(trades)
                    print(f"  {strat_name}: {len(trades)} trades", end="")
            except Exception as e:
                print(f"  {strat_name}: ERROR {e}", end="")
        print()

    # Compute aggregate metrics
    results = {}
    print("\n" + "="*65)
    print(f"{'STRATEGY':<20} {'TRADES':>6} {'WIN%':>6} {'HOLD_MIN':>9} {'SHARPE':>7} {'MDD':>8} {'PF':>6}")
    print("-"*65)

    for strat_name, trades in all_trades.items():
        if len(trades) < 2:
            m = {"trade_count": len(trades), "note": "insufficient trades"}
        else:
            m = compute_metrics(trades)
        results[strat_name] = m
        print(
            f"{strat_name:<20} "
            f"{m.get('trade_count',0):>6} "
            f"{m.get('win_rate_pct',0):>6.1f} "
            f"{m.get('avg_hold_min',0):>9.1f} "
            f"{m.get('sharpe',0):>7.3f} "
            f"{m.get('max_dd',0):>8.4f} "
            f"{m.get('profit_factor',0):>6.3f}"
        )

    print("="*65)

    # Rank by Sharpe
    ranked = sorted(
        [(s, m) for s, m in results.items() if "sharpe" in m],
        key=lambda x: x[1]["sharpe"],
        reverse=True,
    )

    print("\n📊 RANKING BY SHARPE:")
    for rank, (s, m) in enumerate(ranked, 1):
        print(f"  {rank}. {s:<20} Sharpe={m['sharpe']:+.3f}  WinRate={m.get('win_rate_pct',0):.1f}%  "
              f"Trades={m.get('trade_count',0)}  PF={m.get('profit_factor',0):.3f}")

    winner = ranked[0][0] if ranked else "ORB"
    print(f"\n✅ WINNER: {winner}")

    # Write JSON for builder
    output = {
        "run_date": date.today().isoformat(),
        "universe_size": len(UNIVERSE),
        "friction_rt_bps": FRICTION_RT_BPS,
        "results": results,
        "ranking": [r[0] for r in ranked],
        "recommended_strategy": winner,
    }
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w") as fh:
        json.dump(output, fh, indent=2)
    print(f"\nResults written to: {OUTPUT_FILE}")

    return output


if __name__ == "__main__":
    print("BattureBot SCALP Signal Research — 5-min intraday backtest")
    print(f"Universe: {len(UNIVERSE)} symbols | Frictions: {FRICTION_RT_BPS} bps RT\n")
    run_all()
