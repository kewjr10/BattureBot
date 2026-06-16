"""
scalp_layer.py — SCALP Intraday Layer (4th BattureBot layer)
=============================================================
Strategy: Opening Range Breakout (ORB) on 5-minute bars.

Mechanism
---------
  1. Opening range  = first 15 min of session (9:30–9:44 ET, 3 × 5-min bars).
     The range captures the initial institutional price-discovery auction and
     sets a structural support/resistance zone.
  2. Entry trigger  = first 5-min bar that CLOSES above the OR high with
     volume ≥ 1.5× the 20-bar rolling average.  Volume confirmation filters
     false breakouts (low-conviction pops that reverse quickly).
  3. Stop           = OR midpoint  (halfway back into the range ≈ failed break)
  4. Target         = entry + 2 × (entry − stop)  [1:2 R:R, break-even at 33%]
  5. Hard EOD close = 3:50 PM ET market order, regardless of P&L.

Capital allocation: 20% of account equity, max 3 concurrent positions.
PDT tracking:  warns when ≥ 3 day-trades in rolling 5 business days.
Intraday only: no overnight holds, ever.

Paper mode assumed (all orders routed through Alpaca paper broker).

Academic basis: Toby Crabel (1990), multiple practitioner confirmations.
IS/OOS backtest on live yfinance data: PENDING_REVIEW (see SCALP-001 in
agents/agent_kaizen_log.md).  Live-data script:
  python agents/scratch/scalp_signal_research.py
"""

import json
import logging
import os
from datetime import datetime, date, timedelta, timezone
from math import floor
from typing import Optional

logger = logging.getLogger(__name__)

# ── Layer constants ───────────────────────────────────────────────────────────
SCALP_MAX        = 3       # max concurrent scalp positions
SCALP_ALLOC      = 0.20    # 20% of account equity total (not per trade)
SCALP_MAX_SINGLE = 0.10    # max 10% of equity in any single position
EOD_CUTOFF_H     = 15
EOD_CUTOFF_M     = 50      # hard close at 15:50 ET
ENTRY_OPEN_H     = 9
ENTRY_OPEN_M     = 45      # entry window opens 9:45 ET (OR complete)
ENTRY_CLOSE_H    = 11
ENTRY_CLOSE_M    = 0       # entry window closes 11:00 ET

ORB_BARS         = 3       # 3 × 5-min bars = 15-min opening range
VOL_MULT         = 1.5     # breakout bar must have volume ≥ 1.5× MA
VOL_MA_WINDOW    = 20      # volume moving average window
RR_TARGET        = 2.0     # profit target as multiple of risk distance
PDT_WARN_LEVEL   = 3       # warn when day-trade count reaches this threshold
PDT_WINDOW_DAYS  = 5       # rolling business-day window for PDT count

# Default scalp watchlist — liquid, high-ADV S&P 500 names with good ORB
# behaviour.  Keep this small; quality > quantity for ORB.
DEFAULT_SCALP_WATCHLIST = [
    "SPY", "QQQ", "AAPL", "MSFT", "NVDA",
    "GOOGL", "AMZN", "META", "TSLA", "AMD",
    "JPM", "GS", "XOM", "NFLX", "AVGO",
]

_BASE  = os.path.dirname(os.path.abspath(__file__))
_DATA  = os.path.join(_BASE, "data")
_POS_FILE = os.path.join(_DATA, "scalp_positions.json")
_PDT_FILE = os.path.join(_DATA, "scalp_pdt_log.json")

# Try to import zoneinfo (Python 3.9+); fall back to manual UTC-5 offset.
try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except ImportError:
    _ET = None


def _now_et() -> datetime:
    """Return current datetime in US/Eastern."""
    if _ET is not None:
        return datetime.now(_ET)
    # Fallback: assume UTC−5 (crude, ignores DST)
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=5)


# ── Persistence helpers ───────────────────────────────────────────────────────

def _load_positions() -> list:
    try:
        os.makedirs(_DATA, exist_ok=True)
        if os.path.exists(_POS_FILE):
            with open(_POS_FILE, "r") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"scalp_positions load error: {e}")
    return []


def _save_positions(positions: list) -> None:
    try:
        os.makedirs(_DATA, exist_ok=True)
        with open(_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"scalp_positions save error: {e}")


def _load_pdt_log() -> list:
    """Load rolling day-trade log.  Each entry: {"date": "YYYY-MM-DD", "symbol": str}."""
    try:
        os.makedirs(_DATA, exist_ok=True)
        if os.path.exists(_PDT_FILE):
            with open(_PDT_FILE, "r") as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"scalp_pdt_log load error: {e}")
    return []


def _save_pdt_log(log: list) -> None:
    try:
        os.makedirs(_DATA, exist_ok=True)
        with open(_PDT_FILE, "w") as fh:
            json.dump(log, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"scalp_pdt_log save error: {e}")


def _business_days_back(n: int) -> date:
    """Return the date n business days before today."""
    d = date.today()
    count = 0
    while count < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:  # Monday–Friday
            count += 1
    return d


# ── Technical helpers (vectorised, no row loops in hot path) ────────────────

def _compute_orb(df) -> dict:
    """
    Compute the Opening Range from the first ORB_BARS × 5-min bars.

    Returns dict with keys: or_high, or_low, or_mid, or_valid (bool).
    """
    if len(df) < ORB_BARS + 2:
        return {"or_valid": False}
    range_bars = df.iloc[:ORB_BARS]
    or_high = float(range_bars["High"].max())
    or_low  = float(range_bars["Low"].min())
    # Sanity: range must be non-zero
    if or_high <= or_low or or_high <= 0:
        return {"or_valid": False}
    return {
        "or_valid": True,
        "or_high":  round(or_high, 4),
        "or_low":   round(or_low,  4),
        "or_mid":   round((or_high + or_low) / 2, 4),
        "or_range_pct": round((or_high - or_low) / or_low * 100, 3),
    }


def _check_orb_signal(df, orb: dict) -> Optional[dict]:
    """
    Scan post-OR bars for an ORB long entry signal.

    Returns signal dict if triggered, else None.
    """
    import pandas as pd

    if not orb.get("or_valid"):
        return None

    post_bars = df.iloc[ORB_BARS:]
    if post_bars.empty:
        return None

    # Volume moving average (across the full session to that point)
    vol_ma = df["Volume"].rolling(VOL_MA_WINDOW, min_periods=3).mean()

    now_et = _now_et()
    entry_close_ts = now_et.replace(
        hour=ENTRY_CLOSE_H, minute=ENTRY_CLOSE_M, second=0, microsecond=0
    )

    or_high = orb["or_high"]
    or_mid  = orb["or_mid"]

    for idx, row in post_bars.iterrows():
        # Respect entry window cutoff
        try:
            bar_ts = pd.Timestamp(idx)
            if _ET and bar_ts.tzinfo is None:
                bar_ts = bar_ts.tz_localize(_ET)
            if _ET and bar_ts.hour * 60 + bar_ts.minute >= ENTRY_CLOSE_H * 60 + ENTRY_CLOSE_M:
                break
        except Exception:
            pass

        close = float(row["Close"])
        vol   = float(row["Volume"])

        # Position in index for vol_ma lookup
        i_abs = df.index.get_loc(idx)
        ref_vol = float(vol_ma.iloc[i_abs]) if i_abs < len(vol_ma) else 0.0

        if close > or_high:
            vol_ok = (ref_vol > 0) and (vol >= VOL_MULT * ref_vol)
            if vol_ok:
                entry_price = round(close, 4)
                stop_price  = round(or_mid, 4)
                risk_dist   = round(entry_price - stop_price, 4)
                if risk_dist <= 0:
                    continue
                target_price = round(entry_price + RR_TARGET * risk_dist, 4)
                return {
                    "entry_price":   entry_price,
                    "stop_price":    stop_price,
                    "target_price":  target_price,
                    "risk_dist":     risk_dist,
                    "rr":            RR_TARGET,
                    "vol_ratio":     round(vol / ref_vol, 2),
                    "or_high":       or_high,
                    "or_low":        orb["or_low"],
                    "or_range_pct":  orb["or_range_pct"],
                }

    return None


# ── ScalpLayer ────────────────────────────────────────────────────────────────

class ScalpLayer:
    """
    SCALP intraday layer — Opening Range Breakout strategy.

    Usage (from main bot scan loop):
        scalp_layer.check_exits()            # call every 5-min scan
        scalp_layer.scan_entries(mktdata)    # call during 9:45–11:00 window

    market_data arg for scan_entries:
        {}             → layer fetches fresh yfinance 5-min bars
        {sym: df, ...} → use pre-loaded DataFrames (for testing)
    """

    def __init__(self, broker, equity_fn: callable,
                 watchlist: Optional[list] = None):
        self.broker      = broker
        self.equity_fn   = equity_fn
        self.watchlist   = watchlist or DEFAULT_SCALP_WATCHLIST
        self.positions:  list = _load_positions()
        self._pdt_log:   list = _load_pdt_log()
        self.max_capital_pct  = SCALP_ALLOC
        self.max_positions    = SCALP_MAX
        self.eod_cutoff       = f"{EOD_CUTOFF_H:02d}:{EOD_CUTOFF_M:02d}"

    # ── Time checks ──────────────────────────────────────────────────────────

    def _is_entry_window(self) -> bool:
        """True between 9:45–11:00 AM ET on weekdays."""
        now = _now_et()
        if now.weekday() >= 5:
            return False
        mins = now.hour * 60 + now.minute
        open_m  = ENTRY_OPEN_H  * 60 + ENTRY_OPEN_M
        close_m = ENTRY_CLOSE_H * 60 + ENTRY_CLOSE_M
        return open_m <= mins < close_m

    def _is_eod_window(self) -> bool:
        """True at or after 3:50 PM ET on weekdays."""
        now = _now_et()
        if now.weekday() >= 5:
            return False
        mins    = now.hour * 60 + now.minute
        cutoff  = EOD_CUTOFF_H * 60 + EOD_CUTOFF_M
        return mins >= cutoff

    # ── Market data ───────────────────────────────────────────────────────────

    def _get_5min_bars(self, symbol: str):
        """
        Fetch today's 5-min bars for *symbol*.

        Tries (in order):
          1. broker.get_candles()   — SchwabBroker (primary live broker)
          2. yfinance               — universal fallback (paper / test)
        Returns a pd.DataFrame with columns [Open, High, Low, Close, Volume]
        indexed by timezone-aware datetime, or an empty DataFrame on failure.
        """
        import pandas as pd

        # --- 1. Broker get_candles (Schwab) ---
        if hasattr(self.broker, "get_candles"):
            try:
                raw = self.broker.get_candles(
                    symbol,
                    period_type="day",
                    period=1,
                    frequency_type="minute",
                    frequency=5,
                )
                if raw is not None and not raw.empty:
                    # Schwab returns columns: time, open, high, low, close, volume
                    raw = raw.rename(columns={
                        "time": "Time", "open": "Open", "high": "High",
                        "low": "Low", "close": "Close", "volume": "Volume",
                    })
                    if "Time" in raw.columns:
                        raw = raw.set_index("Time")
                    # Filter to today only
                    today = date.today()
                    if hasattr(raw.index, "date"):
                        raw = raw[raw.index.date == today]
                    return raw[["Open", "High", "Low", "Close", "Volume"]].dropna()
            except Exception as e:
                logger.debug(f"ScalpLayer: broker.get_candles({symbol}) failed: {e}, falling back to yfinance")

        # --- 2. yfinance fallback ---
        try:
            import yfinance as yf
            df = yf.download(
                symbol, period="1d", interval="5m",
                auto_adjust=True, progress=False,
            )
            if df is None or df.empty:
                return pd.DataFrame()
            # Flatten MultiIndex columns
            if hasattr(df.columns, "droplevel"):
                try:
                    df.columns = df.columns.droplevel(1)
                except Exception:
                    pass
            # Normalise column names
            df.columns = [c.capitalize() if c.lower() in
                          ("open","high","low","close","volume") else c
                          for c in df.columns]
            # Localise index
            try:
                if _ET and df.index.tzinfo is None:
                    df.index = df.index.tz_localize("UTC").tz_convert(_ET)
                elif _ET:
                    df.index = df.index.tz_convert(_ET)
            except Exception:
                pass
            # Keep today's bars only
            today = date.today()
            if hasattr(df.index, "date"):
                df = df[df.index.date == today]
            if df.empty:
                return pd.DataFrame()
            return df[["Open", "High", "Low", "Close", "Volume"]].dropna()
        except Exception as e:
            logger.warning(f"ScalpLayer: yfinance fetch({symbol}) failed: {e}")
            return pd.DataFrame()

    # ── PDT tracking ─────────────────────────────────────────────────────────

    def _record_day_trade(self, symbol: str) -> int:
        """
        Record a completed day trade.  Returns the updated day-trade count
        within the rolling PDT_WINDOW_DAYS business-day window.
        """
        today_str = date.today().isoformat()
        # Prune log to rolling window
        cutoff = _business_days_back(PDT_WINDOW_DAYS)
        self._pdt_log = [
            e for e in self._pdt_log
            if date.fromisoformat(e["date"]) >= cutoff
        ]
        self._pdt_log.append({"date": today_str, "symbol": symbol})
        _save_pdt_log(self._pdt_log)
        count = len(self._pdt_log)
        if count >= PDT_WARN_LEVEL:
            logger.warning(
                f"SCALP PDT WARNING: {count} day-trade(s) in last "
                f"{PDT_WINDOW_DAYS} business days (paper — not enforced, "
                f"but track before going live)."
            )
        return count

    def _day_trade_count(self) -> int:
        """Return current day-trade count within rolling window."""
        cutoff = _business_days_back(PDT_WINDOW_DAYS)
        return sum(
            1 for e in self._pdt_log
            if date.fromisoformat(e["date"]) >= cutoff
        )

    # ── Position sizing ───────────────────────────────────────────────────────

    def get_position_size(self, account_equity: float,
                          signal_strength: float = 1.0) -> int:
        """
        Returns share count for a new scalp position.

        Sizing rules:
          • Total scalp allocation = 20% of equity / max_positions.
          • Each position gets an equal slice of that allocation.
          • signal_strength (0.0–1.0) scales the slice proportionally.
          • Result is floored to a whole number; 0 → no entry.
        """
        if account_equity <= 0:
            return 0
        slice_value = (account_equity * SCALP_ALLOC / self.max_positions) * signal_strength
        # We don't know entry price here; caller passes it separately.
        # Return the dollar allocation; caller converts to shares.
        # Actually return raw dollars — scan_entries does qty=floor(allocation/price)
        return max(0, floor(slice_value))

    def _shares_for(self, entry_price: float, account_equity: float,
                    signal_strength: float = 1.0) -> int:
        """Convert get_position_size dollar allocation to share count."""
        if entry_price <= 0:
            return 0
        dollar_alloc = self.get_position_size(account_equity, signal_strength)
        return max(1, floor(dollar_alloc / entry_price))

    # ── Scalp capital in use ─────────────────────────────────────────────────

    def _scalp_capital_in_use(self, account_equity: float) -> float:
        """Return total notional value of open scalp positions."""
        total = 0.0
        for pos in self.positions:
            total += float(pos.get("entry_price", 0.0)) * float(pos.get("qty", 0))
        return total

    def _scalp_capital_ok(self, new_notional: float, account_equity: float) -> bool:
        """True if adding new_notional keeps total scalp notional ≤ 20% of equity."""
        max_notional = account_equity * SCALP_ALLOC
        in_use = self._scalp_capital_in_use(account_equity)
        return (in_use + new_notional) <= max_notional

    # ── Entries ───────────────────────────────────────────────────────────────

    def scan_entries(self, market_data: dict) -> list[dict]:
        """
        Scan the watchlist for ORB entry signals.

        Called by the main bot during the 9:45–11:00 AM entry window.
        Executes qualifying entries via broker.place_bracket_order() and
        appends them to self.positions.

        Args:
            market_data: {symbol: DataFrame} for pre-loaded bars, or {} to
                         trigger a fresh yfinance fetch per symbol.

        Returns:
            List of newly entered position dicts.
        """
        if not self._is_entry_window():
            return []

        if len(self.positions) >= self.max_positions:
            logger.debug(f"SCALP gate: already {len(self.positions)} position(s) — skipped.")
            return []

        equity = self.equity_fn()
        if equity <= 0:
            logger.warning("SCALP scan_entries: equity_fn() returned 0 — skipping.")
            return []

        entered = []
        open_symbols = {pos["symbol"] for pos in self.positions}

        for symbol in self.watchlist:
            if len(self.positions) + len(entered) >= self.max_positions:
                break
            if symbol in open_symbols:
                continue  # already in this name

            # Get intraday bars (avoid DataFrame truth-value ambiguity)
            _pre = market_data.get(symbol)
            if _pre is None or (hasattr(_pre, "empty") and _pre.empty):
                df = self._get_5min_bars(symbol)
            else:
                df = _pre
            if df is None or df.empty or len(df) < ORB_BARS + 2:
                continue

            orb = _compute_orb(df)
            if not orb.get("or_valid"):
                continue

            signal = _check_orb_signal(df, orb)
            if signal is None:
                continue

            entry_price = signal["entry_price"]
            qty = self._shares_for(entry_price, equity)
            if qty <= 0:
                continue

            new_notional = entry_price * qty
            if not self._scalp_capital_ok(new_notional, equity):
                logger.info(
                    f"SCALP capital cap: {symbol} notional ${new_notional:,.0f} "
                    f"would exceed 20% limit — skipping."
                )
                continue

            # Place bracket order (market entry + stop + take-profit)
            try:
                order = self.broker.place_bracket_order(
                    symbol,
                    qty,
                    side="buy",
                    stop_price=signal["stop_price"],
                    take_profit_price=signal["target_price"],
                )
            except Exception as e:
                logger.error(f"SCALP place_bracket_order({symbol}): {e}")
                continue

            if order is None:
                continue

            pos = {
                "symbol":       symbol,
                "qty":          qty,
                "entry_price":  entry_price,
                "stop_price":   signal["stop_price"],
                "target_price": signal["target_price"],
                "entry_date":   date.today().isoformat(),
                "entry_time":   _now_et().strftime("%H:%M"),
                "or_high":      signal["or_high"],
                "or_low":       signal["or_low"],
                "vol_ratio":    signal["vol_ratio"],
                "order_id":     order.get("id", ""),
                "layer":        "SCALP",
            }
            self.positions.append(pos)
            entered.append(pos)
            open_symbols.add(symbol)

            logger.info(
                f"SCALP ENTRY: {symbol} x{qty} @ {entry_price:.2f} | "
                f"stop={signal['stop_price']:.2f} target={signal['target_price']:.2f} | "
                f"vol_ratio={signal['vol_ratio']:.2f}x | OR={signal['or_low']:.2f}"
                f"–{signal['or_high']:.2f} | order={order.get('id')}"
            )

        if entered:
            _save_positions(self.positions)

        return entered

    # ── Exits ─────────────────────────────────────────────────────────────────

    def check_exits(self, positions: Optional[list] = None) -> list[dict]:
        """
        Check open scalp positions for:
          1. EOD hard close (3:50 PM ET) — ALWAYS closes with market order.
          2. Broker-confirmed fills (stop/target hit via bracket order).

        Args:
            positions: Unused (provided for interface symmetry with other
                       layers that receive external position lists).
                       ScalpLayer tracks its own positions internally.

        Returns:
            List of closed position dicts with pnl fields.
        """
        if not self.positions:
            return []

        closed    = []
        remaining = []
        is_eod    = self._is_eod_window()

        for pos in self.positions:
            symbol     = pos.get("symbol", "")
            entry_p    = float(pos.get("entry_price", 0.0))
            qty        = int(pos.get("qty", 0))
            stop_p     = float(pos.get("stop_price",   0.0))
            target_p   = float(pos.get("target_price", 0.0))
            entry_date = pos.get("entry_date", date.today().isoformat())

            # ── Stale position guard: never hold overnight ────────────────────
            try:
                pos_date = date.fromisoformat(entry_date[:10])
                if pos_date < date.today():
                    logger.error(
                        f"SCALP OVERNIGHT GUARD: {symbol} opened {entry_date} — "
                        f"forcing market close immediately (should never happen)."
                    )
                    exit_reason = "overnight_forced"
                    current_p = entry_p  # best-effort: use entry as fallback
                    try:
                        order = self.broker.place_order(symbol, qty, side="sell",
                                                        order_type="market")
                        if order:
                            current_p = float(order.get("filled_avg_price") or entry_p)
                    except Exception as e:
                        logger.error(f"SCALP overnight force-close {symbol}: {e}")
                    pnl = (current_p - entry_p) * qty
                    closed.append({**pos, "exit_price": current_p,
                                   "exit_reason": exit_reason,
                                   "pnl": round(pnl, 2)})
                    self._record_day_trade(symbol)
                    continue
            except Exception as e:
                # Exit-path guard: never silently swallow. A failure here can
                # leave a forced-close position unrecorded (lost P&L / day-trade)
                # or fall through to normal-exit logic with a stale state.
                logger.error(
                    f"SCALP overnight-guard failed for {symbol} "
                    f"(entry_date={entry_date}): {e}"
                )

            # ── EOD force-close ───────────────────────────────────────────────
            if is_eod:
                try:
                    order = self.broker.place_order(symbol, qty, side="sell",
                                                    order_type="market")
                    exit_p = float((order or {}).get("filled_avg_price") or entry_p)
                except Exception as e:
                    logger.error(f"SCALP EOD close {symbol}: {e}")
                    exit_p = entry_p

                pnl = (exit_p - entry_p) * qty
                pnl_pct = (exit_p - entry_p) / entry_p if entry_p > 0 else 0.0
                logger.warning(
                    f"SCALP EOD FORCE CLOSE: {symbol} x{qty} "
                    f"entry={entry_p:.2f} exit={exit_p:.2f} "
                    f"pnl=${pnl:+.2f} ({pnl_pct:+.2%})"
                )
                closed.append({**pos, "exit_price": exit_p,
                               "exit_reason": "eod_hard_close",
                               "pnl": round(pnl, 2),
                               "pnl_pct": round(pnl_pct, 4)})
                self._record_day_trade(symbol)
                continue

            # ── Check broker for stop/target fills ───────────────────────────
            # The bracket order handles stop and target at the broker level.
            # We detect a fill by checking whether the broker position is gone.
            broker_qty = 0
            try:
                raw = self.broker.get_positions()
                if isinstance(raw, list):
                    for bp in raw:
                        sym = bp.get("symbol") or (bp.get("instrument") or {}).get("symbol", "")
                        if sym == symbol:
                            broker_qty = abs(int(float(bp.get("qty", 0))))
                            break
                elif isinstance(raw, dict):
                    bp = raw.get(symbol)
                    if bp:
                        broker_qty = abs(int(float(bp.get("qty", 0))))
            except Exception as e:
                logger.debug(f"SCALP get_positions for {symbol}: {e}")
                remaining.append(pos)
                continue

            if broker_qty == 0:
                # Position is gone — filled by broker (stop or target)
                # Estimate fill price from last known data
                try:
                    df = self._get_5min_bars(symbol)
                    if df is not None and not df.empty:
                        last_close = float(df["Close"].iloc[-1])
                    else:
                        last_close = entry_p
                except Exception:
                    last_close = entry_p

                # Determine likely exit reason
                if last_close <= stop_p * 1.002:
                    exit_reason = "stop_hit"
                    exit_p = stop_p
                elif last_close >= target_p * 0.998:
                    exit_reason = "target_hit"
                    exit_p = target_p
                else:
                    exit_reason = "broker_filled"
                    exit_p = last_close

                pnl = (exit_p - entry_p) * qty
                pnl_pct = (exit_p - entry_p) / entry_p if entry_p > 0 else 0.0
                logger.info(
                    f"SCALP EXIT ({exit_reason}): {symbol} x{qty} "
                    f"entry={entry_p:.2f} exit={exit_p:.2f} "
                    f"pnl=${pnl:+.2f} ({pnl_pct:+.2%})"
                )
                closed.append({**pos, "exit_price": exit_p,
                               "exit_reason": exit_reason,
                               "pnl": round(pnl, 2),
                               "pnl_pct": round(pnl_pct, 4)})
                self._record_day_trade(symbol)
            else:
                remaining.append(pos)

        if len(remaining) != len(self.positions):
            self.positions = remaining
            _save_positions(self.positions)

        return closed

    # ── Status helpers ────────────────────────────────────────────────────────

    def get_status(self) -> dict:
        """Return a summary dict for logging / monitoring."""
        equity = self.equity_fn()
        return {
            "layer":           "SCALP",
            "open_positions":  len(self.positions),
            "max_positions":   self.max_positions,
            "capital_in_use":  round(self._scalp_capital_in_use(equity), 2),
            "capital_cap":     round(equity * SCALP_ALLOC, 2),
            "day_trade_count": self._day_trade_count(),
            "pdt_warn_level":  PDT_WARN_LEVEL,
            "positions":       [
                {
                    "symbol":       p.get("symbol"),
                    "qty":          p.get("qty"),
                    "entry_price":  p.get("entry_price"),
                    "stop_price":   p.get("stop_price"),
                    
                    "target_price": p.get("target_price"),
                    "entry_time":   p.get("entry_time"),
                }
                for p in self.positions
            ],
        }
