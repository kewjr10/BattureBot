"""
Automated Swing Trading Bot v2 — Charles Schwab
================================================
Strategy: High-conviction, confluence-based entries only.
- Market regime detection (trending vs. ranging via ADX)
- Minimum confluence score of 7/10 before any trade
- ATR-based stops (3-5%) and targets (6-10%, partial exit at 6%)
- Volume confirmation required (1.5x average)
- Hard 2:1 minimum risk/reward enforcement
- Earnings blackout (5 days before/after)
- No entries within 30 min of open/close

WARNING: Paper trade thoroughly before using real money.
"""

import os
import re
import sys
import csv
import math
import pandas as pd
import numpy as np
import requests
import json
import time
import functools
from concurrent.futures import ThreadPoolExecutor
import logging
import logging.handlers
from datetime import datetime, timedelta, date, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
import schedule
import yfinance as yf  # Fallback only — Schwab market data used when authenticated
from schwab_auth import SchwabTokenManager
import contrarian_monitor
import execution_score
from hold_classifier import is_hold_candidate
import trade_decider
from trade_decider import structural_filter
try:
    from trade_decider import evaluate_entry as _evaluate_entry
    _EVALUATE_ENTRY_AVAILABLE = True
except ImportError:
    _evaluate_entry = None
    _EVALUATE_ENTRY_AVAILABLE = False

try:
    import concentration_guard as _concentration_guard
    _CONCENTRATION_GUARD_AVAILABLE = True
except ImportError:
    _concentration_guard = None
    _CONCENTRATION_GUARD_AVAILABLE = False

try:
    from reddit_scanner import fetch_reddit_signals as _fetch_reddit_signals
    _REDDIT_SCANNER_AVAILABLE = True
except ImportError:
    _fetch_reddit_signals = None
    _REDDIT_SCANNER_AVAILABLE = False

import config
import macro_sentinel
import morning_scan
import notifier
import broker
import margin_ledger

_POSITION_MONITOR_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "agents",
    "agent_position_monitor_log.md",
)
_NIGHT_QUEUE_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "agents",
    "agent_night_queue.md",
)


def _log_position_monitor_warning(message: str) -> None:
    """Append a timestamped warning line to agents/agent_position_monitor_log.md.

    Used to record BP-encumbrance rejections so the position-monitor agent
    can review skipped orders out of band.
    """
    try:
        os.makedirs(os.path.dirname(_POSITION_MONITOR_LOG), exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(_POSITION_MONITOR_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"- {ts} [BP_ENCUMBRANCE] {message}\n")
    except Exception:
        # Logging must never break the trade loop.
        pass


def _log_night_queue_pending_review(tag: str, message: str) -> None:
    """Append a PENDING_REVIEW entry to agents/agent_night_queue.md.

    Used by the short-entry guards (Fix 1 buying-power, Fix 2 short-book
    concentration) to record blocked entries so the off-peak research queue
    can adjudicate them out of band.
    """
    try:
        os.makedirs(os.path.dirname(_NIGHT_QUEUE_LOG), exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(_NIGHT_QUEUE_LOG, "a", encoding="utf-8") as fh:
            fh.write(
                f"\n- PENDING_REVIEW [{ts}] [{tag}] {message}\n"
            )
    except Exception:
        # Logging must never break the trade loop.
        pass


def _alert_entry_blocked_concentration(
    symbol: str, score: float, reason: str, threshold: float
) -> None:
    """Surface a CONCENTRATION_REJECT on a high-conviction signal to alerts.log.

    When the concentration guard blocks a signal whose confluence score is at or
    above the entry threshold, broadcast a WARNING-level alert (tag
    ``ENTRY_BLOCKED_CONCENTRATION``) so Dispatch sees the block immediately
    rather than discovering it days later (2026-06-10 JPM: scored 10.0 yet sat
    blocked for two days with no alert). No-op for sub-threshold scores so the
    channel only carries blocks that were genuinely tradeable on score.
    """
    try:
        if float(score) < float(threshold):
            return
        notifier.send_alert(
            f"ENTRY_BLOCKED_CONCENTRATION: {symbol} score={float(score):.1f} "
            f"blocked — {reason}",
            "WARNING",
        )
    except Exception:
        # Alerting must never break the trade loop.
        pass
# ── Broker selection ──────────────────────────────────────────────────────────
# Controlled by config.BROKER_MODE.  Options:
#   "BACKTEST"     → SimBroker       (in-memory, no network — for backtests only)
#   "PAPER"        → AlpacaBroker   (Alpaca paper endpoint — current default)
#   "SCHWAB_PAPER" → SchwabBroker(practice=True)  (Schwab paperMoney)
#   "LIVE"         → SchwabBroker(practice=False) (Schwab live — REAL MONEY)
#
# To switch to Schwab paperMoney:
#   1. Add BROKER_MODE = "SCHWAB_PAPER" to config.py
#   2. Add SCHWAB_PAPER_ACCOUNT_HASH = "<hash>" to config.py
#   3. Run: python schwab_connection_test.py   ← verifies all checks pass
#   See: agents/human_action_required.md item 16 for complete setup steps.
_BROKER_MODE = getattr(config, "BROKER_MODE", "PAPER")

from options_broker import AlpacaOptionsBroker
from moonshot_layer import MoonshotLayer
from wheel_layer import WheelLayer
from forex_layer import ForexLayer
from futures_layer import FuturesLayer
from scalp_layer import ScalpLayer

# ─────────────────────────────────────────────
# Logging
# ─────────────────────────────────────────────
_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trading_bot_v2.log")
# Force root logger configuration regardless of prior basicConfig calls from imported modules
_root_logger = logging.getLogger()
_root_logger.setLevel(logging.INFO)
_log_fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
_fh = logging.handlers.RotatingFileHandler(
    _LOG_PATH, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
)
_fh.setFormatter(_log_fmt)
_sh = logging.StreamHandler()
_sh.setFormatter(_log_fmt)
# Remove any handlers added by imported modules before we got here
_root_logger.handlers.clear()
_root_logger.addHandler(_fh)
# Reconfigure stdout to UTF-8 so box-drawing chars don't crash cp1252 console
import sys as _sys
if hasattr(_sys.stdout, "reconfigure"):
    try:
        _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
_root_logger.addHandler(_sh)
logger = logging.getLogger(__name__)

# Rotate alerts.log on startup if oversized (10 MB, 5 backups)
_ALERTS_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "alerts.log")
try:
    if os.path.exists(_ALERTS_LOG_PATH) and os.path.getsize(_ALERTS_LOG_PATH) > 10 * 1024 * 1024:
        for i in range(4, 0, -1):
            src = f"{_ALERTS_LOG_PATH}.{i}"
            dst = f"{_ALERTS_LOG_PATH}.{i + 1}"
            if os.path.exists(src):
                if os.path.exists(dst):
                    os.remove(dst)
                os.rename(src, dst)
        os.rename(_ALERTS_LOG_PATH, f"{_ALERTS_LOG_PATH}.1")
except OSError:
    pass

# ─────────────────────────────────────────────
# Poison-pill halt: operator drops data/HALT to stop the bot cleanly.
# Checked first thing each scheduler cycle, before any trading logic runs,
# so the bot exits at a safe point without needing a kill signal.
# ─────────────────────────────────────────────
HALT_FILE = Path("data/HALT")


def _halt_requested() -> bool:
    """True if the operator placed a poison-pill HALT file (data/HALT)."""
    return HALT_FILE.exists()

# ─────────────────────────────────────────────
# Validated backtester config (v2.1)
# ─────────────────────────────────────────────
ATR_MULT_STOP     = 2.0
ATR_MULT_VOLATILE = 3.5
MAX_ATR_PCT       = 0.04    # skip entry when ATR > 4% of price (raised from 2.5% — post-catalyst vol)
SWING_STOP_ATR_MULT = 1.5   # SWING hard stop = 1.5*ATR (validated OOS PF); named so the stop-floor guard reuses it
MIN_STOP_PCT      = 0.005   # protective-stop floor: never place a stop tighter than 0.5% of price (2026-06-10 $0.00/$0.02 stop autopsy)
BREAKEVEN_ARM_PCT = 0.02    # Rule-1 break-even floor only ARMS once the position has gained >= 2% (a real cushion).
                            # Without this, highest_close > entry by a single tick (e.g. a scale-in fill $0.03 above
                            # entry) clamped the stop from a healthy 1.5*ATR (~5%) up to entry, and the next tick
                            # down filled it at break-even — the DAL 2026-06-11 break_even_stop_fill churn. Matches the
                            # +2% gate the monitor's explicit break-even trail already uses (see monitor_positions).
MIN_SCORE_TREND   = 7.80   # walk-forward OOS-validated entry threshold (was 7.5; CLAUDE.md source of truth)
PARTIAL_TARGET    = 0.06
FULL_TARGET       = 0.12
# FUTURES layer (leveraged-ETF proxies) entry kill-switch. Live performance
# was 0% win rate / -$127 expectancy per trade — a persistent daily drag.
# Gates the ENTRY path only; check_exits() always runs so any open futures
# position (e.g. SSO) winds down cleanly on its own stop/target. BLEED_STOP 2026-06-15.
FUTURES_LAYER_ENABLED = False
# Startup-only fallback stop distance, used by _hydrate_open_positions when a
# restarted position has NO resting GTC stop leg at the broker to read. Set to
# the widest stop the calculator's MIN_RR (2.0) tolerates against FULL_TARGET
# (0.12 / 2.0 = 0.06): wide enough not to phantom-stop a hydrated position on
# the first close, and never $0 (a $0 stop makes a short's effective-stop check
# fire immediately). The live resting stop is always preferred over this.
_HYDRATE_FALLBACK_STOP_PCT = FULL_TARGET / 2.0
TIME_STOP_DAYS    = 15   # aligned to backtester SWING_TIME_STOP=15 (validated; was 30)
HIGH_BETA_SYMBOLS = {"NVDA"}
MIN_PRICE         = 5.0     # defensive: reject penny / sub-$5 entries (aligns with morning_scan)

# Single-position concentration cap, as a fraction of account equity. Any
# position above this notional must be hedged (1 put / 100 sh), and hedged
# positions trade only in 100-share lots. MIN_LOT_SHARES is therefore the
# smallest tradeable unit for a capped/hedged name — if one lot already busts
# the cap at the current price (e.g. SPY/QQQ at index prices on a ~$100K
# account), the name is unpriceable and must be rejected up front rather than
# sized, hedged, and orphaned (2026-06-04 SPY put orphan). Source of truth for
# the cap used by sizing, the pre-sizing entry filter, and the concentration
# guard. Keep these as the only place the cap/lot are defined.
CONCENTRATION_CAP_PCT = 0.20
MIN_LOT_SHARES        = 100

# Sector concentration cap — max fraction of portfolio in any single GICS sector.
# OOS backtest (2014-2026): 20% cap improves Sharpe +31% vs uncapped (0.455 vs 0.348).
# Parameter is robust: flat sensitivity 15-20% (no cliff). BAC/GS/JPM correlation
# 0.80-0.88 static, spikes to 0.87-0.94 in banking shocks — not three independent bets.
# Applied to SWING entries only; ETFs (SSO/QQQ/IWM) and coordinator-gated positions
# (XOVR) are exempt. WATCHLIST_AUDIT_2026-06-15.
SECTOR_CAP_PCT = 0.20

# GICS sector map for the live watchlist. Only symbols that appear in the watchlist
# need entries here — the cap skips symbols not found in the map (fail-open to avoid
# blocking entries for newly-added symbols). ETFs are mapped to their own pseudo-sector
# so they don't collide with equity sector caps.
_LIVE_SECTOR_MAP: Dict[str, str] = {
    # Financials
    "JPM": "Financials", "GS": "Financials", "BAC": "Financials",
    "XLF": "Financials",
    # Information Technology
    "AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology",
    "AMD": "Technology", "AVGO": "Technology", "MU": "Technology",
    "ADSK": "Technology", "DELL": "Technology", "HPE": "Technology",
    "SMCI": "Technology", "MRVL": "Technology", "CRDO": "Technology",
    "GLW": "Technology", "ORCL": "Technology", "CIEN": "Technology",
    "SMH": "Technology", "DDOG": "Technology", "SNOW": "Technology",
    "LDOS": "Technology",
    # Communication Services
    "GOOGL": "Communication Services", "META": "Communication Services",
    "PLTR": "Communication Services",
    # Consumer Discretionary
    "AMZN": "Consumer Disc", "HD": "Consumer Disc", "NKE": "Consumer Disc",
    "SBUX": "Consumer Disc", "CCL": "Consumer Disc", "DAL": "Consumer Disc",
    "UAL": "Consumer Disc", "LUV": "Consumer Disc", "FDX": "Consumer Disc",
    "CSGP": "Consumer Disc", "IPAR": "Consumer Disc", "COTY": "Consumer Disc",
    "VSXY": "Consumer Disc", "TMHC": "Consumer Disc",
    # Consumer Staples
    "KO": "Consumer Staples", "PG": "Consumer Staples", "WMT": "Consumer Staples",
    "COST": "Consumer Staples", "CL": "Consumer Staples",
    # Health Care
    "UNH": "Health Care", "LLY": "Health Care", "XLV": "Health Care",
    # Energy
    "XOM": "Energy", "CVX": "Energy", "XLE": "Energy", "USO": "Energy",
    "MPC": "Energy", "VLO": "Energy", "PSX": "Energy", "FSLR": "Energy",
    "CVE": "Energy", "CNQ": "Energy", "BTE": "Energy", "OBE": "Energy",
    # Industrials / Defense
    "RTX": "Industrials", "NOC": "Industrials", "LHX": "Industrials",
    "KTOS": "Industrials", "AVAV": "Industrials", "RCAT": "Industrials",
    "AXON": "Industrials", "TDG": "Industrials", "PWR": "Industrials",
    "GEV": "Industrials",
    # Materials
    "ECL": "Materials", "IFF": "Materials",
    # Real Estate
    "EQIX": "Real Estate",
    # Utilities
    "NEE": "Utilities", "CEG": "Utilities",
    # ETFs — own pseudo-sectors, exempt from equity sector cap
    "QQQ": "ETF-Tech", "IWM": "ETF-Small", "SSO": "ETF-Levered",
    "EUAD": "ETF-Defense", "SHLD": "ETF-Defense", "JEDI": "ETF-Defense",
    "XAR": "ETF-Defense",
    # Special / coordinator-gated — exempt
    "XOVR": "EXEMPT",
}

# Dollar-based minimum lot for UNHEDGED entries. The 100-share MIN_LOT_SHARES
# above is the smallest tradeable unit only for HEDGED positions, because one
# protective put hedges exactly 100 shares — it is an option-contract
# constraint, not a sizing floor. For un-hedged names that constraint does not
# apply, so forcing a 100-share lot needlessly blocked high-priced tickers:
# JPM (~$310) needs $31K for 100 shares, which busts the 20% cap on a ~$93K
# account, so JPM scored 10.0 yet sat blocked for two days (2026-06-10 autopsy).
# Un-hedged entries instead size off a DOLLAR floor — the initial lot is worth
# at least max(MIN_LOT_VALUE_PCT * equity, MIN_LOT_VALUE_USD) at the current
# price — and are still capped at CONCENTRATION_CAP_PCT of equity. This keeps
# risk-based sizing in control while letting high-priced names enter small.
MIN_LOT_VALUE_PCT     = 0.01      # min un-hedged lot value = 1% of equity ...
MIN_LOT_VALUE_USD     = 2_000.0   # ... or $2,000, whichever is greater

# Churn circuit-breaker: a SWING position should never be entered and flattened
# repeatedly on the same symbol. The 300s cooldown caps re-entry at ~12/hr; this
# is the harder backstop. If a symbol is entered CHURN_MAX_ENTRIES times within
# CHURN_WINDOW_SEC, an exit source is flattening it as fast as we open it (a
# stale in-memory bot instance, a duplicate process, or a future exit-logic
# regression). The breaker suppresses further entries on that symbol until the
# rolling window clears. It is read-only on the order side — it only blocks NEW
# entries; it never places or cancels broker orders.
CHURN_WINDOW_SEC  = 3600   # rolling look-back for the per-symbol entry counter
CHURN_MAX_ENTRIES = 3      # entries within the window before re-entry is blocked

# ── EXIT REMEDIATION FLAGS (EXIT_REMEDIATION_2026-06-15) ──────────────────────
#
# BREAKEVEN_STOP_TRIGGER: reuses the existing BREAKEVEN_ARM_PCT constant (defined
#   above at 0.02). No duplicate mechanism — this alias makes the threshold
#   explicitly configurable through the parameter name used in the operator directive.
#   The live break-even logic in monitor_positions and _apply_trailing_stops already
#   gates on BREAKEVEN_ARM_PCT; changing that value is the lever. Default = 0.02 (2%).
BREAKEVEN_STOP_TRIGGER   = BREAKEVEN_ARM_PCT   # alias; source of truth is BREAKEVEN_ARM_PCT

# SAME_DAY_EXIT_IF_BELOW_PCT: if True, monitor_positions will exit any same-day
#   long position that is still more than PCT below entry price at or after 15:30 ET.
#   Mechanism: cuts losers early on the day they enter to avoid holding overnight
#   a position that never found footing.
#   Default = False (OFF). Walk-forward backtest required before enabling live.
#   Not computable on daily bars with re-entry — see EXIT_REMEDIATION_2026-06-15.
SAME_DAY_EXIT_IF_BELOW   = False    # master gate — default OFF
SAME_DAY_EXIT_IF_BELOW_PCT = 0.03  # exit trigger: position is >= PCT below entry (0.03 = 3%)
SAME_DAY_EXIT_CUTOFF_HOUR  = 15    # ET hour at which the check fires (15 = 3 PM)
SAME_DAY_EXIT_CUTOFF_MIN   = 30    # ET minute at which the check fires (30 = :30)

# INTRADAY TRAILING STOP (TRAILING_STOP_IMPL_2026-06-15):
#   Operator-authorized live default ON at 1.0% per dispatch directive (2026-06-15).
#   Live-replay analysis (69 closed trades) shows 1% trail would have improved
#   total P&L by +$1,241 vs actual -$1,839 (delta +$1,241, primarily by limiting
#   GS: -$678->-$87, LUV: -$455->-$212, DAL: -$645->-$238 on reverter exits).
#   Tighter trails (0.8-1.2%) all improve the reverters; 1.0% chosen as authorized.
#   WARNING: Activation=0.0 + tight trail on Stooq daily bars tests as no-op
#   (daily close rarely 1% from open) — this is an INTRADAY mechanism; daily WF
#   is a floor bound only, not the decision input. Re-enable with TRAILING_STOP_PCT
#   to tune. Exit by re-entry allowed when trail fires and churn breaker permits.
#   The live graduated trailing stop in monitor_positions (12%/8%/5% tiers) is the
#   validated EOD trailing mechanism and remains active regardless of this flag.
INTRADAY_TRAIL_ENABLED        = True    # master gate — ON per operator authorization
TRAILING_STOP_PCT             = 0.01   # primary API: trail width 1.0% from intraday peak
INTRADAY_TRAIL_PCT            = TRAILING_STOP_PCT  # alias kept for backward compat
INTRADAY_TRAIL_ACTIVATION_PCT = 0.00   # activate from first tick in favor (0.0 = immediately)

# INTRADAY POSITION PEAKS persistence
#   peak_price per open position; persisted to disk so restarts survive the day.
_POSITION_PEAKS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "position_peaks.json"
)

# SAME-DAY PROFIT LOCK (15:30 ET gate)
#   At/after 15:30, if a same-day long is >0.5% in profit and the trail hasn't
#   fired, exit at market to lock the gain. Flat/negative positions are NOT
#   force-sold at 15:30 -- they continue under normal stop logic.
SAME_DAY_PROFIT_LOCK_ENABLED  = True   # on per operator authorization
SAME_DAY_PROFIT_LOCK_MIN_GAIN = 0.005  # 0.5% minimum gain to trigger lock
SAME_DAY_PROFIT_LOCK_HOUR     = 15     # ET hour
SAME_DAY_PROFIT_LOCK_MIN      = 30     # ET minute

# OVERNIGHT HOLD GATE
#   Only hold past close (and consider overnight hedge) if position is up >3%
#   AND setup justifies multi-day continuation. Otherwise exit before close
#   and re-enter next session if setup resets.
OVERNIGHT_HOLD_ENABLED        = True
OVERNIGHT_HOLD_MIN_GAIN_PCT   = 0.03   # 3% minimum to hold overnight

# ─────────────────────────────────────────────
# Data Classes
# ─────────────────────────────────────────────
@dataclass
class TradeSignal:
    symbol: str
    action: str                  # 'BUY' or 'SELL'
    entry_price: float
    stop_loss: float
    take_profit_partial: float   # PARTIAL_TARGET — exit half here
    take_profit_full: float      # FULL_TARGET — exit remainder
    position_size: int
    confluence_score: float      # 0–11 (includes 63-day ROC component)
    regime: str                  # 'TRENDING' or 'RANGING'
    signals_triggered: List[str] = field(default_factory=list)
    atr: float = 0.0
    risk_reward: float = 0.0
    half_shares: int = 0
    realized_vol: float = 0.0    # 21-day annualized realized volatility
    risk_adj_score: float = 0.0  # confluence_score / realized_vol (used for ranking)
    scale_in_done: bool = False  # True when topping up an existing untracked broker position


@dataclass
class Position:
    symbol: str
    action: str
    entry_price: float
    stop_loss: float
    take_profit_partial: float
    take_profit_full: float
    position_size: int
    partial_exited: bool = False
    scale_in_done: bool = False
    half_shares: int = 0
    entry_time: datetime = field(default_factory=datetime.now)
    signals_at_entry: dict = field(default_factory=dict)
    macro_state_at_entry: dict = field(default_factory=dict)
    score: float = 0.0
    highest_close: float = 0.0   # for graduated trailing stop (Change 3)
    fill_status: str = "open"    # "pending_fill" until Alpaca confirms fill; "open" thereafter
    order_id: str = ""           # Alpaca order ID used by _check_fills() to match fill events
    stop_order_id: str = ""      # Alpaca order ID of the active GTC stop leg (Fix 1)
    tp_order_id: str = ""        # Alpaca order ID of the active GTC take-profit leg (compliance scan)
    concentration_exempt: bool = False  # one-time position-instance bypass of the concentration-cap reject
    peak_price: float = 0.0      # intraday high-water mark for INTRADAY_TRAIL (TRAILING_STOP_IMPL_2026-06-15)
    trail_stop_reentry: bool = False  # True when this position exited via trailing_stop (re-entry allowed)


# ─────────────────────────────────────────────
# Position peaks persistence (intraday trail HWM)
# ─────────────────────────────────────────────
def _load_position_peaks() -> dict:
    """Load {symbol: peak_price} from data/position_peaks.json. Returns {} on missing/corrupt file."""
    try:
        if os.path.exists(_POSITION_PEAKS_PATH):
            with open(_POSITION_PEAKS_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}
    except Exception as e:
        logger.debug(f"_load_position_peaks: read/parse failed (non-fatal): {e}")
    return {}


def _save_position_peaks(peaks: dict) -> None:
    """Write {symbol: peak_price} to data/position_peaks.json atomically. Never raises."""
    try:
        os.makedirs(os.path.dirname(_POSITION_PEAKS_PATH), exist_ok=True)
        tmp = _POSITION_PEAKS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(peaks, fh)
        os.replace(tmp, _POSITION_PEAKS_PATH)
    except Exception as _e:
        logger.warning(f"_save_position_peaks failed (non-fatal): {_e}")


# ─────────────────────────────────────────────
# Trade log
# ─────────────────────────────────────────────
_TRADE_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "trade_log.jsonl")

# ─────────────────────────────────────────────
# Position-instance concentration exemptions
# ─────────────────────────────────────────────
# A ONE-TIME, per-position override (not a ticker- or config-level rule): a held
# position whose symbol is present here bypasses the post-sizing
# CONCENTRATION_REJECT guard for the life of THAT position instance. Persisted
# under data/ (runtime state, gitignored) so it survives restarts; the entry is
# removed by _revoke_concentration_exempt when the position exits (see
# _close_position), so the flag exits with the position. A future entry of the
# same symbol is subject to normal concentration rules once the prior instance
# has exited. Shape: { "<SYMBOL>": { "concentration_exempt": true, ... } }.
_CONCENTRATION_EXEMPT_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "concentration_exempt_positions.json"
)


def _load_concentration_exempt_positions() -> dict:
    """Return the position-instance exemption map (uppercase symbol -> entry).

    Missing/corrupt file -> empty dict (no exemptions). Never raises.
    """
    try:
        with open(_CONCENTRATION_EXEMPT_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _position_concentration_exempt(symbol: str) -> bool:
    """True when *symbol* has an active position-instance concentration
    exemption. Case-insensitive; safe on a missing/empty symbol. Presence of
    the symbol grants the exemption unless its ``concentration_exempt`` value is
    explicitly falsy.
    """
    if not symbol:
        return False
    entry = _load_concentration_exempt_positions().get(str(symbol).upper())
    return bool(entry) and bool(entry.get("concentration_exempt", True))


def _revoke_concentration_exempt(symbol: str) -> None:
    """Drop *symbol*'s position-instance exemption (called when its position
    exits, so the flag exits with the position). Best-effort; never raises.
    """
    if not symbol:
        return
    key = str(symbol).upper()
    try:
        data = _load_concentration_exempt_positions()
        if key in data:
            data.pop(key, None)
            os.makedirs(os.path.dirname(_CONCENTRATION_EXEMPT_FILE), exist_ok=True)
            with open(_CONCENTRATION_EXEMPT_FILE, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            logger.info(
                f"CONCENTRATION_EXEMPT: cleared {key} position-instance exemption "
                f"on exit — future {key} entries follow normal concentration rules."
            )
    except Exception:
        # Persistence must never break the exit path.
        pass

# ─────────────────────────────────────────────
# Stop-trail / autopsy log paths (ASCII-only)
# ─────────────────────────────────────────────
_LOGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
_STOP_TRAIL_LOG_PATH = os.path.join(_LOGS_DIR, "stop_trail_log.csv")
_STOP_AUTOPSY_LOG_PATH = os.path.join(_LOGS_DIR, "stop_autopsy_log.csv")
_STOP_CALIBRATION_REPORT_PATH = os.path.join(_LOGS_DIR, "stop_calibration_report.txt")

_STOP_TRAIL_HEADER = [
    "timestamp", "symbol", "side", "entry_price", "current_price",
    "unrealized_pct", "current_stop", "distance_to_stop_pct",
    "distance_to_stop_atr", "high_water_mark", "pullback_from_hwm_pct",
    "live_score", "multiplier_used", "conviction_state",
]


# Alpaca equity round-trip fee rates (defaults; update if Alpaca posts
# new numbers). Used by _break_even_price() to set the hard stop floor
# on previously-profitable trades. Fee model: commission=$0, FINRA TAF
# and SEC Section 31 fee both charged on the exit leg only.
_FINRA_TAF_PER_SHARE = 0.000119
_FINRA_TAF_MAX = 5.95
_SEC_FEE_PER_DOLLAR = 0.0000278  # ~$27.80 per million of principal


def _break_even_price(
    entry_price: float, qty: int, side: str
) -> Tuple[float, float]:
    """
    Return (break_even_price, fee_per_share) for an Alpaca equity round-trip.
    All fees are modeled on the exit leg; SEC fee uses entry_price as a
    principal proxy (close enough at break-even).

      Long:  break_even = entry + fee_per_share  (must rise above entry by fees)
      Short: break_even = entry - fee_per_share  (must fall below entry by fees)
    """
    if qty <= 0 or entry_price <= 0:
        return entry_price, 0.0
    finra = min(qty * _FINRA_TAF_PER_SHARE, _FINRA_TAF_MAX)
    sec = entry_price * qty * _SEC_FEE_PER_DOLLAR
    fee_per_share = (finra + sec) / qty
    if side == "long":
        return entry_price + fee_per_share, fee_per_share
    return entry_price - fee_per_share, fee_per_share


def _live_trail_multiplier(unrealized_pct: float) -> float:
    """ATR multiplier for the HWM-anchored trailing stop.

    The live scorer no longer drives exits — matching the backtester
    (Sharpe 2.99), a held SWING position exits ONLY on
    STOP / TARGET / DEADMONEY / TIME. This helper just sizes the trail:
    2.0x ATR once the trade is in profit (give a winner room), 1.5x while
    still flat (cut a stagnant trade tighter).
    """
    return 2.0 if unrealized_pct > 0.01 else 1.5


_STOP_AUTOPSY_HEADER = [
    "timestamp", "symbol", "entry_price", "exit_price", "exit_type",
    "entry_to_exit_pct", "high_water_mark_pct", "gave_back_pct",
    "stop_tightness_verdict",
]


def log_trade(trade_data: dict) -> None:
    """Append one completed trade as a JSON line to trade_log.jsonl."""
    os.makedirs(os.path.dirname(_TRADE_LOG_PATH), exist_ok=True)
    try:
        with open(_TRADE_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(trade_data, default=str) + "\n")
    except Exception as e:
        logger.error(f"log_trade write failed: {e}")


def update_trade_log_fill(order_id: str, fill_price: float) -> bool:
    """Update the trade_log.jsonl entry for ``order_id`` on fill confirmation.

    Scans all lines in the file for the first entry whose ``order_id`` matches,
    then rewrites that entry in-place (full file rewrite) with:
      - ``fill_status``    → ``"filled"``
      - ``fill_price``     → the confirmed filled average price
      - ``fill_timestamp`` → UTC ISO-8601 string at the moment of confirmation

    Returns True if an entry was found and updated, False otherwise.
    Called from ``_check_fills`` (C-TRADELOG-FILL-001).
    """
    if not order_id or not os.path.exists(_TRADE_LOG_PATH):
        return False
    try:
        with open(_TRADE_LOG_PATH, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
        updated = False
        new_lines: list[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                new_lines.append(line)
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError:
                new_lines.append(line)
                continue
            if not updated and record.get("order_id") == order_id and record.get("fill_status") == "pending_fill":
                record["fill_status"] = "filled"
                record["fill_price"] = fill_price
                record["fill_timestamp"] = datetime.now(timezone.utc).isoformat()
                new_lines.append(json.dumps(record, default=str) + "\n")
                updated = True
            else:
                new_lines.append(line)
        if updated:
            tmp_path = _TRADE_LOG_PATH + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as fh:
                fh.writelines(new_lines)
            os.replace(tmp_path, _TRADE_LOG_PATH)
        return updated
    except Exception as e:
        logger.error(f"update_trade_log_fill({order_id[:8]}): {e}")
        return False


# ─────────────────────────────────────────────
# Exit / hedge signal handoff (Fix 4 — post-2026-05-29 JPM unwind)
# ─────────────────────────────────────────────
# data/pending_exits.json is the durable handoff format consumed by
# execute_pending_exits.ps1, which runs every 5 minutes during market hours.
# Schema:
#   [
#     {
#       "action":    "EXIT" | "HEDGE",
#       "symbol":    "JPM",
#       "reason":    "SIGNAL_EXIT",
#       "qty":       476,        // 0 means "close whatever is open"
#       "timestamp": "..."
#     }
#   ]
# The list semantics let multiple signals queue without races; the executor
# de-dupes by (symbol, action) and clears entries it has terminally processed.
_PENDING_EXITS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "data",
    "pending_exits.json",
)

# ─────────────────────────────────────────────
# Active hedges sidecar (Fix B — post-2026-05-29 DDOG stranded put)
# ─────────────────────────────────────────────
# data/active_hedges.json is the source-of-truth tracker for every
# protective option leg placed by _place_hedge(). Keyed by underlying
# symbol so the unwind path on an equity close can find every contract
# by underlying — not by positional lookup or in-memory state.
# Schema:
#   {
#     "DDOG": {
#       "symbol":    "DDOG260918P00070000",   # OCC contract
#       "qty":       2,                       # contracts long
#       "opened_at": "2026-05-29T10:03:44-04:00",
#       "reason":    "concentration_guard"
#     }
#   }
# Multiple contracts on the same underlying accumulate by qty; if a
# different OCC contract is placed against an underlying that already has
# an entry, the latest contract overwrites and qty is summed only when the
# OCC symbol matches (different strikes/expiries are tracked separately by
# clobbering the prior — the release path walks the broker too).
_ACTIVE_HEDGES_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "data",
    "active_hedges.json",
)

_EXIT_LOG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "data",
    "exit_log.jsonl",
)

# OCC option symbol pattern — moved up from the file footer so module-level
# helpers (signal_exit Fix D direct-close path) can use it before the
# SwingTradingBot class is defined.
_OCC_PREFIX_RE = re.compile(r"^([A-Z]{1,5})\d{6}[CP]\d+$")


def _read_active_hedges() -> dict:
    """Return the active_hedges.json contents as a dict, or empty dict on
    any error (missing file, malformed JSON, non-dict root). Never raises."""
    if not os.path.exists(_ACTIVE_HEDGES_PATH):
        return {}
    try:
        with open(_ACTIVE_HEDGES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
        logger.warning(
            f"_read_active_hedges: root is not a dict (type={type(data).__name__}); "
            f"ignoring file contents."
        )
    except Exception as e:
        logger.warning(f"_read_active_hedges: read failed: {e}")
    return {}


def _write_active_hedges(data: dict) -> bool:
    """Atomically write the active_hedges.json mapping. Returns True on
    success, False on any error. Never raises.

    Uses tmp+fsync+replace to prevent truncated files on process kill.
    """
    try:
        os.makedirs(os.path.dirname(_ACTIVE_HEDGES_PATH), exist_ok=True)
        tmp_path = _ACTIVE_HEDGES_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, _ACTIVE_HEDGES_PATH)
        return True
    except Exception as e:
        logger.error(f"_write_active_hedges: write failed: {e}")
        return False


def record_hedge(
    underlying: str,
    occ_symbol: str,
    qty: int,
    reason: str = "concentration_guard",
) -> bool:
    """Record a freshly placed hedge in ``data/active_hedges.json``.

    Called from ``SwingTradingBot._place_hedge`` immediately after a
    successful broker submission. Keyed by the underlying ticker so the
    release path can find every contract for that symbol in a single
    O(1) lookup — not by positional iteration of broker positions.

    If an entry already exists for the same underlying AND the same OCC
    symbol, qty is summed (two separate buys of the same contract). If the
    OCC differs (e.g. a different strike or expiry), the new entry
    overwrites — the release path walks the broker for any orphan.

    Returns True on success, False on any error. Never raises.
    """
    if not underlying or not occ_symbol or qty <= 0:
        return False
    underlying = underlying.upper()
    occ_symbol = occ_symbol.upper()
    data = _read_active_hedges()
    existing = data.get(underlying)
    if isinstance(existing, dict) and existing.get("symbol", "").upper() == occ_symbol:
        try:
            new_qty = int(existing.get("qty", 0)) + int(qty)
        except Exception:
            new_qty = int(qty)
        data[underlying] = {
            "symbol":    occ_symbol,
            "qty":       new_qty,
            "opened_at": existing.get("opened_at", datetime.now().astimezone().isoformat()),
            "reason":    reason or existing.get("reason", "concentration_guard"),
            "standalone": bool(existing.get("standalone", False)),
        }
    else:
        data[underlying] = {
            "symbol":    occ_symbol,
            "qty":       int(qty),
            "opened_at": datetime.now().astimezone().isoformat(),
            "reason":    reason or "concentration_guard",
            "standalone": False,
        }
    ok = _write_active_hedges(data)
    if ok:
        logger.info(
            f"record_hedge: tracked {qty}x {occ_symbol} for underlying "
            f"{underlying} (reason={reason})"
        )
    return ok


def release_hedge_record(underlying: str) -> bool:
    """Remove the active_hedges.json entry for ``underlying``.

    Called from ``SwingTradingBot._release_hedges_for_underlying`` once
    every broker contract for the underlying has been queued for close.
    Returns True on success, False on any error. Never raises.
    """
    if not underlying:
        return False
    underlying = underlying.upper()
    data = _read_active_hedges()
    if underlying not in data:
        return True  # Nothing to release — idempotent success.
    try:
        del data[underlying]
    except Exception as e:
        logger.warning(f"release_hedge_record: delete failed for {underlying}: {e}")
        return False
    ok = _write_active_hedges(data)
    if ok:
        logger.info(f"release_hedge_record: cleared {underlying}")
    return ok


# ─────────────────────────────────────────────
# Hedge lifecycle on equity exit (coordinator rule, 2026-06-10)
# ─────────────────────────────────────────────
# When an equity position closes, its protective put is dispositioned by the
# exit reason:
#   * STOP / SIGNAL-REVERSAL / MACRO-VETO exits  -> RETAIN the put. The
#     underlying went the wrong direction; the put was right and becomes the
#     standalone directional trade (promoted in active_hedges.json).
#   * TAKE-PROFIT / LIMIT / MAX-HOLD exits        -> CLOSE the put alongside
#     the equity (existing behaviour; thesis complete).
#
# The classifier recognises BOTH the forward-looking canonical names in the
# coordinator spec AND the literals the live bot actually emits today
# (stop_loss, grad_trail_stop, full_tp, time_stop, ...). Mapping only the
# canonical names would make the feature dead-on-arrival in production, since
# the monitor loop never emits them.

# Exits where the underlying went the wrong way → the put is now the trade.
_RETAIN_EXIT_REASONS = frozenset({
    # canonical (spec)
    "stop_fill", "trailing_stop", "signal_below_threshold",
    "macro_veto_close", "break_even_stop_fill", "stop_fill_reconciled",
    # live literals emitted by monitor_positions / _reconcile_stop_fills
    "stop_loss", "grad_trail_stop", "hold_spy_bear",
})
# Reason prefixes that retain (HOLD-layer trailing exits: hold_trail_8pct ...).
_RETAIN_EXIT_PREFIXES = ("hold_trail_",)

# Exits where the thesis completed (profit) or the position simply timed out →
# the now-orphaned hedge is closed.
_CLOSE_EXIT_REASONS = frozenset({
    # canonical (spec)
    "take_profit", "limit_fill", "max_hold",
    # live literals
    "full_tp", "partial_tp", "time_stop", "dead_money",
    # TRAILING_STOP_IMPL_2026-06-15 exits (profit-locking / neutral exits)
    "same_day_profit_lock", "overnight_hold_exit",
})
_CLOSE_EXIT_PREFIXES = ("max_hold_",)


def _hedge_disposition_for_exit(exit_reason) -> str:
    """Return ``"retain"`` or ``"close"`` for a given equity ``exit_reason``.

    ``"retain"`` → promote the protective put to a standalone directional
    position. ``"close"`` → unwind the hedge alongside the equity.

    Unknown / empty reasons default to ``"close"``, preserving the
    pre-change behaviour (every exit released its hedge) — the safe,
    least-surprising default. Case- and whitespace-insensitive.
    """
    r = (exit_reason or "").strip().lower()
    if not r:
        return "close"
    if r in _RETAIN_EXIT_REASONS or r.startswith(_RETAIN_EXIT_PREFIXES):
        return "retain"
    if r in _CLOSE_EXIT_REASONS or r.startswith(_CLOSE_EXIT_PREFIXES):
        return "close"
    return "close"


def mark_hedge_standalone(underlying: str, promoted_from_reason: str = "") -> bool:
    """Promote an existing ``active_hedges.json`` entry from hedge to
    standalone directional position.

    Sets ``standalone=True`` and re-tags the reason to
    ``standalone_directional`` while preserving the contract symbol, qty and
    original ``opened_at``. Records ``promoted_from`` (the equity exit reason)
    and ``promoted_at``. Returns False if no entry exists for ``underlying``
    (nothing to promote) or on write error. Never raises.
    """
    if not underlying:
        return False
    underlying = underlying.upper()
    data = _read_active_hedges()
    rec = data.get(underlying)
    if not isinstance(rec, dict):
        return False
    rec = dict(rec)
    rec["standalone"] = True
    rec["reason"] = "standalone_directional"
    rec["promoted_from"] = promoted_from_reason or rec.get("promoted_from", "")
    rec["promoted_at"] = datetime.now().astimezone().isoformat()
    data[underlying] = rec
    ok = _write_active_hedges(data)
    if ok:
        logger.info(
            f"mark_hedge_standalone: {underlying} {rec.get('symbol')} promoted "
            f"to standalone directional (from {promoted_from_reason or 'n/a'})."
        )
    return ok


def score_standalone_put(macro_bias, unrealized_plpc, delta=None) -> float:
    """Directional score for a retained standalone put. Pure function.

    A long put profits from downside, so:
      * macro alignment — a BEARISH underlying bias is aligned (+2.0), a
        BULLISH bias is adverse (-2.0), neutral/unknown is 0.0.
      * delta (optional) scales conviction — a near-ATM put (|delta|→1) carries
        the directional view with full force; a deep-OTM put (|delta|→0) barely
        tracks the underlying, so its alignment term is muted to half weight.
      * P&L momentum — current unrealized return reinforces (or undercuts) the
        thesis, scaled 3x and clamped to ±3.0.

    Score > 0 → thesis favourable (hold the directional put); < 0 → adverse.
    Never raises on bad input.
    """
    bias = (macro_bias or "")
    bias = bias.lower() if isinstance(bias, str) else ""
    if bias == "bearish":
        align = 2.0
    elif bias == "bullish":
        align = -2.0
    else:
        align = 0.0

    if delta is not None:
        try:
            conviction = 0.5 + min(abs(float(delta)), 1.0) * 0.5
        except (TypeError, ValueError):
            conviction = 1.0
        align *= conviction

    try:
        pnl_term = max(-3.0, min(3.0, float(unrealized_plpc) * 3.0))
    except (TypeError, ValueError):
        pnl_term = 0.0

    return round(align + pnl_term, 2)


def _log_exit_event(event: dict) -> None:
    """Append a JSON line to data/exit_log.jsonl. Best-effort; never raises."""
    try:
        os.makedirs(os.path.dirname(_EXIT_LOG_PATH), exist_ok=True)
        with open(_EXIT_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, default=str) + "\n")
    except Exception as e:
        logger.warning(f"_log_exit_event: write failed: {e}")


# ─────────────────────────────────────────────
# Dispatch Kill-Switch
# ─────────────────────────────────────────────
_ORDER_HALT_PATH = os.path.join("logs", "halt_orders.txt")


def orders_halted() -> bool:
    """Return True if the Dispatch kill-switch file is present."""
    return os.path.exists(_ORDER_HALT_PATH)


def clear_order_halt() -> None:
    """Remove the Dispatch kill-switch file. Idempotent -- no-op if absent."""
    try:
        os.remove(_ORDER_HALT_PATH)
    except FileNotFoundError:
        pass


class _HaltGuardedBroker:
    """Transparent broker proxy that gates all order-placement methods when
    the Dispatch kill-switch file exists.

    Non-placement methods (reads, cancels) always pass through -- a halt must
    never strand a position without a stop.  Non-callable attributes (connected,
    equity, etc.) are proxied via __getattr__.
    """

    _PLACEMENT_METHODS = frozenset({
        "place_order",
        "place_bracket_order",
        "submit_options_order",
        "submit_stop_order",
        "place_limit_order",
    })

    def __init__(self, inner) -> None:
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name: str):
        inner = object.__getattribute__(self, "_inner")
        attr = getattr(inner, name)
        if name in _HaltGuardedBroker._PLACEMENT_METHODS:
            def _guarded(*args, **kwargs):
                if orders_halted():
                    logger.warning(
                        "ORDER_HALT: halting order placement per Dispatch instruction"
                    )
                    return None
                return attr(*args, **kwargs)
            return _guarded
        return attr


def _is_order_halted(order_details: str) -> bool:
    """Return True (and log) if the Dispatch kill-switch file is present.

    Dispatch or any coordinator task creates ``logs/halt_orders.txt`` to
    instantly stop all order flow.  The file is removed automatically on bot
    restart (see SwingTradingBot.__init__).  Call this immediately before
    every broker order submission; skip the submission and return the
    appropriate no-op value when it returns True.
    """
    if orders_halted():
        logger.warning(
            f"ORDER_HALT: halting order placement per Dispatch instruction -- {order_details}"
        )
        return True
    return False


def _http_status_code(exc: Exception) -> Optional[int]:
    """Best-effort HTTP status code from a broker exception.

    Both AlpacaBroker and SchwabBroker raise ``requests.HTTPError`` carrying the
    originating ``response`` (so ``exc.response.status_code`` is authoritative)
    and prefix the message with the numeric status (``"422 cancel_order ... "``).
    We try the response object first, then fall back to parsing the leading
    status code out of the message so this still works if the response is absent.
    """
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    if isinstance(code, int):
        return code
    m = re.match(r"\s*(\d{3})\b", str(exc))
    return int(m.group(1)) if m else None


def _order_already_gone(exc: Exception) -> bool:
    """True if a cancel failed because the order is already gone, not a real error.

    A 404 (order not found) or 422 (Unprocessable Entity — Alpaca returns this
    when an order is no longer cancelable because it already filled or expired)
    means there is nothing left to cancel. Treat these as success and proceed
    with the exit rather than logging a warning and risking a stranded position.
    """
    return _http_status_code(exc) in (404, 422)


# Order statuses that mean the submission will NOT result in a position close.
# A market exit returning one of these is a failed exit — do not book the close
# or arm the same-day re-entry block (the position is still open at the broker).
_TERMINAL_REJECT_STATUSES = frozenset(
    {"rejected", "canceled", "cancelled", "expired", "suspended", "stopped"}
)


def close_worthless_options(broker) -> int:
    """Sweep open option positions and close any that are >= 99% down.

    Implements Fix A from the 2026-05-29 DDOG stranded-put postmortem:
    every time this runs we walk the broker's open positions, filter to
    options, and for any contract where ``market_value <= 0.01 *
    abs(cost_basis)`` we submit a $0.01 GTC limit sell-to-close.

    Called from:
      a) Bot startup (catches anything stranded across a restart),
      b) Each ``_close_position`` (right after the hedge-release path),
      c) A 30-min scheduled tick during market hours.

    Returns the count of close orders submitted. Never raises — failures
    are logged so the live loop is not interrupted.
    """
    if broker is None:
        return 0
    try:
        raw_positions = broker.get_positions()
    except Exception as e:
        logger.warning(f"close_worthless_options: get_positions failed: {e}")
        return 0

    positions: list = []
    if isinstance(raw_positions, dict):
        for sym, p in raw_positions.items():
            if isinstance(p, dict):
                positions.append({"symbol": sym, **p})
    elif isinstance(raw_positions, list):
        positions = list(raw_positions)
    else:
        return 0

    closed = 0
    for bp in positions:
        sym = (bp.get("symbol") or "").upper()
        if not sym:
            continue
        # Filter to options. Prefer asset_class when present (Alpaca);
        # fall back to OCC regex pattern match.
        asset_class = (bp.get("asset_class") or "").lower()
        is_option = (
            asset_class in ("us_option", "option")
            or bool(_OCC_PREFIX_RE.match(sym))
        )
        if not is_option:
            continue

        try:
            qty_signed = int(float(bp.get("qty", 0) or 0))
        except Exception:
            qty_signed = 0
        if qty_signed == 0:
            continue
        # Only sweep long options. Short options going to zero is the
        # PROFITABLE outcome for the short — don't auto-close those.
        if qty_signed < 0:
            continue

        try:
            mv = float(bp.get("market_value") or 0.0)
        except Exception:
            mv = 0.0
        try:
            cb = float(bp.get("cost_basis") or 0.0)
        except Exception:
            cb = 0.0
        if cb == 0.0:
            continue
        # Worthless threshold: market value <= 1% of |cost basis|.
        # Use abs() on cost_basis because short positions report it negative.
        if mv > 0.01 * abs(cb):
            continue

        abs_qty = abs(qty_signed)

        # Pre-check: is there already a live exit-side order for this
        # contract? Avoid stacking $0.01 limits on every 30-min tick.
        existing_exit = False
        if hasattr(broker, "get_open_orders"):
            try:
                open_orders = broker.get_open_orders() or []
                for o in open_orders:
                    if (
                        (o.get("symbol") or "").upper() == sym
                        and (o.get("side") or "").lower() == "sell"
                    ):
                        existing_exit = True
                        break
            except Exception as e:
                logger.debug(f"close_worthless_options: order check for {sym} raised: {e}")
        if existing_exit:
            logger.debug(
                f"close_worthless_options: {sym} already has a live sell "
                f"order; skipping."
            )
            continue

        # Submit $0.01 GTC limit sell-to-close. Options can't trade below
        # $0.01, so this is the minimum acceptable price and will fill on
        # any bid >= 1c. GTC so it survives a restart or an after-hours
        # window where no quote exists.
        if not hasattr(broker, "submit_options_order"):
            logger.warning(
                f"close_worthless_options: broker lacks submit_options_order — "
                f"cannot sweep {sym} (qty={abs_qty})."
            )
            continue
        if _is_order_halted(
            f"submit_options_order close_worthless {sym} sell qty={abs_qty}"
        ):
            continue
        try:
            order = broker.submit_options_order(
                occ_symbol=sym,
                qty=abs_qty,
                side="sell",
                order_type="limit",
                time_in_force="gtc",
                limit_price=0.01,
            )
            closed += 1
            logger.info(
                f"close_worthless_options: SWEPT {abs_qty}x {sym} @ $0.01 GTC "
                f"(mv=${mv:.2f}, cost_basis=${cb:.2f}, "
                f"order_id={order.get('id', '')[:8]})"
            )
            _log_exit_event({
                "ts":            datetime.now().astimezone().isoformat(),
                "action":        "SWEEP_WORTHLESS",
                "symbol":        sym,
                "qty":           abs_qty,
                "market_value":  mv,
                "cost_basis":    cb,
                "order_id":      order.get("id", ""),
                "order_status":  order.get("status", ""),
                "limit_price":   0.01,
                "time_in_force": "gtc",
            })
        except TypeError:
            # Older broker.submit_options_order signature (no limit_price kw).
            # Retry without limit_price — submit a market sell. Less ideal
            # but still gets the position out.
            try:
                # Kill-switch re-check: the halt file may have been armed during
                # the first (failed) submit attempt, so re-verify immediately
                # before the fallback submit per _is_order_halted's contract
                # ("call immediately before every broker order submission").
                if _is_order_halted(
                    f"submit_options_order close_worthless_fallback {sym} sell qty={abs_qty}"
                ):
                    continue
                order = broker.submit_options_order(
                    occ_symbol=sym,
                    qty=abs_qty,
                    side="sell",
                    order_type="market",
                    time_in_force="day",
                )
                closed += 1
                logger.info(
                    f"close_worthless_options: SWEPT {abs_qty}x {sym} market "
                    f"(broker lacks limit_price kw; mv=${mv:.2f}, "
                    f"order_id={order.get('id', '')[:8]})"
                )
                _log_exit_event({
                    "ts":           datetime.now().astimezone().isoformat(),
                    "action":       "SWEEP_WORTHLESS_MARKET",
                    "symbol":       sym,
                    "qty":          abs_qty,
                    "market_value": mv,
                    "cost_basis":   cb,
                    "order_id":     order.get("id", ""),
                    "order_status": order.get("status", ""),
                })
            except Exception as e2:
                logger.warning(
                    f"close_worthless_options: market sell fallback failed for "
                    f"{sym}: {e2}"
                )
        except Exception as e:
            logger.warning(
                f"close_worthless_options: submit failed for {sym}: {e}"
            )

    if closed > 0:
        logger.info(
            f"close_worthless_options: swept {closed} worthless option leg(s)."
        )
    return closed


def _find_option_position(broker, occ_symbol: str) -> Optional[dict]:
    """Return the broker position dict for ``occ_symbol`` or None if absent.

    Best-effort: never raises. Used by ``signal_exit``'s Fix D direct-close
    path to read ``unrealized_plpc`` before deciding whether to queue or
    close-now.
    """
    if broker is None or not occ_symbol:
        return None
    target = occ_symbol.upper()
    try:
        raw_positions = broker.get_positions()
    except Exception as e:
        logger.debug(f"get_option_position: broker.get_positions failed: {e}")
        return None
    positions: list = []
    if isinstance(raw_positions, dict):
        for sym, p in raw_positions.items():
            if isinstance(p, dict):
                positions.append({"symbol": sym, **p})
    elif isinstance(raw_positions, list):
        positions = list(raw_positions)
    for bp in positions:
        if (bp.get("symbol") or "").upper() == target:
            return bp
    return None


def _direct_close_worthless_option(
    broker,
    occ_symbol: str,
    position: dict,
    reason: str = "WORTHLESS",
) -> bool:
    """Submit a $0.01 GTC limit sell-to-close for a worthless option.

    Used by both Fix D (signal_exit fast-path) and Fix C (hedge-release
    completeness check). Long-only — for shorts going to zero, expiry IS
    the desired outcome. Returns True on successful submission, False on
    any error. Never raises.
    """
    if broker is None or not occ_symbol:
        return False
    if not hasattr(broker, "submit_options_order"):
        return False
    try:
        qty_signed = int(float(position.get("qty", 0) or 0))
    except Exception:
        qty_signed = 0
    if qty_signed <= 0:
        return False
    abs_qty = abs(qty_signed)
    if _is_order_halted(
        f"submit_options_order _direct_close_worthless {occ_symbol} sell qty={abs_qty}"
    ):
        return False
    try:
        order = broker.submit_options_order(
            occ_symbol=occ_symbol,
            qty=abs_qty,
            side="sell",
            order_type="limit",
            time_in_force="gtc",
            limit_price=0.01,
        )
        _log_exit_event({
            "ts":            datetime.now().astimezone().isoformat(),
            "action":        "DIRECT_CLOSE_WORTHLESS",
            "symbol":        occ_symbol,
            "qty":           abs_qty,
            "reason":        reason,
            "order_id":      order.get("id", ""),
            "order_status":  order.get("status", ""),
            "limit_price":   0.01,
            "time_in_force": "gtc",
        })
        return True
    except TypeError:
        # Broker signature predates the limit_price kw — try market.
        try:
            # Kill-switch re-check immediately before the fallback submit: the
            # halt file may have appeared during the first attempt (TOCTOU).
            if _is_order_halted(
                f"submit_options_order _direct_close_worthless_fallback {occ_symbol} sell qty={abs_qty}"
            ):
                return False
            order = broker.submit_options_order(
                occ_symbol=occ_symbol,
                qty=abs_qty,
                side="sell",
                order_type="market",
                time_in_force="day",
            )
            _log_exit_event({
                "ts":           datetime.now().astimezone().isoformat(),
                "action":       "DIRECT_CLOSE_WORTHLESS_MARKET",
                "symbol":       occ_symbol,
                "qty":          abs_qty,
                "reason":       reason,
                "order_id":     order.get("id", ""),
                "order_status": order.get("status", ""),
            })
            return True
        except Exception as e2:
            logger.warning(
                f"_direct_close_worthless_option: market fallback failed for "
                f"{occ_symbol}: {e2}"
            )
            return False
    except Exception as e:
        logger.warning(
            f"_direct_close_worthless_option: submit failed for {occ_symbol}: {e}"
        )
        return False


def signal_exit(
    symbol: str,
    reason: str,
    qty: int = 0,
    action: str = "EXIT",
    broker=None,
) -> bool:
    """Append an exit / hedge signal for ``symbol`` to ``data/pending_exits.json``.

    Replaces the ad-hoc one-shot exit scripts (``_exit_jpm_bac_coordinator.py``
    and friends) used during the 2026-05-29 JPM cover. ``execute_pending_exits
    .ps1`` polls this file and submits the actual cover/close (action=EXIT)
    or protective-hedge (action=HEDGE) orders, with BP-aware ordering across
    multiple queued signals.

    Idempotent on (symbol, action): if an entry with the same symbol+action
    already exists, qty/reason/timestamp are refreshed in-place. Returns True
    on successful write, False otherwise. Never raises — failures are logged
    so the live trade loop can keep running.

    Fix D (post-2026-05-29 DDOG stranded put): if ``broker`` is provided AND
    the symbol is an OCC option contract AND the position's
    ``unrealized_plpc <= -0.95`` (down 95%+), skip the queue entirely and
    submit a direct $0.01 GTC limit sell-to-close. The pending-exits queue
    is a 5-minute-tick scheduled executor; for an option already pinned at
    zero, every tick of latency is wasted gamma / theta — close immediately.
    Equity positions and shallower-down options still take the queued path.
    """
    if not symbol:
        logger.warning("signal_exit: empty symbol — refusing to write.")
        return False
    action = (action or "EXIT").upper()
    if action not in ("EXIT", "HEDGE"):
        logger.warning(
            f"signal_exit: unknown action {action!r}; defaulting to EXIT."
        )
        action = "EXIT"

    # ── Fix D: direct-close path for at/near-zero option positions ────
    if (
        broker is not None
        and action == "EXIT"
        and _OCC_PREFIX_RE.match(symbol.upper())
    ):
        try:
            occ_position = _find_option_position(broker, symbol)
        except Exception as e:
            logger.warning(
                f"signal_exit: position lookup failed for {symbol}: {e}; "
                f"falling through to queue."
            )
            occ_position = None
        if occ_position is not None:
            try:
                unr_plpc = float(occ_position.get("unrealized_plpc") or 0.0)
            except Exception:
                unr_plpc = 0.0
            if unr_plpc <= -0.95:
                if _direct_close_worthless_option(
                    broker, symbol, occ_position, reason=reason
                ):
                    logger.info(
                        f"signal_exit: direct-closed {symbol} "
                        f"(unrealized_plpc={unr_plpc:.2%}); skipping queue."
                    )
                    return True
                # Direct-close failed — fall through to queue write so the
                # 5-min executor can still take a swing at it.
                logger.warning(
                    f"signal_exit: direct-close failed for {symbol}; "
                    f"falling back to queue."
                )

    # ── Loop-breaker: skip queue if a resting sell-to-close already covers it ──
    # On startup _release_orphaned_options tries _direct_close_worthless_option
    # first; when that 403s because a GTC sell order already holds all the
    # contracts, it falls back here. Re-queuing on every restart re-triggers the
    # same 403 next tick. If the broker already has a live sell-to-close order
    # for this exact OCC symbol, the exit is already in flight — don't add
    # another queue entry. Mirrors the Fix D direct-close path (returns True
    # without writing the queue when the exit is already taken care of).
    if (
        broker is not None
        and action == "EXIT"
        and _OCC_PREFIX_RE.match(symbol.upper())
        and hasattr(broker, "get_open_orders")
    ):
        try:
            open_orders = broker.get_open_orders() or []
        except Exception as e:
            logger.warning(
                f"signal_exit: get_open_orders failed for {symbol}: {e}; "
                f"proceeding to queue."
            )
            open_orders = []
        for o in open_orders:
            if not isinstance(o, dict):
                continue
            if (o.get("symbol") or "").upper() != symbol.upper():
                continue
            if (o.get("side") or "").lower() != "sell":
                continue
            if (o.get("position_intent") or "").lower() != "sell_to_close":
                continue
            if (o.get("status") or "").lower() not in ("new", "accepted", "pending_new"):
                continue
            logger.debug(
                f"signal_exit: skipping queue for {symbol} — resting exit "
                f"order {o.get('id', '')} already covers qty {o.get('qty', '')}"
            )
            return True

    try:
        os.makedirs(os.path.dirname(_PENDING_EXITS_PATH), exist_ok=True)
    except Exception as e:
        logger.error(f"signal_exit: could not create data dir: {e}")
        return False

    # Load existing queue (empty list on missing/corrupt file).
    queue: list = []
    if os.path.exists(_PENDING_EXITS_PATH):
        try:
            with open(_PENDING_EXITS_PATH, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, list):
                queue = loaded
            else:
                logger.warning(
                    f"signal_exit: existing pending_exits.json is not a list "
                    f"(type={type(loaded).__name__}); rewriting from scratch."
                )
        except Exception as e:
            logger.warning(
                f"signal_exit: could not read pending_exits.json ({e}); "
                f"rewriting from scratch."
            )

    ts = datetime.now().astimezone().isoformat()
    entry = {
        "action":    action,
        "symbol":    symbol,
        "reason":    reason,
        "qty":       int(qty),
        "timestamp": ts,
    }

    # Idempotent update: replace any existing (symbol, action) match.
    updated = False
    for i, existing in enumerate(queue):
        if not isinstance(existing, dict):
            continue
        existing_action = (existing.get("action") or "EXIT").upper()
        if existing.get("symbol") == symbol and existing_action == action:
            queue[i] = entry
            updated = True
            break
    if not updated:
        queue.append(entry)

    try:
        with open(_PENDING_EXITS_PATH, "w", encoding="utf-8") as fh:
            json.dump(queue, fh, indent=2)
    except Exception as e:
        logger.error(f"signal_exit: write failed for pending_exits.json: {e}")
        return False

    logger.info(
        f"signal_exit: queued {action} {symbol} qty={qty} reason={reason} -> "
        f"{_PENDING_EXITS_PATH}"
    )
    return True


def _get_watchlist_entry(symbol: str) -> Optional[dict]:
    """Return the _additions entry for symbol from watchlist.json, or None if absent."""
    _wl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watchlist.json")
    try:
        with open(_wl_path, "r", encoding="utf-8") as fh:
            wl = json.load(fh)
        for entry in wl.get("_additions", []):
            if entry.get("symbol") == symbol:
                return entry
    except Exception as e:
        logger.debug(f"_get_watchlist_entry: could not read watchlist.json: {e}")
    return None


def _append_stop_log_row(path: str, header: list, row: list) -> None:
    """Append a CSV row, creating the file with header if missing. ASCII-only."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_header = (not os.path.exists(path)) or os.path.getsize(path) == 0
        with open(path, "a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if write_header:
                w.writerow(header)
            w.writerow(row)
    except Exception as e:
        logger.warning(f"CSV write failed for {path}: {e}")


# ─────────────────────────────────────────────
# Daily-bar loader for indicator computation
# ─────────────────────────────────────────────
# 2026-05-27/28 JPM-short autopsy: SchwabAPI.get_market_data() requested
# only 6 months (~120 daily bars). pandas ewm(span=200, adjust=False) on
# 120 bars stays anchored to the first close in the window — for JPM that
# first close (~$310 from late-Nov 2025) sat above the May dip, so EMA200
# read ~$306 instead of the true ~$298 from full history. Stack flipped
# to artifact-bearish; scorer emitted 8.0 and 9.0 SELL on a stock whose
# real EMA stack had been bullish since 2026-04-14.
#
# Fix: load split-adjusted Stooq daily CSV (~33yr) as the primary source
# for indicator-grade frames, then gap-fill the tail with yfinance daily
# (NOT intraday). Score path enforces MIN_HISTORY_FOR_EMA200 before any
# EMA-stack-based direction signal can be emitted.
_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
MIN_HISTORY_FOR_EMA200 = 250          # daily bars required for trusted EMA200
EMA200_ARTIFACT_TOLERANCE_PCT = 0.01  # warn when full-history vs short-window EMA200 diverge >1%


@functools.lru_cache(maxsize=512)
def _read_stooq_csv(path: str, mtime: float) -> Optional[pd.DataFrame]:
    """Parse a Stooq CSV into a normalized OHLCV frame. Cached on (path, mtime)
    so repeated scans in the same session re-use the parse instead of re-reading
    ~33yr of bars from disk every cycle. ``mtime`` is part of the key purely to
    invalidate the cache when the file is rewritten (e.g. nightly Stooq refresh).
    """
    try:
        df = pd.read_csv(path, parse_dates=["Date"]).set_index("Date").sort_index()
    except Exception as e:
        logger.warning(f"_read_stooq_csv: read failed for {path}: {e}")
        return None
    df.columns = [c.lower() for c in df.columns]
    needed = {"open", "high", "low", "close", "volume"}
    if not needed.issubset(df.columns):
        return None
    return df[["open", "high", "low", "close", "volume"]]


def _load_stooq_daily(symbol: str) -> Optional[pd.DataFrame]:
    """Load split-adjusted Stooq daily CSV for symbol; lowercase OHLCV columns.

    Backed by an mtime-keyed LRU cache (``_read_stooq_csv``). Returns a *copy*
    so downstream in-place edits never corrupt the cached frame.
    """
    path = os.path.join(_DATA_DIR, f"{symbol}.csv")
    if not os.path.exists(path):
        return None
    df = _read_stooq_csv(path, os.path.getmtime(path))
    return df.copy() if df is not None else None


# ── Batched yfinance tail prefetch ───────────────────────────────────────────
# The Stooq CSVs are a periodic snapshot; their last bar trails "today" by the
# gap since the last refresh. Every scan, load_daily_bars() must fill that gap
# from yfinance. Done one-symbol-at-a-time that is N sequential HTTP downloads
# per cycle (the single biggest scan cost, and a yfinance rate-limit magnet).
# prefetch_daily_tails() collapses those N requests into ONE batched
# yf.download(tickers=...) call whose per-symbol slices are cached for the day;
# _fetch_yf_daily_tail() then serves from that cache (load_daily_bars re-filters
# by date, so a slightly-too-long cached tail is harmless).
_TAIL_CACHE: Dict[str, Optional[pd.DataFrame]] = {}
_TAIL_CACHE_DAY: Optional[date] = None


def _normalize_yf_frame(df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """Lowercase columns and keep OHLCV from a single-symbol yfinance frame."""
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = [c[0].lower() for c in df.columns]
    else:
        df = df.copy()
        df.columns = [str(c).lower() for c in df.columns]
    keep = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
    return df[keep] if keep else None


def prefetch_daily_tails(symbols: List[str]) -> int:
    """Batch-download the yfinance tail gap for many symbols in ONE request and
    cache per-symbol slices for today. Returns the number of symbols cached.

    Safe to call repeatedly: the cache is keyed to the current date, so the
    first scan of the day pays the batched download and the rest hit the cache.
    Symbols with no Stooq CSV are skipped (load_daily_bars handles their full
    5y pull separately).
    """
    global _TAIL_CACHE, _TAIL_CACHE_DAY
    try:
        today = pd.Timestamp.now().normalize()
    except Exception:
        today = pd.Timestamp(datetime.now().date())
    today_d = today.date()
    if _TAIL_CACHE_DAY != today_d:
        _TAIL_CACHE = {}
        _TAIL_CACHE_DAY = today_d

    # Determine which symbols still need a tail and the earliest gap start.
    pending, earliest = [], None
    for sym in symbols:
        if sym in _TAIL_CACHE:
            continue
        stooq = _load_stooq_daily(sym)
        if stooq is None or stooq.empty:
            continue  # no CSV -> full 5y path, not a tail
        gap_start = (stooq.index[-1] + pd.Timedelta(days=1)).normalize()
        if gap_start > today:
            _TAIL_CACHE[sym] = None  # already current; nothing to fetch
            continue
        pending.append(sym)
        if earliest is None or gap_start < earliest:
            earliest = gap_start
    if not pending or earliest is None:
        return 0

    try:
        batch = yf.download(
            tickers=" ".join(pending),
            start=earliest.strftime("%Y-%m-%d"),
            interval="1d",
            group_by="ticker",
            threads=True,
            progress=False,
            auto_adjust=False,
        )
    except Exception as e:
        logger.warning(f"prefetch_daily_tails: batched yfinance error: {e}")
        return 0
    if batch is None or batch.empty:
        return 0

    cached = 0
    multi = isinstance(batch.columns, pd.MultiIndex)
    for sym in pending:
        try:
            sub = batch[sym] if (multi and sym in batch.columns.get_level_values(0)) else batch
            norm = _normalize_yf_frame(sub)
            _TAIL_CACHE[sym] = norm
            if norm is not None:
                cached += 1
        except Exception as e:
            logger.debug(f"prefetch_daily_tails: parse failed for {sym}: {e}")
            _TAIL_CACHE[sym] = None
    logger.info(
        f"prefetch_daily_tails: batched {len(pending)} symbols in one request "
        f"({cached} with fresh bars) from {earliest.date()}"
    )
    return cached


def _fetch_yf_daily_tail(symbol: str, start: pd.Timestamp) -> Optional[pd.DataFrame]:
    """Fetch yfinance daily bars from start (inclusive) forward. Used ONLY to
    fill the gap between the last Stooq bar and today — never for full history.

    Serves from the batched day-cache (prefetch_daily_tails) when warm; falls
    back to a single-symbol download otherwise.
    """
    if symbol in _TAIL_CACHE:
        return _TAIL_CACHE[symbol]
    try:
        df = yf.download(
            symbol,
            start=start.strftime("%Y-%m-%d"),
            interval="1d",
            progress=False,
            auto_adjust=False,
        )
    except Exception as e:
        logger.warning(f"_fetch_yf_daily_tail: yfinance error for {symbol}: {e}")
        return None
    return _normalize_yf_frame(df)


def load_daily_bars(symbol: str, min_bars: int = 750) -> Optional[pd.DataFrame]:
    """Indicator-grade daily OHLCV loader.

    Source of truth: ``data/<SYMBOL>.csv`` (Stooq, split-adjusted, ~33yr).
    yfinance fills the gap between the last Stooq bar and today. If no
    Stooq CSV exists (e.g. some ETFs), falls back to a 5-year yfinance
    pull — never a 6-month window. Caller gets a daily-indexed, ascending
    OHLCV DataFrame with at least ``min_bars`` rows when source allows.
    """
    stooq = _load_stooq_daily(symbol)

    if stooq is not None and not stooq.empty:
        last = stooq.index[-1]
        gap_start = (last + pd.Timedelta(days=1)).normalize()
        try:
            today = pd.Timestamp.now().normalize()
        except Exception:
            today = pd.Timestamp(datetime.now().date())
        if gap_start <= today:
            tail = _fetch_yf_daily_tail(symbol, gap_start)
            if tail is not None and not tail.empty:
                tail = tail[tail.index > last]
                if not tail.empty:
                    stooq = pd.concat([stooq, tail])
        # Trim to min_bars when oversized — but always keep enough for EMA200.
        keep_n = max(min_bars, MIN_HISTORY_FOR_EMA200)
        return stooq.tail(keep_n) if len(stooq) > keep_n else stooq

    logger.info(
        f"load_daily_bars: no Stooq CSV for {symbol}; pulling 5y yfinance "
        f"so EMA200 has stable warm-up."
    )
    try:
        df = yf.download(symbol, period="5y", interval="1d", progress=False, auto_adjust=False)
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0].lower() for c in df.columns]
        else:
            df.columns = [c.lower() for c in df.columns]
        keep = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
        return df[keep] if keep else None
    except Exception as e:
        logger.error(f"load_daily_bars: 5y yfinance fallback failed for {symbol}: {e}")
        return None


# ─────────────────────────────────────────────
# Schwab API Handler
# ─────────────────────────────────────────────
class SchwabAPI:
    TRADER_URL = "https://api.schwabapi.com/trader/v1"
    MARKET_URL = "https://api.schwabapi.com/marketdata/v1"

    def __init__(self, client_id: str, client_secret: str, account_id: str):
        self.account_id = account_id
        self.token_manager = SchwabTokenManager(client_id, client_secret)

    def _headers(self) -> Dict:
        token = self.token_manager.get_access_token()
        if not token:
            raise RuntimeError("No valid Schwab access token. Run: python schwab_auth.py")
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def authenticate(self) -> bool:
        """Verify we can get a valid token."""
        try:
            token = self.token_manager.get_access_token()
            if token:
                logger.info("Schwab authentication verified.")
                return True
            logger.error("Authentication failed — run schwab_auth.py first.")
            return False
        except Exception as e:
            logger.error(f"Auth check error: {e}")
            return False

    def get_market_data(self, symbol: str) -> Optional[pd.DataFrame]:
        """
        Fetch OHLCV daily price history for indicator computation.

        Order of preference (post-2026-05-28 fix):
          1. ``load_daily_bars`` — Stooq CSV primary + yfinance gap-fill (~33yr).
          2. Schwab pricehistory — extended to a 2-year window so EMA200 has
             enough warm-up bars (the original 6-month window caused the
             JPM-short EMA200-anchor bug; see load_daily_bars docstring).
          3. yfinance 2y daily — last-resort fallback.

        Never returns intraday bars for the trending scorer's daily path.
        """
        # Primary: Stooq-backed deep history. This is the indicator-grade
        # source of truth per CLAUDE.md and prevents the EMA200-anchor
        # artifact that produced the 2026-05-27/28 JPM false short.
        df = load_daily_bars(symbol)
        if df is not None and len(df) >= MIN_HISTORY_FOR_EMA200:
            return df

        # Schwab fallback: 2 years (≈500 bars) instead of the original 6mo.
        try:
            url = f"{self.MARKET_URL}/pricehistory"
            params = {
                "symbol": symbol,
                "periodType": "year",
                "period": 2,
                "frequencyType": "daily",
                "frequency": 1,
                "needExtendedHoursData": False,
            }
            resp = requests.get(url, headers=self._headers(), params=params, timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                candles = data.get("candles", [])
                if not candles:
                    return None
                schwab_df = pd.DataFrame(candles)
                schwab_df["datetime"] = pd.to_datetime(schwab_df["datetime"], unit="ms")
                schwab_df.set_index("datetime", inplace=True)
                schwab_df.rename(columns={"open": "open", "high": "high", "low": "low",
                                          "close": "close", "volume": "volume"}, inplace=True)
                return schwab_df[schwab_df.columns.intersection(
                    ["open", "high", "low", "close", "volume"]
                )]
            else:
                logger.warning(
                    f"Schwab market data failed for {symbol}: {resp.status_code} — "
                    f"falling back to 2y yfinance"
                )
        except Exception as e:
            logger.warning(
                f"Schwab market data error for {symbol}: {e} — falling back to 2y yfinance"
            )

        # Last-resort fallback: 2y yfinance daily (NOT 6mo — see EMA200 bug).
        try:
            yf_df = yf.download(symbol, period="2y", interval="1d", progress=False, auto_adjust=False)
            if not yf_df.empty:
                if isinstance(yf_df.columns, pd.MultiIndex):
                    yf_df.columns = [col[0].lower() for col in yf_df.columns]
                else:
                    yf_df.columns = [c.lower() for c in yf_df.columns]
                return yf_df
        except Exception as e:
            logger.error(f"yfinance 2y fallback failed for {symbol}: {e}")
        return None

    def get_intraday_data(self, symbol: str) -> Optional[pd.DataFrame]:
        """Fetch 5-minute intraday data for position monitoring."""
        try:
            url = f"{self.MARKET_URL}/pricehistory"
            params = {
                "symbol": symbol,
                "periodType": "day",
                "period": 5,
                "frequencyType": "minute",
                "frequency": 5,
                "needExtendedHoursData": False,
            }
            resp = requests.get(url, headers=self._headers(), params=params, timeout=15)
            if resp.status_code == 200:
                candles = resp.json().get("candles", [])
                if not candles:
                    return None
                df = pd.DataFrame(candles)
                df["datetime"] = pd.to_datetime(df["datetime"], unit="ms")
                df.set_index("datetime", inplace=True)
                return df
            logger.warning(f"Intraday data failed for {symbol}: {resp.status_code}")
        except Exception as e:
            logger.warning(f"Intraday data error for {symbol}: {e}")

        # Fallback
        try:
            df = yf.download(symbol, period="5d", interval="5m", progress=False)
            if not df.empty:
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = [col[0].lower() for col in df.columns]
                else:
                    df.columns = [c.lower() for c in df.columns]
                return df
        except Exception as e:
            logger.debug(f"get_option_contracts: yfinance fallback failed for {symbol}: {e}")
        return None

    def get_account_balance(self) -> float:
        """Return available buying power."""
        try:
            resp = requests.get(
                f"{self.TRADER_URL}/accounts/{self.account_id}",
                headers=self._headers(), timeout=10
            )
            if resp.status_code == 200:
                return (resp.json()
                        .get("securitiesAccount", {})
                        .get("currentBalances", {})
                        .get("buyingPower", 0.0))
        except Exception as e:
            logger.error(f"Balance fetch error: {e}")
        return 0.0

    def get_positions(self) -> List[Dict]:
        """Return current open positions from Schwab account."""
        try:
            resp = requests.get(
                f"{self.TRADER_URL}/accounts/{self.account_id}/positions",
                headers=self._headers(), timeout=10
            )
            if resp.status_code == 200:
                return resp.json().get("positions", [])
        except Exception as e:
            logger.error(f"Positions fetch error: {e}")
        return []

    def place_bracket_order(self, signal: TradeSignal) -> bool:
        """
        Places a bracket order: entry + stop-loss + two take-profit legs.
        Split position: half exits at partial target, half at full target.
        SIMULATION MODE: logs instead of submitting.
        Remove the early return below to enable live trading.
        """
        half_size = signal.position_size // 2
        remainder = signal.position_size - half_size

        order = {
            "orderType": "LIMIT",
            "session": "NORMAL",
            "price": signal.entry_price,
            "duration": "DAY",
            "orderStrategyType": "TRIGGER",
            "orderLegCollection": [
                {
                    "instruction": signal.action,
                    "quantity": signal.position_size,
                    "instrument": {"symbol": signal.symbol, "assetType": "EQUITY"}
                }
            ],
            "childOrderStrategies": [
                {
                    "orderType": "STOP",
                    "session": "NORMAL",
                    "stopPrice": signal.stop_loss,
                    "duration": "GOOD_TILL_CANCEL",
                    "orderStrategyType": "SINGLE",
                    "orderLegCollection": [
                        {
                            "instruction": "SELL" if signal.action == "BUY" else "BUY",
                            "quantity": signal.position_size,
                            "instrument": {"symbol": signal.symbol, "assetType": "EQUITY"}
                        }
                    ]
                },
                {
                    "orderType": "LIMIT",
                    "session": "NORMAL",
                    "price": signal.take_profit_partial,
                    "duration": "GOOD_TILL_CANCEL",
                    "orderStrategyType": "SINGLE",
                    "orderLegCollection": [
                        {
                            "instruction": "SELL" if signal.action == "BUY" else "BUY",
                            "quantity": half_size,
                            "instrument": {"symbol": signal.symbol, "assetType": "EQUITY"}
                        }
                    ]
                },
                {
                    "orderType": "LIMIT",
                    "session": "NORMAL",
                    "price": signal.take_profit_full,
                    "duration": "GOOD_TILL_CANCEL",
                    "orderStrategyType": "SINGLE",
                    "orderLegCollection": [
                        {
                            "instruction": "SELL" if signal.action == "BUY" else "BUY",
                            "quantity": remainder,
                            "instrument": {"symbol": signal.symbol, "assetType": "EQUITY"}
                        }
                    ]
                }
            ]
        }

        try:
            resp = requests.post(
                f"{self.TRADER_URL}/accounts/{self.account_id}/orders",
                headers=self._headers(),
                json=order,
                timeout=10
            )
            if resp.status_code in (200, 201):
                logger.info(f"Bracket order placed for {signal.symbol}")
                return True
            logger.error(f"Order failed: {resp.status_code} {resp.text}")
        except Exception as e:
            logger.error(f"Order exception: {e}")
        return False

    def cancel_order(self, order_id: str) -> bool:
        try:
            resp = requests.delete(
                f"{self.TRADER_URL}/accounts/{self.account_id}/orders/{order_id}",
                headers=self._headers(), timeout=10
            )
            return resp.status_code == 200
        except Exception as e:
            logger.error(f"Cancel order error: {e}")
            return False

# ─────────────────────────────────────────────
# Technical Analysis Engine
# ─────────────────────────────────────────────
class TechnicalAnalysis:

    @staticmethod
    def fetch_data(symbol: str, period: str = "6mo", interval: str = "1d",
                   df: Optional[pd.DataFrame] = None) -> Optional[pd.DataFrame]:
        """
        Accept a pre-fetched DataFrame (from SchwabAPI) or fall back to yfinance.
        Pass df= when calling from the bot to use Schwab market data.
        """
        if df is not None:
            if len(df) < 50:
                return None
            return df
        try:
            result = yf.download(symbol, period=period, interval=interval, progress=False)
            if result.empty or len(result) < 50:
                return None
            if isinstance(result.columns, pd.MultiIndex):
                result.columns = [col[0].lower() for col in result.columns]
            else:
                result.columns = [c.lower() for c in result.columns]
            return result
        except Exception as e:
            logger.error(f"Data fetch error for {symbol}: {e}")
            return None

    @staticmethod
    def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
        high, low, close = df["high"], df["low"], df["close"]
        tr = pd.concat([
            high - low,
            (high - close.shift()).abs(),
            (low - close.shift()).abs()
        ], axis=1).max(axis=1)
        return tr.rolling(period).mean()

    @staticmethod
    def robust_atr(df: pd.DataFrame, price: float, period: int = 14,
                   fallback_period: int = 5) -> float:
        """Return a usable ATR for protective-stop sizing — never NaN, never ≤0.

        The `period`-day ATR can be NaN (insufficient history) or near-zero
        (flat / forward-filled / not-yet-loaded bars at the open where
        high≈low≈close). Either collapses the stop onto the entry, so the first
        tick stops the position out — the 2026-06-10 SPY $0.02 / BAC $0.00 stop
        autopsy. Fall back to the shorter `fallback_period` ATR, then to a price
        floor ((MIN_STOP_PCT / SWING_STOP_ATR_MULT) of price, so SWING_STOP_ATR_MULT
        * atr clears the 0.5%-of-price stop floor). Logs the data state when the
        primary ATR is unusable so the upstream (Stooq/ATR) data issue stays
        visible rather than silently producing a micro-stop.
        """
        price = float(price)
        atr_floor = (MIN_STOP_PCT * price) / SWING_STOP_ATR_MULT if price > 0 else 0.0

        def _last(p: int) -> float:
            try:
                return float(TechnicalAnalysis.atr(df, p).iloc[-1])
            except (IndexError, ValueError, TypeError):
                return float("nan")

        primary = _last(period)
        # not-NaN and comfortably above the floor → use it unchanged
        if primary == primary and primary > 0 and primary >= atr_floor:
            return primary

        fallback = _last(fallback_period)
        try:
            _tail = df[["high", "low", "close"]].tail(3).to_dict("records")
        except Exception:
            _tail = "unavailable"
        logger.warning(
            f"robust_atr: {period}d ATR unusable (={primary!r}) for price "
            f"${price:.2f}; {fallback_period}d ATR={fallback!r}; rows={len(df)}; "
            f"last_bars={_tail}. Falling back / flooring at {atr_floor:.4f}."
        )
        for cand in (primary, fallback):
            if cand == cand and cand > 0:  # not-NaN and positive
                return max(cand, atr_floor)
        return atr_floor if atr_floor > 0 else 0.01

    @staticmethod
    def rsi(df: pd.DataFrame, period: int = 14) -> pd.Series:
        delta = df["close"].diff()
        gain = delta.clip(lower=0).rolling(period).mean()
        loss = (-delta.clip(upper=0)).rolling(period).mean()
        rs = gain / loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    @staticmethod
    def macd(df: pd.DataFrame, fast=12, slow=26, signal=9) -> Tuple[pd.Series, pd.Series, pd.Series]:
        ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
        ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def bollinger_bands(df: pd.DataFrame, period=20, std_dev=2) -> Tuple[pd.Series, pd.Series, pd.Series]:
        sma = df["close"].rolling(period).mean()
        std = df["close"].rolling(period).std()
        return sma + std_dev * std, sma, sma - std_dev * std

    @staticmethod
    def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """Average Directional Index — measures trend strength."""
        high, low, close = df["high"], df["low"], df["close"]
        plus_dm = high.diff().clip(lower=0)
        minus_dm = (-low.diff()).clip(lower=0)
        # Zero out where the other direction is larger
        plus_dm[plus_dm < minus_dm] = 0
        minus_dm[minus_dm < plus_dm] = 0

        tr = pd.concat([
            high - low,
            (high - close.shift()).abs(),
            (low - close.shift()).abs()
        ], axis=1).max(axis=1)

        atr_s = tr.rolling(period).mean()
        plus_di = 100 * (plus_dm.rolling(period).mean() / atr_s)
        minus_di = 100 * (minus_dm.rolling(period).mean() / atr_s)
        dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
        return dx.rolling(period).mean()

    @staticmethod
    def ema(series: pd.Series, period: int) -> pd.Series:
        return series.ewm(span=period, adjust=False).mean()

    @staticmethod
    def support_resistance(df: pd.DataFrame, lookback: int = 20) -> Tuple[float, float]:
        recent = df.tail(lookback)
        return recent["low"].min(), recent["high"].max()

    @staticmethod
    def volume_sma(df: pd.DataFrame, period: int = 20) -> pd.Series:
        return df["volume"].rolling(period).mean()


# ─────────────────────────────────────────────
# Market Regime Detector
# ─────────────────────────────────────────────
class RegimeDetector:
    ADX_TREND_THRESHOLD = 25  # ADX > 25 = trending

    @staticmethod
    def detect(df: pd.DataFrame) -> str:
        """
        Returns 'TRENDING' or 'RANGING' based on ADX.
        Also checks EMA alignment as secondary confirmation.
        """
        ta = TechnicalAnalysis
        adx_series = ta.adx(df)
        adx_val = adx_series.iloc[-1]

        ema20 = ta.ema(df["close"], 20).iloc[-1]
        ema50 = ta.ema(df["close"], 50).iloc[-1]
        ema200 = ta.ema(df["close"], 200).iloc[-1]
        ema_aligned = (ema20 > ema50 > ema200) or (ema20 < ema50 < ema200)

        if adx_val > RegimeDetector.ADX_TREND_THRESHOLD and ema_aligned:
            return "TRENDING"
        return "RANGING"


# ─────────────────────────────────────────────
# Confluence Signal Scorer
# ─────────────────────────────────────────────
class SignalScorer:
    """
    Scores each potential trade 0–11 based on aligned signals.
    Minimum score of 7 required to place a trade.

    Signal weights (total possible = 11):
      TRENDING regime:
        - EMA alignment (20/50/200)     : 2.0
        - MACD crossover + histogram    : 2.0
        - Price above/below key EMA     : 1.5
        - ADX strength (>30)            : 1.0
        - Volume confirmation (1.5x)    : 2.0
        - RSI not overbought/oversold   : 1.5
        - 63-day Rate of Change         : 1.0

      RANGING regime:
        - RSI extreme (< 35 or > 65)    : 2.5
        - Bollinger Band touch/pierce   : 2.0
        - Support/resistance proximity  : 2.0
        - Volume confirmation (1.5x)    : 2.0
        - MACD divergence               : 1.5
    """

    MIN_SCORE = MIN_SCORE_TREND
    VOLUME_MULTIPLIER = 1.5

    @staticmethod
    def score_trending(
        df: pd.DataFrame,
        symbol: Optional[str] = None,
        macro_signals: Optional[dict] = None,
    ) -> Tuple[float, str, List[str]]:
        """Returns (score, direction, signals_triggered).

        ``symbol`` and ``macro_signals`` are optional. When ``macro_signals``
        (a macro_sentinel signal block, as produced by
        ``macro_sentinel.get_signal_block``) is supplied, up to +2.5 of
        deterministic macro-source bonuses are added on top of the 11.0
        technical ceiling — see the "Macro sentinel signal bonuses" block at
        the end of this function. Omitting them preserves the legacy
        technical-only score, so callers that lack macro context (e.g. live
        position re-scoring) are unaffected.

        Pre-flight: refuses to emit an EMA-stack-based direction when the
        DataFrame has fewer than ``MIN_HISTORY_FOR_EMA200`` daily bars
        (post-2026-05-28 JPM-short bug). Also cross-checks EMA200 stability
        against the most recent 250 bars — a >1% divergence means the long-
        window EMA is still warm-up-anchored and the stack signal is unsafe.
        Any unverifiable indicator path caps the emitted score at 7.0 so it
        cannot trigger the high-conviction Opus escalation.
        """
        ta = TechnicalAnalysis
        score = 0.0
        signals = []
        direction = None

        # ── EMA200 history guard ────────────────────────────────────────
        # pandas ewm(span=200, adjust=False) on a short series stays anchored
        # to the first close; the resulting "EMA200" is a numerical artifact,
        # not a 200-period exponential moving average. Refuse to emit a
        # stack-based direction signal when warm-up history is insufficient.
        bars = len(df)
        if bars < MIN_HISTORY_FOR_EMA200:
            logger.warning(
                f"score_trending: only {bars} daily bars — EMA200 will be "
                f"warm-up-anchored, stack-based direction signal suppressed. "
                f"(need {MIN_HISTORY_FOR_EMA200}+ bars; see load_daily_bars)"
            )
            return 0.0, "NONE", []

        close = df["close"].iloc[-1]
        ema20 = ta.ema(df["close"], 20).iloc[-1]
        ema50 = ta.ema(df["close"], 50).iloc[-1]
        ema200_full = ta.ema(df["close"], 200).iloc[-1]
        # Cross-check: recompute EMA200 from only the last 250 bars. If the
        # warm-up window is sufficient, both estimates converge. Material
        # divergence => the longer series is still moving toward its true
        # long-run mean and the stack signal cannot be trusted.
        ema200_short = ta.ema(df["close"].tail(min(bars, 250)), 200).iloc[-1]
        ema200_drift = abs(ema200_full - ema200_short) / max(abs(ema200_short), 1e-9)
        ema200_unstable = ema200_drift > EMA200_ARTIFACT_TOLERANCE_PCT
        if ema200_unstable:
            logger.warning(
                f"score_trending: EMA200 instability — full={ema200_full:.2f} "
                f"vs 250-bar={ema200_short:.2f} (drift {ema200_drift:.2%} > "
                f"{EMA200_ARTIFACT_TOLERANCE_PCT:.0%}). Stack direction may be "
                f"artifact; capping score <= 7.0."
            )

        ema200 = ema200_full

        # EMA alignment
        if ema20 > ema50 > ema200:
            score += 2.0
            direction = "BUY"
            signals.append("EMA bullish alignment (20>50>200)")
        elif ema20 < ema50 < ema200:
            score += 2.0
            direction = "SELL"
            signals.append("EMA bearish alignment (20<50<200)")

        if direction is None:
            return 0.0, "NONE", []

        # MACD
        macd_line, sig_line, hist = ta.macd(df)
        prev_hist = hist.iloc[-2]
        curr_hist = hist.iloc[-1]
        # Histogram sign gate added 2026-06-03: aligns live scorer with backtester
        # (_build_swing_calendar line 1138-1139 requires mh > 0 for BUY; live scorer
        # previously awarded +2.0 for rising-from-negative histogram, which the
        # validated backtest definition rejects). Correctness fix — not a KAIZEN param.
        if direction == "BUY" and macd_line.iloc[-1] > sig_line.iloc[-1] and curr_hist > 0 and curr_hist > prev_hist:
            score += 2.0
            signals.append("MACD bullish crossover + rising histogram")
        elif direction == "SELL" and macd_line.iloc[-1] < sig_line.iloc[-1] and curr_hist < 0 and curr_hist < prev_hist:
            score += 2.0
            signals.append("MACD bearish crossover + falling histogram")

        # Price vs key EMA
        if direction == "BUY" and close > ema50:
            score += 1.5
            signals.append("Price above EMA50")
        elif direction == "SELL" and close < ema50:
            score += 1.5
            signals.append("Price below EMA50")

        # ADX strength
        adx_val = ta.adx(df).iloc[-1]
        if adx_val > 30:
            score += 1.0
            signals.append(f"Strong ADX ({adx_val:.1f} > 30)")

        # Volume
        vol_sma = ta.volume_sma(df).iloc[-1]
        curr_vol = df["volume"].iloc[-1]
        if curr_vol >= vol_sma * SignalScorer.VOLUME_MULTIPLIER:
            score += 2.0
            signals.append(f"Volume confirmation ({curr_vol/vol_sma:.1f}x avg)")

        # RSI filter (avoid chasing extremes)
        rsi_val = ta.rsi(df).iloc[-1]
        if direction == "BUY" and 45 <= rsi_val <= 70:
            score += 1.5
            signals.append(f"RSI healthy for longs ({rsi_val:.1f})")
        elif direction == "SELL" and 30 <= rsi_val <= 55:
            score += 1.5
            signals.append(f"RSI healthy for shorts ({rsi_val:.1f})")

        # 63-day Rate of Change — rewards sustained multi-month trends (weight 1.0)
        if len(df) >= 64:
            roc_63 = (df["close"].iloc[-1] - df["close"].iloc[-64]) / df["close"].iloc[-64]
            if direction == "BUY" and roc_63 > 0:
                score += 1.0
                signals.append(f"63-day ROC positive ({roc_63:.1%}) — sustained uptrend")
            elif direction == "SELL" and roc_63 < 0:
                score += 1.0
                signals.append(f"63-day ROC negative ({roc_63:.1%}) — sustained downtrend")

        # ── PEAD bonus (+0.5 on a BUY) ──────────────────────────────────────
        # Post-Earnings-Announcement Drift: a stock still in an uptrend that had
        # a strong positive earnings reaction (>=5% single-session gain on >=2x
        # volume) in the last 10 trading days continues drifting up. Detected
        # from price/volume (no external earnings feed → never goes dark when
        # yfinance is down). Event-study validated: OOS 5d forward edge +0.80%
        # (t=+4.35) vs a plain-uptrend baseline, robust out to 20d. The exact
        # entries this +0.5 newly admits (additive score lifted [7.30,7.80)->
        # >=7.80) are themselves positive-EV: OOS 5d +0.24% (t=+2.25), on par
        # with the existing live BUY book. See swing_signals.py, _pead_marginal.py
        # and agents/agent_night_queue.md (NIGHT_REVIEW_PEAD). Applied only to
        # BUYs and BEFORE the EMA200-instability cap so a degraded-data path
        # still clamps to 7.0.
        if direction == "BUY":
            try:
                import swing_signals as _swing_sig
                if _swing_sig.pead_active(df):
                    score += _swing_sig.PEAD_BONUS
                    signals.append("PEAD: recent earnings-reaction drift +0.5")
                # Analyst-upgrade cluster (flag-gated OFF by default; unvalidated
                # — queued for live forward-test before activation).
                if _swing_sig.analyst_cluster_active(symbol or ""):
                    score += _swing_sig.ANALYST_CLUSTER_BONUS
                    signals.append("Analyst upgrade cluster +0.5")
            except Exception as _sig_err:
                logger.debug(f"swing_signals bonus skipped: {_sig_err}")

        # ── Macro sentinel signal bonuses (5 sources, +0.5 each, max +2.5) ──
        # Mirror the 5 macro_sentinel fields already surfaced to the LLM via
        # macro_sentinel.get_signal_block(): short_interest, analyst_ratings,
        # credit_regime, iv_rank, fed_communications. Each contributes a
        # deterministic +0.5 when its condition is bullish/supportive, lifting
        # the technical 11.0 ceiling to 13.5. Per-symbol sources are looked up
        # by `symbol`; credit_regime and fed_communications are market-wide.
        # Applied BEFORE the EMA200-instability cap below so a degraded-data
        # path still clamps to 7.0 and cannot ride these bonuses into the Opus
        # high-conviction escalation. Skipped entirely when no macro block is
        # supplied (legacy technical-only behaviour).
        if macro_signals:
            sym_key = (symbol or "").upper()
            macro_bonus = 0.0

            def _sym_entry(block_key: str) -> Optional[dict]:
                per_sym = (macro_signals.get(block_key) or {}).get("symbols", {})
                return per_sym.get(sym_key) or per_sym.get(symbol)

            # 1. short_interest — crowded short = contrarian squeeze fuel (bullish)
            si_entry = _sym_entry("short_interest")
            if si_entry and si_entry.get("signal") == "ELEVATED_SHORT_PRESSURE":
                macro_bonus += 0.5
                signals.append("Macro: elevated short pressure (squeeze fuel) +0.5")

            # 2. analyst_ratings — net upgrade / improving buy-share consensus
            ar_entry = _sym_entry("analyst_ratings")
            if ar_entry and ar_entry.get("signal") == "POSITIVE_REVISION":
                macro_bonus += 0.5
                signals.append("Macro: positive analyst revisions +0.5")

            # 3. credit_regime — spreads normal / not distressed (market-wide).
            # Require a populated panel ("vix" key present) so the bare failure
            # default {"regime":"NEUTRAL"} does not award a fail-open bonus.
            cr = macro_signals.get("credit_regime") or {}
            if "vix" in cr and cr.get("regime") != "RISK_OFF":
                macro_bonus += 0.5
                signals.append(f"Macro: credit regime {cr.get('regime')} (not distressed) +0.5")

            # 4. iv_rank — moderate IV (not HIGH_IV fear, not LOW_IV complacency).
            # Require a ranked reading (iv_rank not None) so a BOOTSTRAPPING
            # symbol (also signal==NEUTRAL) does not earn the bonus.
            ivr_entry = _sym_entry("iv_rank")
            if ivr_entry and ivr_entry.get("signal") == "NEUTRAL" \
                    and ivr_entry.get("iv_rank") is not None:
                macro_bonus += 0.5
                signals.append(f"Macro: moderate IV rank ({ivr_entry.get('iv_rank')}) +0.5")

            # 5. fed_communications — neutral-to-dovish tone (market-wide).
            # Require a real parse ("hawkish_hits" key present) so the bare
            # failure default {"net_tone":"NEUTRAL"} does not award a bonus.
            fed = macro_signals.get("fed_communications") or {}
            if "hawkish_hits" in fed and fed.get("net_tone") in ("NEUTRAL", "DOVISH"):
                macro_bonus += 0.5
                signals.append(f"Macro: fed tone {fed.get('net_tone')} +0.5")

            if macro_bonus:
                score += macro_bonus

        # EMA200-instability cap (post-2026-05-28 JPM-short fix). If the
        # warm-up window cross-check above flagged the EMA200 as unstable,
        # cap the final score at 7.0 — below the Opus high-conviction
        # escalation threshold (9.0) and at the SWING trend minimum
        # threshold so a degraded data path cannot win a SELL or BUY.
        if ema200_unstable and score > 7.0:
            signals.append(f"EMA200 unstable: cap 7.0 (raw {score:.1f})")
            score = 7.0

        return score, direction, signals

    @staticmethod
    def score_ranging(df: pd.DataFrame) -> Tuple[float, str, List[str]]:
        """Returns (score, direction, signals_triggered).

        Requires at least ``MIN_HISTORY_FOR_EMA200`` daily bars so RSI(14),
        BB(20), support/resistance and volume_sma(20) are not still in
        warm-up. Same guard as score_trending — degraded data paths cannot
        emit high-conviction signals (see 2026-05-28 JPM autopsy).
        """
        ta = TechnicalAnalysis
        score = 0.0
        signals = []
        direction = None

        if len(df) < MIN_HISTORY_FOR_EMA200:
            logger.warning(
                f"score_ranging: only {len(df)} daily bars — indicators in warm-up, "
                f"refusing to emit direction. (need {MIN_HISTORY_FOR_EMA200}+)"
            )
            return 0.0, "NONE", []

        close = df["close"].iloc[-1]
        rsi_val = ta.rsi(df).iloc[-1]
        upper_bb, mid_bb, lower_bb = ta.bollinger_bands(df)
        support, resistance = ta.support_resistance(df)
        vol_sma = ta.volume_sma(df).iloc[-1]
        curr_vol = df["volume"].iloc[-1]

        # RSI extreme
        if rsi_val <= 35:
            score += 2.5
            direction = "BUY"
            signals.append(f"RSI oversold ({rsi_val:.1f})")
        elif rsi_val >= 65:
            score += 2.5
            direction = "SELL"
            signals.append(f"RSI overbought ({rsi_val:.1f})")
        else:
            return 0.0, "NONE", []

        # Bollinger Band touch
        if direction == "BUY" and close <= lower_bb.iloc[-1] * 1.01:
            score += 2.0
            signals.append("Price at/below lower Bollinger Band")
        elif direction == "SELL" and close >= upper_bb.iloc[-1] * 0.99:
            score += 2.0
            signals.append("Price at/above upper Bollinger Band")

        # Support/resistance proximity (within 1%)
        if direction == "BUY" and abs(close - support) / close <= 0.01:
            score += 2.0
            signals.append(f"At support level ({support:.2f})")
        elif direction == "SELL" and abs(close - resistance) / close <= 0.01:
            score += 2.0
            signals.append(f"At resistance level ({resistance:.2f})")

        # Volume
        if curr_vol >= vol_sma * SignalScorer.VOLUME_MULTIPLIER:
            score += 2.0
            signals.append(f"Volume confirmation ({curr_vol/vol_sma:.1f}x avg)")

        # MACD divergence (price at extreme but MACD reversing)
        macd_line, sig_line, hist = ta.macd(df)
        prev_hist = hist.iloc[-2]
        curr_hist = hist.iloc[-1]
        if direction == "BUY" and curr_hist > prev_hist:
            score += 1.5
            signals.append("MACD histogram turning up (bullish divergence)")
        elif direction == "SELL" and curr_hist < prev_hist:
            score += 1.5
            signals.append("MACD histogram turning down (bearish divergence)")

        return score, direction, signals


# ─────────────────────────────────────────────
# Earnings Blackout Checker
# ─────────────────────────────────────────────
class EarningsChecker:
    BLACKOUT_DAYS = 5

    @staticmethod
    def is_near_earnings(symbol: str) -> bool:
        """
        Returns True if earnings are within BLACKOUT_DAYS days.
        Uses yfinance calendar (swap for a more reliable data source in production).
        """
        try:
            ticker = yf.Ticker(symbol)
            cal = ticker.calendar
            if cal is None or cal.empty:
                return False
            earnings_date = cal.iloc[0].get("Earnings Date")
            if earnings_date is None:
                return False
            days_away = abs((pd.Timestamp(earnings_date).date() - date.today()).days)
            if days_away <= EarningsChecker.BLACKOUT_DAYS:
                logger.info(f"{symbol}: Earnings in {days_away} days — skipping.")
                return True
        except Exception as e:
            logger.debug(f"is_near_earnings: check failed for {symbol}: {e}")
        return False

    @staticmethod
    def is_near_earnings(symbol: str) -> bool:
        """
        Returns True if earnings are within BLACKOUT_DAYS days.
        Uses yfinance calendar (swap for a more reliable data source in production).
        Result is cached per (symbol, day) — see prefetch_earnings() to warm it.
        """
        EarningsChecker._roll_day()
        cached = EarningsChecker._cache.get(symbol)
        if cached is not None:
            return cached
        result = EarningsChecker._compute(symbol)
        EarningsChecker._cache[symbol] = result
        return result

    @staticmethod
    def prefetch_earnings(symbols: List[str], max_workers: int = 12) -> int:
        """Warm the day-cache for many symbols concurrently. The yfinance
        calendar fetch is network-bound, so a thread pool overlaps the latency.
        Returns the number of symbols freshly computed this call.
        """
        EarningsChecker._roll_day()
        todo = [s for s in symbols if s not in EarningsChecker._cache]
        if not todo:
            return 0

        def _warm(sym):
            return sym, EarningsChecker._compute(sym)

        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            for sym, res in ex.map(_warm, todo):
                EarningsChecker._cache[sym] = res
        return len(todo)


# ─────────────────────────────────────────────
# Trade Calculator
# ─────────────────────────────────────────────
class TradeCalculator:
    MIN_RR = 2.0

    @staticmethod
    def calculate(
        entry: float,
        direction: str,
        atr: float,
        equity: float,
        symbol: str = "",
        score: float = 0.0,
    ) -> Optional[Dict]:
        """
        Returns trade levels and position size.
        Change 2: hard stop at 1.5x ATR(14), no band clamp.
        Change 4: score-weighted risk% (7.5–8→1.5%, 8–8.5→2.0%, 8.5+→2.5%).
        Targets are fixed %: PARTIAL_TARGET (default 5%) partial, FULL_TARGET (default 15%) full.
        """
        if atr / entry > MAX_ATR_PCT:
            logger.info(f"ATR too wide ({atr/entry:.2%}) — trade rejected.")
            return None

        # Change 2: 1.5x ATR hard stop (validated OOS PF improvement)
        stop_dist = SWING_STOP_ATR_MULT * atr

        # Bug-1 guard (2026-06-10 SPY $0.02 / BAC $0.00 stop autopsy): a NaN /
        # zero / near-zero ATR (degenerate, forward-filled, or not-yet-loaded
        # data at the open) collapses the stop onto the entry, so the first tick
        # stops the position out. A near-zero-but-positive ATR also sails past
        # the rr>=MIN_RR guard below (the tiny risk makes rr enormous) instead
        # of being rejected. Floor the stop distance at MIN_STOP_PCT of price
        # and never allow a zero/NaN stop. `not (stop_dist > 0)` catches NaN
        # (NaN>0 is False) as well as zero/negative.
        min_stop_dist = MIN_STOP_PCT * entry
        if not (stop_dist > 0) or stop_dist < min_stop_dist:
            logger.warning(
                f"{symbol or '?'}: computed stop_dist={stop_dist!r} "
                f"({SWING_STOP_ATR_MULT}*ATR, ATR={atr!r}) is non-positive or "
                f"< {MIN_STOP_PCT:.2%} of price (${min_stop_dist:.4f}) — "
                f"flooring stop_dist to ${min_stop_dist:.4f}. Check upstream "
                f"data freshness (Stooq/ATR load at the open)."
            )
            stop_dist = min_stop_dist

        if direction == "BUY":
            stop_loss  = entry - stop_dist
            partial_tp = entry * (1 + PARTIAL_TARGET)
            full_tp    = entry * (1 + FULL_TARGET)
        else:
            stop_loss  = entry + stop_dist
            partial_tp = entry * (1 - PARTIAL_TARGET)
            full_tp    = entry * (1 - FULL_TARGET)

        risk_per_share   = abs(entry - stop_loss)
        reward_per_share = abs(full_tp - entry)
        rr = reward_per_share / risk_per_share if risk_per_share > 0 else 0

        if rr < TradeCalculator.MIN_RR:
            logger.info(f"R/R too low ({rr:.2f}) — trade rejected.")
            return None

        # Change 4: score-weighted position sizing (validated OOS PF improvement)
        if score >= 8.5:
            risk_pct = 0.025
        elif score >= 8.0:
            risk_pct = 0.020
        elif score >= 7.5:
            risk_pct = 0.015
        else:
            risk_pct = 0.010

        shares = int(equity * risk_pct / risk_per_share)
        if shares < 1:
            return None

        return {
            "stop_loss":     round(stop_loss, 2),
            "partial_tp":    round(partial_tp, 2),
            "full_tp":       round(full_tp, 2),
            "position_size": shares,
            "risk_reward":   round(rr, 2),
            "stop_dist_pct": round(stop_dist / entry * 100, 2),
            "risk_pct":      risk_pct,
        }


# ─────────────────────────────────────────────
# Swing Trading Bot
# ─────────────────────────────────────────────
class SwingTradingBot:
    DEFAULT_WATCHLIST = [
        # Large-cap momentum leaders
        "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA",
        # Financials & industrials
        "JPM", "GS", "BAC", "XLF",
        # Energy
        "XOM", "CVX", "XLE",
        # Healthcare
        "UNH", "LLY", "XLV",
        # Semiconductors
        "AMD", "AVGO", "SMH",
        # Consumer discretionary
        "HD", "NKE", "SBUX",
        # Broad market ETFs (regime filters + entries)
        "SPY", "QQQ", "IWM",
    ]

    MAX_POSITIONS = 6   # DEAD constant (ctor default max_positions wins); kept aligned to 6 to avoid confusion — N-039
    CAPITAL_PER_TRADE = 750.0  # Default; overridden by account balance check

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        account_id: str,
        watchlist: Optional[List[str]] = None,
        # N-039 (2026-06-15): account-Sharpe sweep — SWING_MAX=6 dominates the
        # prior 5 on ALL axes (acct Sharpe 0.58->0.89, acct MDD -36.2%->-30.8%,
        # CAGR 6.3%->11.5%) and unblocks high-conviction entries (QQQ/LUV/SMH/DAL).
        # 8/10/12 do NOT improve further (response is non-monotonic). See
        # agents/agent_quant_log.md NIGHT_REVIEW_MAXPOS. Restart required to apply.
        max_positions: int = 6,
        capital_per_trade: float = 750.0,
    ):
        self.api = SchwabAPI(client_id, client_secret, account_id)
        self.ta = TechnicalAnalysis()
        self.watchlist = watchlist or self.DEFAULT_WATCHLIST
        self.max_positions = max_positions
        self.capital_per_trade = capital_per_trade
        self.open_positions: Dict[str, Position] = {}
        self.is_running = False
        self.equity = capital_per_trade
        self.broker = broker.get_broker(starting_equity=self.equity)
        # Dispatch kill-switch: clear any stale halt file so a restart always
        # restores normal order flow (requirement: feat(safety) kill-switch).
        if os.path.exists(_ORDER_HALT_PATH):
            os.remove(_ORDER_HALT_PATH)
            logger.info("ORDER_HALT file cleared on startup — order flow restored.")
        # Purge phantom BP reservations against live broker state before trading.
        self._reconcile_bp_ledger()
        # Hydrate the in-memory position book from live /v2/positions so the
        # duplicate-entry guard sees existing holdings on the very first scan
        # after a restart (un-hydrated book caused AAPL to re-fire 21x/16x).
        self._hydrate_open_positions()
        # Options and extended layers (PAPER mode only — fail gracefully)
        _options_broker = AlpacaOptionsBroker()
        self.moonshot = MoonshotLayer(_options_broker, lambda: self.equity)
        self.wheel    = WheelLayer(_options_broker, self.broker, lambda: self.equity)
        self.forex    = ForexLayer(self.broker, lambda: self.equity)
        self.futures  = FuturesLayer(self.broker, lambda: self.equity)
        # SCALP layer — intraday ORB, 20% equity, EOD hard close 3:50 PM ET
        self.scalp    = ScalpLayer(self.broker, lambda: self.equity)
        # HOLD layer positions (longer-term, separate from SWING open_positions)
        self.hold_positions: dict = _load_hold_positions()
        self._hold_spy_bear_streak: int = 0
        # Daily loss circuit-breaker state
        self._today: Optional[date] = None
        self.daily_start_equity: float = 0.0
        self.daily_realized_pnl: float = 0.0
        self.daily_halt: bool = False
        # Recently-opened cooldown: symbol -> unix ts of last entry.
        # Prevents identical-signal double-fires before broker fills propagate.
        self._recently_opened: Dict[str, float] = {}
        # Churn circuit-breaker state: symbol -> list of recent entry unix ts
        # (rolling CHURN_WINDOW_SEC window), and the set of symbols already
        # alerted so the CRITICAL notification fires once per churn episode.
        self._entry_history: Dict[str, List[float]] = {}
        self._churn_alerted: set = set()
        # Same-day re-entry block: any symbol that EXITED today (any exit path —
        # stop, target, veto, dead-money, time-stop) is barred from re-entry for
        # the remainder of the calendar day. Stops the stop-out → immediate
        # re-entry cycling that bled the account (DAL/BAC/GLD 2026-06-11). The
        # date stamp lets scan_market clear the set on a new trading day; the
        # set is also pre-populated from today's exits in trade_log.jsonl so a
        # mid-day restart still honours blocks accrued before the restart.
        self._same_day_exits: set = set()
        self._same_day_exits_date: Optional[date] = date.today()
        try:
            self._load_today_exits()
        except Exception as e:
            logger.warning(f"_load_today_exits at startup failed (non-fatal): {e}")
        # Cached macro biases for the current scan cycle (refreshed per scan).
        self._cycle_macro_biases: Dict[str, str] = {}
        # Full macro_sentinel signal block for the current scan cycle (refreshed
        # per scan). Fed into SignalScorer.score_trending for the 5 deterministic
        # macro-source bonuses (short_interest, analyst_ratings, credit_regime,
        # iv_rank, fed_communications).
        self._cycle_signal_block: Dict = {}
        # Stop-trail performance monitor state (per-symbol, in-memory):
        #   _high_water_marks: best (price, unrealized_pct) seen since position opened
        #   _last_trail_update: unix ts of last trailing-stop update per symbol (30-min guard)
        #   _position_snapshot: last-cycle snapshot used for stop-out autopsy detection
        self._high_water_marks: Dict[str, dict] = {}
        self._last_trail_update: Dict[str, float] = {}
        self._position_snapshot: Dict[str, dict] = {}
        # Intraday trailing stop: per-symbol peak_price (HWM of live price seen
        # this session). Persisted to data/position_peaks.json so a mid-day
        # restart picks up the HWM already accumulated.
        self._intraday_peaks: Dict[str, float] = _load_position_peaks()
        # Symbols that exited via trailing_stop this session and are eligible
        # for same-day re-entry (unlike regular exits, trail re-entry is allowed
        # when score >= MIN_SCORE_TREND and churn breaker permits).
        self._trail_reentry_eligible: set = set()

    # ── Startup: BP Ledger Reconciliation ────────────────────
    def _reconcile_bp_ledger(self) -> None:
        """Purge phantom BP reservations at startup.

        Reads the encumbrance ledger and drops any entry whose order_id is no
        longer an open broker order — the automated form of the manual cleanup
        run on 2026-06-02. Brokers without an open-orders endpoint (SimBroker /
        backtests) are skipped, and any broker error degrades to a no-op so a
        transient API hiccup never blocks startup.

        C-BP-PHANTOM-001 (2026-06-08): Use ``reconcile_safe`` instead of plain
        ``reconcile`` so that a reservation whose *entry* order has already
        filled (and therefore no longer appears in open orders) is never
        cleared while the underlying equity position is still open at the
        broker.  The old behaviour caused a false-phantom removal for XOVR:
        the stop-order encumbrance was keyed on the entry order_id; once that
        order filled it vanished from open-orders, triggering removal and
        allowing an immediate re-entry double position.
        """
        get_open = getattr(self.broker, "get_open_orders", None)
        if not callable(get_open):
            return
        try:
            open_orders = get_open()
            open_ids = [
                o.get("id") for o in (open_orders or []) if isinstance(o, dict)
            ]
            # Build the set of symbols with confirmed open broker positions.
            # These must never be cleared as phantoms even if their associated
            # order is no longer open (e.g. the entry order has already filled).
            confirmed_symbols: set = set()
            try:
                raw_pos = self.broker.get_positions()
                if isinstance(raw_pos, dict):
                    confirmed_symbols = {
                        s.upper()
                        for s, p in raw_pos.items()
                        if p and int(float((p if not isinstance(p, dict) else p.get("qty", 0)) or 0)) != 0
                    }
                elif isinstance(raw_pos, list):
                    for p in raw_pos:
                        sym = (
                            p.get("symbol")
                            or (p.get("instrument") or {}).get("symbol")
                            or ""
                        ).upper()
                        if sym:
                            confirmed_symbols.add(sym)
            except Exception as _pe:
                logger.warning(
                    f"BP ledger reconciliation: could not fetch broker "
                    f"positions for phantom guard — proceeding without "
                    f"position protection: {_pe}"
                )
            removed, skipped_protected = margin_ledger.reconcile_safe(
                open_ids, protected_symbols=confirmed_symbols
            )
        except Exception as e:
            logger.warning(f"BP ledger reconciliation skipped: {e}")
            return
        # Warn for any reservation that would have been wiped but was shielded
        # by a confirmed broker position (the C-BP-PHANTOM-001 scenario).
        for entry in skipped_protected:
            logger.warning(
                f"BP ledger reconciliation: SKIPPED phantom-removal for "
                f"{entry.get('symbol')} (order_id={str(entry.get('order_id',''))[:8]}) "
                f"— broker confirms a non-zero position exists. "
                f"Encumbrance retained. (C-BP-PHANTOM-001)"
            )
        if removed:
            freed = sum(float(r.get("notional", 0.0)) for r in removed)
            syms = ", ".join(sorted({str(r.get("symbol")) for r in removed}))
            logger.info(
                f"BP ledger reconciliation: removed {len(removed)} phantom "
                f"reservation(s) freeing ${freed:,.2f} ({syms})"
            )

    # ── Startup: Hydrate open_positions from live broker ──────
    def _hydrate_open_positions(self) -> None:
        """Rebuild ``self.open_positions`` from live broker equity positions.

        ``open_positions`` is the bot's first-line duplicate-entry guard
        (``scan_symbol`` returns early when ``symbol in self.open_positions``),
        but it lives only in memory and is never persisted, so every NSSM
        restart starts the process with an empty dict. A held equity position
        is then invisible to the guard on the first scan after a restart, and
        the scanner re-enters it — this caused AAPL to re-fire 21x / 16x across
        separate days. Reading ``/v2/positions`` here, before the first scan
        cycle, makes the guard see the live book on cycle 1.

        Only EQUITY positions are mapped. OCC option legs are skipped — those
        are reconciled separately by ``_refresh_active_hedges`` at the top of
        every scan cycle (which already runs before any hedge decision), so
        ``active_hedges.json`` does not need a separate startup hydration.

        Protective levels are reconstructed so the close-based monitor does not
        fire a spurious exit on cycle 1:
          - take-profit (partial/full) are exact functions of ``entry_price``;
          - ``stop_loss`` is taken from the live resting GTC stop leg at the
            broker when one is found (the authoritative protective level), else
            floored to ``_HYDRATE_FALLBACK_STOP_PCT`` of entry. A $0 stop would
            make a short's ``close >= min(stop_loss, grad_trail)`` always true,
            an instant phantom stop-out.
        ``scale_in_done`` is forced True (the true scale-in state is unknown —
        never blindly add to a hydrated position).

        Best-effort and non-blocking: any broker error logs a warning and leaves
        ``open_positions`` untouched (consistent with ``_reconcile_bp_ledger``).
        Never raises. Never places, cancels, or modifies orders.
        """
        try:
            raw = self.broker.get_positions()
        except Exception as e:
            logger.warning(
                f"_hydrate_open_positions: get_positions failed — starting with "
                f"an empty position book (dup-guard relies on the broker-backed "
                f"checks until the first fill): {e}"
            )
            return

        # Normalize dict|list position shape (mirrors _refresh_active_hedges).
        positions: list = []
        if isinstance(raw, dict):
            for sym, p in raw.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw, list):
            positions = list(raw)

        # Index resting stop / take-profit legs by underlying so each hydrated
        # position can adopt its authoritative protective levels and order ids.
        resting_stops: Dict[str, dict] = {}   # symbol -> {price, id}
        resting_tps: Dict[str, dict] = {}      # symbol -> {price, id}
        get_open = getattr(self.broker, "get_open_orders", None)
        if callable(get_open):
            try:
                for o in (get_open() or []):
                    osym = (o.get("symbol")
                            or (o.get("instrument") or {}).get("symbol") or "").upper()
                    if not osym or _OCC_PREFIX_RE.match(osym):
                        continue
                    otype = (o.get("order_type") or o.get("type") or "").lower()
                    if "stop" in otype and osym not in resting_stops:
                        try:
                            resting_stops[osym] = {
                                "price": float(o.get("stop_price") or 0.0),
                                "id": str(o.get("id", "")),
                            }
                        except (TypeError, ValueError):
                            pass
                    elif otype == "limit" and osym not in resting_tps:
                        try:
                            resting_tps[osym] = {
                                "price": float(o.get("limit_price") or 0.0),
                                "id": str(o.get("id", "")),
                            }
                        except (TypeError, ValueError):
                            pass
            except Exception as e:
                logger.debug(
                    f"_hydrate_open_positions: get_open_orders failed — "
                    f"reconstructing stops without live legs: {e}"
                )

        # Build layer map from trade_log so non-SWING positions (FUTURES, SCALP,
        # etc.) are not counted against the SWING position cap (KAIZEN-fix-2026-06-11).
        # Each layer manages its own dup-guard; only SWING positions belong here.
        _trade_log_layers: dict = {}
        try:
            with open(_TRADE_LOG_PATH, encoding="utf-8") as _tl_fh:
                for _raw in _tl_fh:
                    _raw = _raw.strip()
                    if not _raw:
                        continue
                    try:
                        _rec = json.loads(_raw)
                        _sym = (_rec.get("symbol") or "").upper()
                        _act = (_rec.get("action") or "").lower()
                        if _sym and _act == "entry":
                            _trade_log_layers[_sym] = (_rec.get("layer") or "SWING").upper()
                        elif _sym and _act == "exit":
                            _trade_log_layers.pop(_sym, None)
                    except Exception:
                        pass
        except Exception as _tl_e:
            logger.debug(f"_hydrate_open_positions: trade_log layer lookup failed: {_tl_e}")

        # KAIZEN-fix-2026-06-11b: Also read futures_positions.json so positions
        # placed by FuturesLayer (which writes trade_log DURING the first scan,
        # AFTER hydration runs at startup) are still excluded from the SWING book.
        # futures_positions.json is written synchronously at order placement time
        # and therefore reliably reflects live FUTURES positions at startup.
        _futures_pos_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "data", "futures_positions.json"
        )
        try:
            with open(_futures_pos_path, encoding="utf-8") as _fp_fh:
                for _fp_rec in json.load(_fp_fh):
                    _fp_sym = (_fp_rec.get("etf") or _fp_rec.get("symbol") or "").upper()
                    if _fp_sym:
                        _trade_log_layers[_fp_sym] = "FUTURES"
        except Exception as _fp_ex:
            logger.debug(
                f"_hydrate_open_positions: futures_positions.json lookup failed: {_fp_ex}"
            )

        hydrated: list = []
        for p in positions:
            symbol = (p.get("symbol")
                      or (p.get("instrument") or {}).get("symbol") or "").upper()
            if not symbol or _OCC_PREFIX_RE.match(symbol):
                continue  # option legs handled by _refresh_active_hedges
            # Non-SWING layers (FUTURES, SCALP, HOLD, etc.) have their own layer
            # managers with separate position tracking — don't add to open_positions
            # or they inflate the SWING slot count (line 3219 check).
            _pos_layer = _trade_log_layers.get(symbol, "SWING")
            if _pos_layer != "SWING":
                logger.info(
                    f"_hydrate_open_positions: {symbol} is {_pos_layer} layer — "
                    f"skipping swing book (tracked by its own layer manager)"
                )
                continue
            if symbol in self.open_positions:
                continue  # never clobber an already-tracked position
            try:
                qty = int(float(p.get("qty", 0) or 0))
            except (TypeError, ValueError):
                continue
            if qty == 0:
                continue
            side = (p.get("side") or "").lower()
            if side not in ("long", "short"):
                side = "short" if qty < 0 else "long"
            try:
                entry_price = float(p.get("avg_entry_price")
                                    or p.get("entry_price") or 0.0)
            except (TypeError, ValueError):
                entry_price = 0.0
            if entry_price <= 0:
                logger.warning(
                    f"_hydrate_open_positions: {symbol} has non-positive "
                    f"avg_entry_price — cannot reconstruct levels, skipping."
                )
                continue

            action = "BUY" if side == "long" else "SELL"
            if action == "BUY":
                partial_tp = round(entry_price * (1 + PARTIAL_TARGET), 2)
                full_tp = round(entry_price * (1 + FULL_TARGET), 2)
                fallback_stop = round(entry_price * (1 - _HYDRATE_FALLBACK_STOP_PCT), 2)
            else:
                partial_tp = round(entry_price * (1 - PARTIAL_TARGET), 2)
                full_tp = round(entry_price * (1 - FULL_TARGET), 2)
                fallback_stop = round(entry_price * (1 + _HYDRATE_FALLBACK_STOP_PCT), 2)

            stop_leg = resting_stops.get(symbol)
            if stop_leg and stop_leg.get("price", 0.0) > 0:
                stop_loss = round(float(stop_leg["price"]), 2)
                stop_order_id = stop_leg.get("id", "")
            else:
                stop_loss = fallback_stop
                stop_order_id = ""
            tp_leg = resting_tps.get(symbol)
            tp_order_id = tp_leg.get("id", "") if tp_leg else ""

            self.open_positions[symbol] = Position(
                symbol=symbol,
                action=action,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit_partial=partial_tp,
                take_profit_full=full_tp,
                position_size=abs(qty),
                scale_in_done=True,   # unknown true state — never auto-scale a hydrated pos
                fill_status="open",
                stop_order_id=stop_order_id,
                tp_order_id=tp_order_id,
                concentration_exempt=_position_concentration_exempt(symbol),
            )
            hydrated.append(symbol)

        if hydrated:
            logger.info(
                f"Startup position hydration: restored {len(hydrated)} live "
                f"equity position(s) into the dup-guard book: "
                f"{', '.join(sorted(hydrated))}"
            )
        else:
            logger.info(
                "Startup position hydration: no live equity positions to restore."
            )

    # ── Broker Position Lookup ────────────────────────────────
    def _get_existing_position_qty(self, symbol: str) -> Tuple[int, str]:
        """Return (abs_qty, side) for symbol from the broker. side ∈ {'long','short',''}.
        Returns (0, '') if no position found. Returns (-1, 'BROKER_ERROR') when
        broker.get_positions() raises — callers MUST treat -1 as "cannot verify,
        skip entry" to avoid the phantom de-duplication bypass (KAIZEN-015).
        Normalizes across broker shapes:
          - SimBroker:    dict[symbol] → {qty, side, ...}
          - AlpacaBroker: list[{symbol, qty, side, ...}]  (Alpaca qty is signed: negative for shorts)
          - SchwabBroker: list[{instrument:{symbol}, longQuantity, shortQuantity, ...}]
        """
        try:
            raw = self.broker.get_positions()
        except Exception as e:
            logger.warning(
                f"{symbol}: broker.get_positions() failed — returning BROKER_ERROR sentinel "
                f"to prevent phantom de-duplication bypass (KAIZEN-015): {e}"
            )
            return -1, "BROKER_ERROR"

        if isinstance(raw, dict):
            pos = raw.get(symbol)
            if not pos:
                return 0, ""
            q = int(float(pos.get("qty", 0)))
            side = (pos.get("side") or ("short" if q < 0 else "long")).lower()
            return abs(q), side

        if isinstance(raw, list):
            for pos in raw:
                sym = pos.get("symbol") or (pos.get("instrument") or {}).get("symbol", "")
                if sym != symbol:
                    continue
                if "qty" in pos:  # Alpaca shape
                    q = int(float(pos.get("qty", 0)))
                    side = (pos.get("side") or ("short" if q < 0 else "long")).lower()
                    if side not in ("long", "short"):
                        side = "short" if q < 0 else "long"
                    return abs(q), side
                # Schwab shape
                long_q  = int(float(pos.get("longQuantity", 0)))
                short_q = int(float(pos.get("shortQuantity", 0)))
                if short_q > 0:
                    return short_q, "short"
                if long_q > 0:
                    return long_q, "long"

        return 0, ""

    def _load_today_exits(self) -> None:
        """Pre-populate ``_same_day_exits`` from today's exits in trade_log.jsonl.

        An exit record carries ``exit_reason`` (entry records carry
        ``action == "entry"`` and no exit_reason). A symbol that exited today —
        by any path — is barred from same-day re-entry. Called at startup so a
        mid-day restart honours blocks accrued before the restart, and again on
        a new-day reset (a no-op then, since no rows match today yet).
        """
        today_iso = date.today().isoformat()
        if not os.path.exists(_TRADE_LOG_PATH):
            return
        loaded: set = set()
        with open(_TRADE_LOG_PATH, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if rec.get("layer") != "SWING":
                    continue
                if not rec.get("exit_reason"):
                    continue  # not an exit row
                if rec.get("exit_date") == today_iso:
                    sym = rec.get("symbol")
                    if sym:
                        loaded.add(sym)
        if loaded:
            self._same_day_exits |= loaded
            logger.info(
                f"Same-day re-entry block: pre-loaded {len(loaded)} symbol(s) "
                f"that already exited today: {', '.join(sorted(loaded))}"
            )

    def _duplicate_entry_blocked(self, symbol: str, action: str) -> bool:
        """Pre-placement duplicate-entry guard (Bug-2, 2026-06-10).

        The existing de-dup layers (the in-memory ``open_positions`` set, the
        ``_recently_opened`` cooldown, the churn breaker, and
        ``_get_existing_position_qty``) only see FILLED positions and in-memory
        session state. Between placing a bracket order and its fill — or after a
        restart that wipes the in-memory state — a fresh scan sees no position
        and re-enters, producing the JPM 102+102 / BAC 3x / XOVR 2x stacks.

        Block the entry for this cycle when:
          * a SAME-SIDE order is already working at the broker for this symbol
            (the pending-fill race — orders live at the broker so this also
            covers the post-restart case), or
          * a BP reservation exists for the symbol with NO counted position yet
            (an in-flight bracket the open-orders list hasn't surfaced), or
          * the open-orders lookup fails (fail-safe: skip rather than duplicate,
            consistent with the KAIZEN-015 phantom-bypass guard).

        Opposite-side working orders (a long's protective stop / take-profit
        legs are SELL orders) do NOT block, so the documented scale-in top-up
        still works. Every block is logged with the ``duplicate_entry_blocked``
        tag. Never places or cancels orders.
        """
        want = "buy" if str(action).upper() == "BUY" else "sell"
        try:
            open_orders = self.broker.get_open_orders() or []
        except Exception as e:
            logger.warning(
                f"duplicate_entry_blocked {symbol}: get_open_orders failed "
                f"({e}) — blocking {action} entry fail-safe to avoid a duplicate."
            )
            return True

        for o in open_orders:
            osym = o.get("symbol") or (o.get("instrument") or {}).get("symbol", "")
            if osym != symbol:
                continue
            oside = (o.get("side") or "").lower()
            if not oside:  # Schwab leg shape uses 'instruction' (BUY/SELL_SHORT…)
                instr = (o.get("instruction") or "").lower()
                oside = "buy" if instr.startswith("buy") else ("sell" if instr.startswith("sell") else "")
            if oside == want:
                logger.warning(
                    f"duplicate_entry_blocked {symbol}: same-side ({oside}) order "
                    f"already working (id={o.get('id', '?')}, "
                    f"status={o.get('status', '?')}) — skipping {action} entry "
                    f"this cycle to avoid a duplicate/oversized position."
                )
                return True

        # In-flight bracket: BP reserved but no counted position yet (the
        # open-orders list may lag the reservation, or a restart landed
        # mid-flight). A reservation alongside a live position is a normal
        # protective-stop encumbrance for a scale-in top-up — do not block that.
        try:
            qty, _side = self._get_existing_position_qty(symbol)
        except Exception:
            qty = 0
        if qty == 0 and margin_ledger.symbol_encumbered(symbol):
            logger.warning(
                f"duplicate_entry_blocked {symbol}: active BP reservation with "
                f"no counted position — an in-flight bracket exists; skipping "
                f"{action} entry this cycle."
            )
            return True

        return False

    # ── Entry Gate: Timing Check ──────────────────────────────
    @staticmethod
    def _is_valid_trading_time() -> bool:
        """Block entries within 30 min of open (9:30) or close (16:00) ET."""
        try:
            from zoneinfo import ZoneInfo
            now = datetime.now(ZoneInfo("America/New_York"))
        except Exception:
            now = datetime.now()  # fallback
        hour, minute = now.hour, now.minute
        total_min = hour * 60 + minute
        market_open = 9 * 60 + 30
        market_close = 16 * 60

        # LIVE_ATTR_2026-06-15: 10:00 entries lost -$948; 10:30+ gained +$12
        too_early = total_min < market_open + 60
        too_late = total_min > market_close - 30
        weekend = now.weekday() >= 5

        return not (too_early or too_late or weekend)

    # ── Concentration: is the name priceable at all? ──────────
    @staticmethod
    def _min_lot_exceeds_cap(price: float, equity: float) -> bool:
        """True when a single minimum round lot (``MIN_LOT_SHARES``) already
        costs more than the concentration cap allows at this price — i.e. the
        name cannot be entered at ANY round-lot size on the current account.

        This is the unpriceable-at-any-lot test shared by the pre-sizing entry
        filter (``scan_symbol``) and the post-sizing concentration guard (the
        entry loop). It exists because index ETFs (SPY/QQQ) at index prices
        cost >$75K for one 100-share lot, which on a ~$100K account is ~76% of
        equity — far past the 20% cap — so no valid entry can ever be sized.
        Letting such a name through produced an oversized hedged leg whose
        break-even stop filled instantly and stranded the protective put
        (2026-06-04 SPY put orphan). Returns False for non-positive inputs so a
        bad price/equity read never blocks an otherwise-valid entry.
        """
        if price <= 0 or equity <= 0:
            return False
        return MIN_LOT_SHARES * price > CONCENTRATION_CAP_PCT * equity

    @staticmethod
    def _dollar_min_lot_shares(price: float, equity: float) -> int:
        """Smallest un-hedged entry lot, in whole shares, worth at least
        ``max(MIN_LOT_VALUE_PCT * equity, MIN_LOT_VALUE_USD)`` at *price*.

        Replaces the implicit 100-share minimum for names that do not require a
        hedge, so high-priced tickers (JPM ~$310) enter a small, cap-respecting
        lot instead of being forced to a 100-share lot that busts the 20%
        concentration cap. Returns at least 1 share for any positive price;
        returns 0 for a non-positive price/equity so a bad read never invents a
        position out of thin air.
        """
        if price <= 0 or equity <= 0:
            return 0
        min_value = max(MIN_LOT_VALUE_PCT * equity, MIN_LOT_VALUE_USD)
        return max(1, int(min_value / price))

    # ── Core Scan ────────────────────────────────────────────
    def scan_symbol(
        self,
        symbol: str,
        equity: float,
        spy_bull: bool = True,
    ) -> Optional[TradeSignal]:
        """Full analysis pipeline for one symbol (trending-only, v2.1 config)."""
        if symbol in self.open_positions:
            return None

        if EarningsChecker.is_near_earnings(symbol):
            return None

        if hasattr(self.broker, "is_tradable") and not self.broker.is_tradable(symbol):
            logger.info(f"{symbol}: not tradable / delisted on broker — skipped.")
            return None

        raw_df = self.api.get_market_data(symbol)
        df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
        if df is None:
            return None

        # Trending-only: skip RANGING bars entirely
        regime = RegimeDetector.detect(df)
        if regime != "TRENDING":
            logger.info(f"{symbol}: RANGING regime — skipped.")
            return None

        score, direction, signals = SignalScorer.score_trending(
            df, symbol=symbol, macro_signals=getattr(self, "_cycle_signal_block", None)
        )
        if direction == "NONE":
            return None

        # Macro agent gate (hard veto + confirmation bonus). Uses the macro
        # log's last-48h directional bias on this symbol:
        #   - bias contradicts direction        -> hard veto, block the entry
        #   - bias agrees with direction         -> +0.5 confirmation bonus
        #   - NO bias on record (untagged symbol) -> NEUTRAL: allow, but WARN.
        # The veto is symmetric (see _macro_gate_decision): a bullish bias
        # blocks SHORT entries just as a bearish bias blocks LONG entries, so
        # we can no longer short into a bullish tape on a tagged symbol.
        # Untagged symbols (e.g. a ticker freshly added to watchlist.json that
        # macro has never evaluated) are allowed through as NEUTRAL rather than
        # blocked, but emit a WARNING so the macro blind spot stays visible.
        # Coordinator sign-off Jun 10 2026 to make contradiction a hard block.
        macro_biases = getattr(self, "_cycle_macro_biases", {}) or {}
        macro_bias = macro_biases.get(symbol)
        macro_verdict = _macro_gate_decision(direction, macro_bias)
        if macro_verdict == "veto":
            logger.info(
                f"{symbol}: macro_veto — {macro_bias} bias contradicts {direction}. Entry blocked."
            )
            return None
        elif macro_verdict == "confirm":
            score += 0.5
            signals = list(signals) + [f"macro_confirmation_{macro_bias}"]
            logger.info(
                f"{symbol}: macro confirmation +0.5 ({macro_bias} bias aligns with {direction})"
            )
        else:  # "untagged" — no macro bias on record
            logger.warning(
                f"{symbol}: macro_untagged — no macro bias on record; treating as "
                f"NEUTRAL and allowing {direction} entry (macro layer has not "
                f"evaluated this symbol)."
            )

        # Effective threshold with contrarian/execution bumps
        c_bump = contrarian_monitor.contrarian_threshold_bump(symbol, 0)
        e_bump = execution_score.execution_threshold_bump(symbol)
        effective_threshold = MIN_SCORE_TREND + c_bump + e_bump
        if score < effective_threshold:
            logger.info(
                f"{symbol}: Score {score:.1f} < threshold {effective_threshold:.2f} "
                f"(base {MIN_SCORE_TREND} + c+{c_bump:.2f} + e+{e_bump:.2f}) — skipped."
            )
            return None

        # SPY compound filter: only BUY when market is bull, only SELL when bear
        if direction == "BUY" and not spy_bull:
            logger.debug(f"{symbol}: BUY blocked — SPY not in bull regime.")
            return None

        entry   = df["close"].iloc[-1]
        # Bug-1 fix: never let a NaN/zero/near-zero 14d ATR collapse the stop
        # onto the entry. robust_atr falls back to the 5d ATR, then a price
        # floor, and logs the data state when the primary ATR is unusable.
        atr_val = TechnicalAnalysis.robust_atr(df, entry)

        # Defensive: reject sub-$5 entries regardless of confluence score.
        if entry < MIN_PRICE:
            logger.info(f"{symbol}: price {entry:.2f} < MIN_PRICE {MIN_PRICE} — skipped.")
            return None

        # ── Pre-sizing concentration filter ──────────────────────────────────
        # Only block entries where EVEN ONE SHARE exceeds the concentration
        # cap — i.e., price > CONCENTRATION_CAP_PCT * equity.  The prior
        # min-lot (100-share) check permanently blocked high-priced names like
        # EQIX ($1,104/sh) whose risk-based sizing would be ~17 sh (well within
        # the cap), but whose 100-sh round-lot requirement triggered the old
        # guard (C-030/C-P-060 fix, 2026-06-04).  The downstream notional-cap
        # at sizing time (notional_cap_shares) handles right-sizing to ≤20%
        # equity for any name that passes this filter.
        _max_enterable_shares = (
            int(float(equity) * CONCENTRATION_CAP_PCT / float(entry))
            if float(entry) > 0 else 0
        )
        if _max_enterable_shares < 1:
            _cap_notional = CONCENTRATION_CAP_PCT * float(equity)
            logger.info(
                f"ENTRY_SKIP: {symbol} single share ${float(entry):,.2f} "
                f"exceeds concentration cap ${_cap_notional:,.2f} "
                f"({CONCENTRATION_CAP_PCT:.0%} of equity ${float(equity):,.2f}) "
                f"at current account size — not enterable."
            )
            return None

        levels = TradeCalculator.calculate(entry, direction, atr_val, equity, symbol, score=score)
        if levels is None:
            return None

        # Scale-in: enter at half position; second half added after 3-day confirmation
        full_shares = levels["position_size"]

        # ── Existing-position adjustment ─────────────────────────────────────
        # If the broker already holds shares of this symbol (from a prior run,
        # manual order, or earlier scale-in not tracked in self.open_positions),
        # factor them into sizing so the COMBINED position respects the risk and
        # 20%-notional caps — don't stack a fresh full entry on top.
        existing_qty, existing_side = self._get_existing_position_qty(symbol)
        signal_side = "long" if direction == "BUY" else "short"

        if existing_qty == -1:  # BROKER_ERROR sentinel — cannot safely verify positions
            logger.warning(
                f"{symbol}: broker position lookup unavailable — skipping entry to avoid "
                f"duplicate position (KAIZEN-015)"
            )
            return None

        if existing_qty > 0 and existing_side and existing_side != signal_side:
            logger.warning(
                f"{symbol}: CONFLICT — {direction} signal opposes existing "
                f"{existing_side} position ({existing_qty} sh). Skipping."
            )
            return None

        # Concentration notional cap applied to the combined (existing + new) position
        notional_cap_shares = (
            int((equity * CONCENTRATION_CAP_PCT) / entry) if entry > 0 else full_shares
        )
        target_total = min(full_shares, notional_cap_shares)

        if existing_qty >= target_total:
            logger.info(
                f"{symbol}: existing {existing_side or signal_side} position "
                f"({existing_qty} sh) already meets/exceeds target ({target_total} sh) "
                f"— skipping (already at max)."
            )
            return None

        if existing_qty > 0:
            # Top up to the full risk-sized target; no further scale-in needed.
            initial = target_total - existing_qty
            scale_in_shares = initial  # unused once scale_in_done is True
            scale_in_done_flag = True
            logger.info(
                f"ADD to existing {symbol} {existing_side}: +{initial}sh "
                f"(existing {existing_qty}sh, total will be {existing_qty + initial}sh, "
                f"target {target_total}sh)"
            )
        elif self._is_high_iv(symbol):
            # Hedged lane: a high-IV name must carry a protective put, and one
            # put hedges exactly 100 shares, so the position trades in 100-share
            # lots. Size exactly as before — the entry-loop round-lot guard does
            # the 100-lot quantization and the min-1-contract / unhedgeable
            # rejection. (Left unchanged so the hedged path cannot regress.)
            initial = max(1, full_shares // 2)
            scale_in_shares = initial
            scale_in_done_flag = False
            logger.info(f"OPEN {symbol} {direction}: {initial}sh (half-position, hedged lane)")
        else:
            # Un-hedged lane: half of the cap-respecting target, floored at the
            # DOLLAR minimum lot (max(1% equity, $2,000) in shares) and capped at
            # the 20% target. High-priced names (JPM ~$310) enter a small lot
            # under the cap instead of being forced to a 100-share lot that busts
            # it (2026-06-10 JPM CONCENTRATION_REJECT autopsy). The half-position
            # comes off target_total, not the uncapped risk size, so the initial
            # leg can never exceed the cap and trip the hedge/round-lot path.
            _dollar_min_lot = self._dollar_min_lot_shares(entry, equity)
            _half_of_target = max(1, target_total // 2)
            initial = min(target_total, max(_half_of_target, _dollar_min_lot))
            scale_in_shares = max(0, target_total - initial)
            scale_in_done_flag = False
            logger.info(
                f"OPEN {symbol} {direction}: {initial}sh (half-position; "
                f"target {target_total}sh, dollar-floor {_dollar_min_lot}sh)"
            )

        # 21-day realized volatility — used for risk-adjusted ranking (not for entry gate)
        _daily_rets = df["close"].pct_change().dropna()
        if len(_daily_rets) >= 21:
            _vol_21d = float(_daily_rets.tail(21).std() * np.sqrt(252))
        else:
            _vol_21d = 0.20  # fallback: assume 20% annualized vol if insufficient history
        _risk_adj_score = round(score / _vol_21d, 4) if _vol_21d > 0 else score

        signal = TradeSignal(
            symbol=symbol,
            action=direction,
            entry_price=round(entry, 2),
            stop_loss=levels["stop_loss"],
            take_profit_partial=levels["partial_tp"],
            take_profit_full=levels["full_tp"],
            position_size=initial,
            confluence_score=round(score, 1),
            regime=regime,
            signals_triggered=signals,
            atr=round(atr_val, 4),
            risk_reward=levels["risk_reward"],
            half_shares=scale_in_shares,
            realized_vol=round(_vol_21d, 4),
            risk_adj_score=_risk_adj_score,
            scale_in_done=scale_in_done_flag,
        )

        logger.info(
            f"SIGNAL [{symbol}] {direction} | Score: {score:.1f} (thr {effective_threshold:.2f}) | "
            f"R/R: {levels['risk_reward']} | Stop: {levels['stop_dist_pct']}% | "
            f"Risk: {levels.get('risk_pct', 0.02):.1%} | "
            f"Entry size: {initial} shares (half-position) | Signals: {signals}"
        )
        return signal

    # ── High-volatility regime check (CLAUDE.md §Hard rules) ─────────────
    def _realized_vol_30d(self, symbol: str) -> Optional[float]:
        """21-day annualized close-to-close realized volatility for *symbol*.

        Returns a decimal (0.42 = 42 %) or **None** when data is unavailable
        (network error, stale feed, insufficient history).  Callers must treat
        None as "data unavailable" — not as "low vol".
        """
        try:
            raw_df = self.api.get_market_data(symbol)
            df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
            if df is None or len(df) < 22:
                return None
            closes = df["close"].astype(float)
            log_rets = np.log(closes / closes.shift(1)).dropna()
            if len(log_rets) < 21:
                return None
            return float(log_rets.tail(21).std() * np.sqrt(252))
        except Exception as exc:
            logger.debug(f"_realized_vol_30d: data fetch failed for {symbol}: {exc}")
            return None

    def _is_high_iv(self, symbol: str) -> bool:
        """True when *symbol* meets the CLAUDE.md high-vol hedge trigger:
        30d realized vol >= 60 % OR IV rank >= 75.

        Failure-safe: if ``_realized_vol_30d`` returns None (data unavailable —
        network error, stale feed, etc.) the method returns **True** and logs a
        WARNING so the position is conservatively hedged.  This is intentionally
        asymmetric: a false-positive hedge costs premium; an unhedged high-vol
        position can blow through the stop overnight.
        """
        # ── Step 1: realized-vol check ────────────────────────────────────
        try:
            rv = self._realized_vol_30d(symbol)
        except Exception as exc:
            logger.warning(
                f"HIGH_VOL_CHECK {symbol}: _realized_vol_30d raised unexpectedly "
                f"({exc}); defaulting to HIGH vol (hedge required)."
            )
            return True

        if rv is None:
            # None signals data unavailable, not "low vol" — be conservative.
            logger.warning(
                f"HIGH_VOL_CHECK {symbol}: realized-vol data unavailable "
                f"(network/data error); defaulting to HIGH vol (hedge required)."
            )
            return True

        if rv >= 0.60:
            logger.info(
                f"HIGH_VOL_CHECK {symbol}: rv={rv:.1%} >= 60 % → hedge required."
            )
            return True

        # ── Step 2: IV-rank check (optional; skip gracefully if unavailable) ──
        iv_broker = getattr(self, "_iv_broker", None)
        if iv_broker is not None and hasattr(iv_broker, "get_iv_rank"):
            try:
                ivr = iv_broker.get_iv_rank(symbol)
                if ivr is not None and ivr >= 75:
                    logger.info(
                        f"HIGH_VOL_CHECK {symbol}: iv_rank={ivr:.0f} >= 75 → hedge required."
                    )
                    return True
            except Exception:
                # IV-rank failure is non-critical when realized vol is
                # available and below threshold — do not escalate to high-vol.
                pass

        return False

    @staticmethod
    def _third_friday_on_or_after(anchor: date) -> date:
        """Return the monthly standard-expiry (third Friday) that is >= *anchor*.

        If the third Friday of *anchor*'s month falls on or after *anchor*,
        return it.  Otherwise roll forward one calendar month and return
        that month's third Friday.
        """
        # Find the third Friday of anchor's month.
        first = anchor.replace(day=1)
        first_friday_offset = (4 - first.weekday()) % 7  # days until first Friday
        third_fri = first + timedelta(days=first_friday_offset + 14)
        if third_fri >= anchor:
            return third_fri
        # Roll to the following month.
        if first.month == 12:
            next_first = first.replace(year=first.year + 1, month=1)
        else:
            next_first = first.replace(month=first.month + 1)
        first_friday_offset = (4 - next_first.weekday()) % 7
        return next_first + timedelta(days=first_friday_offset + 14)

    @staticmethod
    def _hedge_expiry_window(
        anchor: date, high_iv: bool
    ) -> tuple:
        """Return (target_str, lo_str, hi_str) for hedge option expiry selection.

        Normal-IV (high_iv=False):
            Target is the monthly third Friday >= anchor+30 DTE.
            Search window is [target-14d, target+21d].

        High-IV (high_iv=True):
            Window is [anchor+60d, anchor+90d].
            Target is the monthly third Friday inside that window whose DTE
            is closest to 75.  The 30-day window always contains at least one
            standard monthly expiry, so a valid target always exists.
        """
        if high_iv:
            lo = anchor + timedelta(days=60)
            hi = anchor + timedelta(days=90)
            # Walk monthly third Fridays starting at lo, pick closest to 75 DTE.
            best: date = SwingTradingBot._third_friday_on_or_after(lo)
            candidate = best
            while candidate <= hi:
                dte_cand = (candidate - anchor).days
                dte_best = (best - anchor).days
                if abs(dte_cand - 75) < abs(dte_best - 75):
                    best = candidate
                # Advance to next month's third Friday.
                if candidate.month == 12:
                    next_start = candidate.replace(year=candidate.year + 1, month=1, day=1)
                else:
                    next_start = candidate.replace(month=candidate.month + 1, day=1)
                candidate = SwingTradingBot._third_friday_on_or_after(next_start)
            return (best.isoformat(), lo.isoformat(), hi.isoformat())
        else:
            target = SwingTradingBot._third_friday_on_or_after(anchor + timedelta(days=30))
            lo = target - timedelta(days=14)
            hi = target + timedelta(days=21)
            return (target.isoformat(), lo.isoformat(), hi.isoformat())

    def _spy_is_bull(self) -> bool:
        """SPY compound filter: price>EMA200, EMA20>EMA50, within 12% of 52wk high, realized vol<25%."""
        try:
            raw_df = self.api.get_market_data("SPY")
            df = TechnicalAnalysis.fetch_data("SPY", df=raw_df)
            if df is None or len(df) < 200:
                return True  # allow if insufficient data
            ta     = TechnicalAnalysis
            close  = df["close"]
            e20    = ta.ema(close, 20).iloc[-1]
            e50    = ta.ema(close, 50).iloc[-1]
            e200   = ta.ema(close, 200).iloc[-1]
            spy_c  = float(close.iloc[-1])
            hi_52w = float(close.rolling(252, min_periods=126).max().iloc[-1])
            vol20  = float(close.pct_change().rolling(20).std().iloc[-1] * (252 ** 0.5))
            bull = (spy_c > e200 and e20 > e50 and spy_c >= hi_52w * 0.88 and vol20 < 0.25)
            logger.info(
                f"SPY regime: close={spy_c:.2f} EMA200={e200:.2f} EMA20={e20:.2f} "
                f"EMA50={e50:.2f} 52wkH={hi_52w:.2f} vol={vol20:.1%} → {'BULL' if bull else 'NOT-BULL'}"
            )
            return bull
        except Exception as e:
            logger.warning(f"SPY regime check failed: {e}")
            return True

    # ── Churn circuit-breaker (per-symbol entry-rate backstop) ──────────
    def _record_entry(self, symbol: str, now: Optional[float] = None) -> None:
        """Stamp an entry for ``symbol`` and prune the rolling window.

        Called once per accepted entry. Self-initialising so a bot built via
        ``__new__`` (tests) without ``_entry_history`` cannot AttributeError.
        """
        if now is None:
            now = time.time()
        if not hasattr(self, "_entry_history"):
            self._entry_history = {}
        cutoff = now - CHURN_WINDOW_SEC
        hist = [t for t in self._entry_history.get(symbol, []) if t >= cutoff]
        hist.append(now)
        self._entry_history[symbol] = hist

    def _churn_breaker_tripped(self, symbol: str, now: Optional[float] = None) -> bool:
        """True when ``symbol`` has been entered ``CHURN_MAX_ENTRIES`` or more
        times within the trailing ``CHURN_WINDOW_SEC`` — a churn signature.

        Prunes its own rolling window as a side effect, but never places or
        cancels orders: tripping it only suppresses further *entries*.
        """
        if now is None:
            now = time.time()
        if not hasattr(self, "_entry_history"):
            self._entry_history = {}
            return False
        cutoff = now - CHURN_WINDOW_SEC
        recent = [t for t in self._entry_history.get(symbol, []) if t >= cutoff]
        if recent:
            self._entry_history[symbol] = recent
        elif symbol in self._entry_history:
            del self._entry_history[symbol]
        return len(recent) >= CHURN_MAX_ENTRIES

    def scan_market(self):
        """Scan watchlist and execute qualifying trades (trending-only, v2.1 config)."""
        if not self._is_valid_trading_time():
            logger.info("Outside valid trading window — scan skipped.")
            return

        try:
            self._scan_market_body()
        finally:
            try:
                self._portfolio_compliance_scan()
            except Exception as _ce:
                logger.error(f"Compliance scan crashed: {_ce}")

    def _scan_market_body(self):
        """Original scan_market body — wrapped so compliance scan runs in scan_market's finally."""
        # Refresh the hedge tracker against live broker truth FIRST, before any
        # hedge-dependent decision fires this cycle (the _requires_hedge entry
        # guard below, and _portfolio_compliance_scan which runs in
        # scan_market's finally after this body). Best-effort and non-blocking:
        # on broker error it logs and proceeds with the existing file.
        self._refresh_active_hedges()

        # Reset daily circuit-breaker state on a new trading day
        today = date.today()
        if self._today != today:
            self._today = today
            self.daily_realized_pnl = 0.0
            self.daily_halt = False
            self.daily_start_equity = 0.0

        # New calendar day → clear the same-day re-entry block (and re-seed from
        # the log, a no-op on a truly fresh day). Kept separate from the
        # circuit-breaker reset above so the block is robust even if that state
        # was already advanced this process.
        if self._same_day_exits_date != today:
            self._same_day_exits_date = today
            self._same_day_exits = set()
            try:
                self._load_today_exits()
            except Exception as e:
                logger.warning(f"_load_today_exits on new-day reset failed (non-fatal): {e}")

        if self.daily_halt:
            logger.warning("Daily loss limit in effect — scan skipped for remainder of day.")
            return

        self._check_fills()

        # Swing layer is at its position cap — skip swing entries only.
        # HOLD/MOONSHOT/WHEEL/FOREX/FUTURES layers still need to run below.
        swing_at_max = len(self.open_positions) >= self.max_positions
        if swing_at_max:
            logger.info(
                f"Max swing positions ({self.max_positions}) reached — "
                f"skipping swing entries, other layers continue."
            )

        # C-P-069 / MAC-040: Late-session entry gate (>=14:30 ET).
        # Blocks only NEW swing entries — exits and compliance scan continue.
        # Evidence: 3 stop-outs on 2026-05-29 from entries at 14:56, 15:13, 15:25 ET.
        # Uses swing_at_max flag (already gates entry loop; does not touch _is_valid_trading_time).
        try:
            from zoneinfo import ZoneInfo
            _now_et = datetime.now(ZoneInfo("America/New_York"))
        except Exception:
            logger.warning("zoneinfo unavailable — late-session gate using local clock (may be incorrect if not ET)")
            _now_et = datetime.now()
        _late_session = (_now_et.hour * 60 + _now_et.minute) >= (14 * 60 + 30)
        if _late_session and not swing_at_max:
            swing_at_max = True
            logger.info(
                "Late-session gate (>=14:30 ET) — new SWING entries blocked; "
                "exits and compliance scan continue."
            )

        logger.info(f"-- Market Scan Starting: {datetime.now().strftime('%H:%M:%S')} --")

        # Get account equity for 2%-risk position sizing
        equity = self.broker.get_account().get("equity", 0.0)
        if equity <= 0:
            logger.warning("Could not retrieve account equity — using fallback $50,000.")
            equity = 50_000.0

        # Capture start-of-day equity on the first scan of each day
        if self.daily_start_equity <= 0:
            self.daily_start_equity = equity

        # Refresh the live-equity view used by the options/wheel layers'
        # equity_fn (lambda: self.equity). Fail-safe: keep prior value on error.
        try:
            self.equity = float(
                self.broker.get_account().get("equity", self.equity)
            ) or self.equity
        except Exception as e:
            logger.warning(f"Equity refresh failed — keeping {self.equity}: {e}")

        # SPY compound filter (checked once per scan, not per symbol)
        spy_bull = self._spy_is_bull()

        # Macro agent biases — cached once per scan cycle (read from
        # agents/agent_macro_log.md). Used as a +0.5 tie-breaker in scan_symbol.
        try:
            self._cycle_macro_biases = _load_macro_biases(self.watchlist)
            if self._cycle_macro_biases:
                logger.info(f"macro biases (last 48h): {self._cycle_macro_biases}")
        except Exception as e:
            logger.warning(f"macro biases unavailable - proceeding without: {e}")
            self._cycle_macro_biases = {}

        # Score any retained standalone directional puts (promoted from a hedge
        # after a stop / reversal exit) now that macro biases are loaded.
        # Best-effort: logs each as a held directional position with P&L.
        try:
            self._score_standalone_puts()
        except Exception as e:
            logger.warning(f"_score_standalone_puts crashed (continuing): {e}")

        # Macro signal block + Claude decision layer (once per scan cycle).
        # Gated by trade_decider.CLAUDE_INVOCATION_MODE (default "disabled"):
        # in "disabled"/"high_conviction_only" decide_batch() returns [] WITHOUT
        # an API call (no per-cycle Sonnet screen, no halt), so the 6-signal
        # technical score governs entries. The signal_block is still built — its
        # macro-source bonuses feed score_trending below regardless of the mode.
        decider = trade_decider.ClaudeDecider()
        try:
            signal_block = macro_sentinel.get_signal_block(self.watchlist)
            claude_candidates = decider.decide_batch(signal_block)

            # Opus escalation: focused second pass for high-conviction candidates.
            # No-op unless escalation is enabled (mode "high_conviction_only"/"full").
            # In "full", Sonnet supplies the candidates; in "high_conviction_only"
            # the per-cycle screen is off, so the rare >= 9.5 technical setups are
            # fed in after the per-symbol scan (see the high-conviction hook below).
            claude_candidates = decider.escalate_candidates(signal_block, claude_candidates)
        except Exception as e:
            logger.error(f"Macro/Claude layer error — proceeding without macro filter: {e}")
            signal_block = {}
            claude_candidates = []

        # Cache the full signal block for this cycle so per-symbol scan_symbol
        # calls can feed the 5 macro-source bonuses into score_trending.
        self._cycle_signal_block = signal_block or {}

        if decider.halt_trading:
            logger.warning("Macro HALT from trade_decider — scan cycle skipped.")
            return

        # Map approved symbols → Claude conviction metadata for position tagging
        macro_approved: dict = {c["symbol"]: c for c in claude_candidates}
        macro_snapshot = {
            "halt_trading": decider.halt_trading,
            "candidate_count": len(claude_candidates),
            "timestamp": signal_block.get("timestamp", ""),
        }

        # Garbage-collect stale recently_opened entries (> 10 min old) so the
        # dict doesn't grow unbounded over a long session.
        _now_ts = time.time()
        for _sym in list(self._recently_opened.keys()):
            if _now_ts - self._recently_opened[_sym] > 600:
                del self._recently_opened[_sym]

        if not swing_at_max:
            signals = []
            for symbol in self.watchlist:
                # 5-minute cooldown: skip symbols we just opened this session.
                _last = self._recently_opened.get(symbol, 0.0)
                _age = time.time() - _last
                if _last and _age < 300:
                    logger.info(f"skipping {symbol} - opened {int(_age)}s ago (cooldown)")
                    continue
                # Churn circuit-breaker: if this symbol has been entered
                # CHURN_MAX_ENTRIES times within CHURN_WINDOW_SEC, an exit
                # source is flattening it as fast as we open it (stale-code
                # self-churn, a duplicate process, or an exit-logic regression).
                # Stop re-entering and alert once per episode. Only suppresses
                # NEW entries — never places or cancels orders.
                if self._churn_breaker_tripped(symbol):
                    if not hasattr(self, "_churn_alerted"):
                        self._churn_alerted = set()
                    if symbol not in self._churn_alerted:
                        self._churn_alerted.add(symbol)
                        _churn_msg = (
                            f"CHURN BREAKER: {symbol} entered "
                            f">={CHURN_MAX_ENTRIES}x in {CHURN_WINDOW_SEC // 60}min "
                            f"— suppressing re-entry until the window clears. An "
                            f"exit source is flattening it on entry; verify only "
                            f"ONE bot instance is running on current source."
                        )
                        logger.error(_churn_msg)
                        try:
                            notifier.send_alert(_churn_msg, "CRITICAL")
                        except Exception:
                            pass
                    continue
                try:
                    signal = self.scan_symbol(symbol, equity=equity, spy_bull=spy_bull)
                    if signal:
                        signals.append(signal)
                except Exception as e:
                    logger.error(f"Error scanning {symbol}: {e}")
                time.sleep(0.1)

            signals.sort(key=lambda s: s.risk_adj_score, reverse=True)
            available_slots = self.max_positions - len(self.open_positions)

            # ── high_conviction_only Claude hook ─────────────────────────────
            # In this cost mode the per-cycle Sonnet screen is OFF, so only the
            # rare technical setups clearing the strict threshold (>= 9.5) earn a
            # focused Opus read (0-1 calls/day vs 288). Advisory only: it enriches
            # macro_approved tagging for those symbols; it never blocks, sizes, or
            # places an order — the technical score remains the decision. Guarded
            # so any failure leaves the technical flow untouched.
            if (
                trade_decider.CLAUDE_INVOCATION_MODE == "high_conviction_only"
                and signals
            ):
                try:
                    _hc_candidates = [
                        {
                            "symbol": s.symbol,
                            "action": s.action,
                            "confluence_score": s.confluence_score,
                            "macro_conviction": s.confluence_score,
                        }
                        for s in signals[:available_slots]
                        if (s.confluence_score or 0)
                        >= trade_decider.HIGH_CONVICTION_SCORE_STRICT
                    ]
                    if _hc_candidates:
                        logger.info(
                            f"high_conviction_only: escalating {len(_hc_candidates)} "
                            f">= {trade_decider.HIGH_CONVICTION_SCORE_STRICT} setup(s) to Opus "
                            f"({[c['symbol'] for c in _hc_candidates]})"
                        )
                        for _rc in decider.escalate_candidates(signal_block, _hc_candidates):
                            if isinstance(_rc, dict) and _rc.get("symbol"):
                                macro_approved[_rc["symbol"]] = _rc
                except Exception as _hc_exc:
                    logger.warning(
                        f"high_conviction_only escalation hook skipped: {_hc_exc}"
                    )

            for signal in signals[:available_slots]:
                # ── Sector concentration cap (WATCHLIST_AUDIT_2026-06-15) ────────
                # Skip entry if adding this symbol would push any single GICS sector
                # above SECTOR_CAP_PCT of the portfolio. OOS backtest: 20% cap
                # improved Sharpe +31% vs uncapped by forcing diversification across
                # uncorrelated sectors. ETF pseudo-sectors and EXEMPT symbols bypass.
                _sig_sector = _LIVE_SECTOR_MAP.get(signal.symbol, "")
                if _sig_sector and not _sig_sector.startswith("ETF-") and _sig_sector != "EXEMPT":
                    try:
                        _acct_eq = equity  # already fetched above
                        _sector_val = 0.0
                        for _pos in self.open_positions.values():
                            if _LIVE_SECTOR_MAP.get(_pos.symbol, "") == _sig_sector:
                                _sector_val += float(getattr(_pos, "market_value", 0.0) or 0.0)
                        if _acct_eq > 0 and (_sector_val / _acct_eq) >= SECTOR_CAP_PCT:
                            logger.info(
                                f"{signal.symbol}: SECTOR_CAP blocked — {_sig_sector} "
                                f"already {_sector_val / _acct_eq:.1%} of equity "
                                f"(cap={SECTOR_CAP_PCT:.0%})"
                            )
                            continue
                    except Exception as _sc_exc:
                        logger.debug(f"sector_cap check failed for {signal.symbol}: {_sc_exc} — skipping cap")

                # Same-day re-entry block: never re-enter a symbol that already
                # exited today. The score may still be "armed" (e.g. DAL 9.0)
                # right after a stop-out — without this guard the next scan cycles
                # straight back in, churning commission/slippage on a name that
                # just stopped. Cleared on the next trading day (scan_market).
                # NOTE: trailing_stop exits discard() the symbol from this set so
                # re-entry is allowed -- see INTRADAY_TRAIL block in monitor_positions.
                if signal.symbol in self._same_day_exits:
                    logger.info(
                        f"{signal.symbol}: skipped — already exited today "
                        f"(same-day re-entry block, score={signal.confluence_score:.1f})."
                    )
                    continue

                # TRAILING_STOP_IMPL_2026-06-15: if this is a trail re-entry,
                # apply minimum trend filter: score >= MIN_SCORE_TREND AND
                # EMA20>EMA50 AND price>EMA50. Do NOT require EMA200 for re-entry.
                # Churn circuit-breaker (3/60min) is the hard cap on re-entries.
                if signal.symbol in self._trail_reentry_eligible:
                    _reentry_ok = False
                    try:
                        _re_df_raw = self.api.get_market_data(signal.symbol)
                        _re_df = TechnicalAnalysis.fetch_data(
                            signal.symbol, df=_re_df_raw
                        )
                        if _re_df is not None and len(_re_df) >= 50:
                            _re_close = float(_re_df["close"].iloc[-1])
                            _re_ema20 = float(
                                _re_df["close"].ewm(span=20, adjust=False).mean().iloc[-1]
                            )
                            _re_ema50 = float(
                                _re_df["close"].ewm(span=50, adjust=False).mean().iloc[-1]
                            )
                            _reentry_ok = (
                                signal.confluence_score >= MIN_SCORE_TREND
                                and _re_ema20 > _re_ema50
                                and _re_close > _re_ema50
                            )
                            if not _reentry_ok:
                                logger.info(
                                    f"{signal.symbol}: trail re-entry BLOCKED "
                                    f"(score={signal.confluence_score:.1f} "
                                    f"ema20={_re_ema20:.2f} ema50={_re_ema50:.2f} "
                                    f"price={_re_close:.2f}) -- trend filter failed."
                                )
                    except Exception as _re_err:
                        logger.warning(
                            f"{signal.symbol}: trail re-entry filter error: {_re_err} "
                            f"-- allowing entry (fail-open)."
                        )
                        _reentry_ok = True  # fail-open; churn breaker still guards
                    if not _reentry_ok:
                        continue
                    logger.info(
                        f"{signal.symbol}: trail re-entry ALLOWED "
                        f"(score={signal.confluence_score:.1f}, "
                        f"trend filter passed, churn={len(self._entry_history.get(signal.symbol, []))}/"
                        f"{CHURN_MAX_ENTRIES} entries in window)."
                    )
                    # Clear the eligible flag so subsequent non-trail re-entries
                    # follow normal same-day rules.
                    self._trail_reentry_eligible.discard(signal.symbol)

                # 10% confidence threshold: only enter if score clearly exceeds best active holding
                if self.open_positions:
                    _best_score = max(pos.score for pos in self.open_positions.values())
                    if _best_score > 0 and signal.confluence_score <= _best_score * 1.10:
                        logger.info(
                            f"{signal.symbol}: Score {signal.confluence_score:.1f} ≤ "
                            f"best_holding {_best_score:.1f} × 1.10 = {_best_score * 1.10:.1f} "
                            f"— 10% confidence threshold not met, skipping."
                        )
                        continue

                # FIX 4: apply structural_filter for macro-approved candidates
                if signal.symbol in macro_approved:
                    _candidate = macro_approved[signal.symbol]
                    if not structural_filter(_candidate, signal.confluence_score):
                        logger.info(
                            f"structural_filter rejected {signal.symbol}: "
                            f"technical_score {signal.confluence_score:.2f} < 7.5"
                        )
                        continue
                # ── evaluate_entry gate (macro thesis + hype hedge) ──────
                # NOTE: place_hedge=False — evaluation only, no order placement.
                # evaluate_entry runs the macro gate, hype/concentration checks
                # and size_modifier here, BEFORE the round-lot check (below) and
                # the BP gates can still reject the entry via `continue`. If this
                # call were allowed to place the protective put (place_hedge=True)
                # and the entry were then rejected, the hedge would be left as an
                # orphan with no underlying equity. The hedge is placed only in
                # the atomic-hedge block after the bracket order is confirmed
                # accepted (see "Atomic hedge" below), which is the single point
                # where a hedge order is submitted.
                if _EVALUATE_ENTRY_AVAILABLE and _evaluate_entry is not None:
                    _wl_entry = _get_watchlist_entry(signal.symbol)
                    # Fetch live Reddit signals; fall back to None gracefully
                    _reddit_result = None
                    if _REDDIT_SCANNER_AVAILABLE and _fetch_reddit_signals is not None:
                        try:
                            _reddit_result = _fetch_reddit_signals(signal.symbol)
                        except Exception as _reddit_exc:
                            logger.debug(
                                f"reddit_scanner fetch failed for {signal.symbol}: "
                                f"{_reddit_exc} -- proceeding with reddit_result=None"
                            )
                    _eval = _evaluate_entry(
                        candidate={"symbol": signal.symbol, "macro_conviction": signal.confluence_score},
                        watchlist_entry=_wl_entry,
                        technical_score=signal.confluence_score,
                        planned_shares=signal.position_size,
                        current_price=signal.entry_price,
                        reddit_result=_reddit_result,
                        place_hedge=False,
                        side=("short" if (signal.action or "").upper() == "SELL" else "long"),
                    )
                    if not _eval["gate_passed"]:
                        logger.info(
                            f"Entry blocked by evaluate_entry for {signal.symbol}: "
                            f"{_eval['reason']}"
                        )
                        continue
                    _adjusted_shares = _eval["planned_shares"]
                    if _adjusted_shares < 1:
                        logger.info(
                            f"evaluate_entry reduced {signal.symbol} shares to 0 "
                            f"(size_modifier) -- skipping entry."
                        )
                        continue
                    signal.position_size = _adjusted_shares
                else:
                    logger.warning(
                        f"evaluate_entry unavailable (trade_decider not importable) -- "
                        f"proceeding with {signal.symbol} entry unchanged."
                    )
                # ── Fix 1 — Short-entry buying-power gate (2026-05-29 JPM autopsy) ──
                # Before any SELL bracket, verify the account has enough buying
                # power to cover a stop-buy at stop_price * qty. Mirrors the
                # generic encumbrance gate below but is specific to shorts,
                # logs to the off-peak research queue, and uses *account* BP
                # rather than the post-encumbrance available BP so a blocked
                # entry surfaces even when no other reservations are open.
                if (signal.action or "").upper() == "SELL":
                    _cover_notional = float(signal.position_size) * float(signal.stop_loss)
                    try:
                        _acct_bp = float(
                            self.broker.get_account().get("buying_power", 0.0)
                        )
                    except Exception:
                        _acct_bp = 0.0
                    if _cover_notional > _acct_bp:
                        _msg = (
                            f"REJECTED SHORT {signal.symbol} x{signal.position_size} "
                            f"@ stop={signal.stop_loss:.2f} -- cover_notional="
                            f"${_cover_notional:,.2f} exceeds account_bp="
                            f"${_acct_bp:,.2f}. Entry blocked."
                        )
                        logger.warning(_msg)
                        _log_night_queue_pending_review("SHORT_BP_GATE", _msg)
                        continue

                # ── Fix 2 — Short-book concentration gate (2026-05-29 JPM autopsy) ──
                # If aggregate open short notional already exceeds 120% of
                # account equity, block new short entries. The JPM unwind
                # reached ~$141K notional on a ~$100K account because nothing
                # capped the aggregate; per-position sizing alone is not
                # enough to cap portfolio short concentration.
                if (signal.action or "").upper() == "SELL":
                    try:
                        _raw_positions = self.broker.get_positions()
                    except Exception:
                        _raw_positions = []
                    _short_notional_total = 0.0
                    if isinstance(_raw_positions, dict):
                        _positions_iter = list(_raw_positions.values())
                    elif isinstance(_raw_positions, list):
                        _positions_iter = _raw_positions
                    else:
                        _positions_iter = []
                    for _pos in _positions_iter:
                        try:
                            _q = float(_pos.get("qty", 0) or 0)
                        except Exception:
                            _q = 0.0
                        _side = (_pos.get("side") or "").lower()
                        # Normalize: Alpaca signed qty (negative => short),
                        # Schwab shortQuantity, SimBroker side.
                        _short_q = 0.0
                        if "shortQuantity" in _pos:
                            try:
                                _short_q = float(_pos.get("shortQuantity", 0) or 0)
                            except Exception:
                                _short_q = 0.0
                        elif _side == "short" or _q < 0:
                            _short_q = abs(_q)
                        if _short_q <= 0:
                            continue
                        try:
                            _ref_price = float(
                                _pos.get("avg_entry_price")
                                or _pos.get("averagePrice")
                                or _pos.get("current_price")
                                or 0
                            )
                        except Exception:
                            _ref_price = 0.0
                        if _ref_price <= 0:
                            continue
                        _short_notional_total += _short_q * _ref_price
                    _new_short_notional = float(signal.position_size) * float(signal.entry_price)
                    _projected_short_notional = _short_notional_total + _new_short_notional
                    _short_concentration_cap = 1.20 * float(equity)
                    if _projected_short_notional > _short_concentration_cap:
                        _msg = (
                            f"REJECTED SHORT {signal.symbol} x{signal.position_size} "
                            f"-- projected_short_notional=${_projected_short_notional:,.2f} "
                            f"(existing ${_short_notional_total:,.2f} + new "
                            f"${_new_short_notional:,.2f}) exceeds 120% of equity "
                            f"(cap ${_short_concentration_cap:,.2f}, equity "
                            f"${equity:,.2f}). Entry blocked."
                        )
                        logger.warning(_msg)
                        _log_night_queue_pending_review(
                            "SHORT_BOOK_CONCENTRATION", _msg
                        )
                        continue

                # ── Round-lot sizing for hedged positions (2026-05-29 fix) ──
                # Any position whose market value exceeds 20% of equity must be
                # hedged (1 put per 100 shares). For the hedge to line up 1:1
                # the equity leg must be in a 100-share multiple — no 78- or
                # 156-share entries. Floor to the nearest 100; if that would
                # drop the size below 100, reject the entry rather than place
                # an unhedgeable oversized position. Reuses _requires_hedge
                # downstream in the atomic-hedge block.
                _unrounded_notional = (
                    float(signal.position_size) * float(signal.entry_price)
                )
                _requires_hedge = (
                    _unrounded_notional > equity * CONCENTRATION_CAP_PCT
                    or self._is_high_iv(signal.symbol)
                )
                if _requires_hedge:
                    _rounded_qty = (int(signal.position_size) // MIN_LOT_SHARES) * MIN_LOT_SHARES
                    if _rounded_qty < MIN_LOT_SHARES:
                        _msg = (
                            f"REJECTED {signal.symbol} {signal.action} "
                            f"x{signal.position_size} -- unrounded_notional="
                            f"${_unrounded_notional:,.2f} > {CONCENTRATION_CAP_PCT:.0%} "
                            f"of equity=${equity:,.2f} requires hedge, but rounding "
                            f"to {MIN_LOT_SHARES}s yields {_rounded_qty} sh "
                            f"(< {MIN_LOT_SHARES}). Skipping."
                        )
                        logger.warning(_msg)
                        _log_position_monitor_warning(_msg)
                        continue
                    # Post-sizing concentration guard: even a valid round lot can
                    # bust the cap. If the rounded position still exceeds the cap
                    # AND a single minimum lot already exceeds the cap at this
                    # price, the name is unpriceable at any round-lot size — reject
                    # rather than enter an oversized hedged leg whose break-even
                    # stop fills instantly and strands the put. (Backstops the
                    # pre-sizing ENTRY_SKIP filter in scan_symbol for any signal
                    # that reaches the entry loop another way.)
                    _rounded_notional = _rounded_qty * float(signal.entry_price)
                    _busts_cap = (
                        _rounded_notional > equity * CONCENTRATION_CAP_PCT
                        and self._min_lot_exceeds_cap(float(signal.entry_price), float(equity))
                    )
                    if _busts_cap and _position_concentration_exempt(signal.symbol):
                        # One-time, position-instance override: this specific held
                        # position carries a concentration_exempt flag (data/
                        # concentration_exempt_positions.json), so it skips the
                        # concentration-cap reject and enters the hedged round lot
                        # even though its notional exceeds the 20% cap. The flag is
                        # cleared when the position exits (_close_position); a future
                        # entry of the same symbol follows normal concentration rules.
                        logger.info(
                            f"CONCENTRATION_EXEMPT: {signal.symbol} bypasses the "
                            f"concentration-cap reject (position-instance exemption) — "
                            f"entering {_rounded_qty} sh @ "
                            f"${float(signal.entry_price):,.2f} (notional "
                            f"${_rounded_notional:,.2f} > {CONCENTRATION_CAP_PCT:.0%} cap "
                            f"${equity * CONCENTRATION_CAP_PCT:,.2f})."
                        )
                    elif _busts_cap:
                        _cap_notional = equity * CONCENTRATION_CAP_PCT
                        _min_lot_notional = MIN_LOT_SHARES * float(signal.entry_price)
                        _msg = (
                            f"CONCENTRATION_REJECT: {signal.symbol} minimum lot "
                            f"({MIN_LOT_SHARES} sh @ ${float(signal.entry_price):,.2f} "
                            f"= ${_min_lot_notional:,.2f}) exceeds cap "
                            f"${_cap_notional:,.2f} ({CONCENTRATION_CAP_PCT:.0%} of "
                            f"equity ${equity:,.2f}) — minimum lot exceeds cap at "
                            f"current price."
                        )
                        logger.warning(_msg)
                        _log_position_monitor_warning(_msg)
                        # Surface high-conviction blocks to alerts.log so Dispatch
                        # sees them immediately instead of days later.
                        _alert_entry_blocked_concentration(
                            signal.symbol, signal.confluence_score, _msg, MIN_SCORE_TREND
                        )
                        continue
                    if _rounded_qty != int(signal.position_size):
                        logger.info(
                            f"ROUND_LOT {signal.symbol}: {signal.position_size}"
                            f" -> {_rounded_qty} sh (notional "
                            f"${_unrounded_notional:,.2f} > {CONCENTRATION_CAP_PCT:.0%} "
                            f"of equity ${equity:,.2f}; hedged positions must be in "
                            f"{MIN_LOT_SHARES}s)"
                        )
                        signal.position_size = _rounded_qty
                        signal.half_shares = _rounded_qty

                # ── Fund-encumbrance gate ────────────────────────────
                # Reserve the BP needed for the bracket's stop leg. If the
                # reservation would drive available BP negative, skip the
                # order and record a position-monitor warning rather than
                # submitting and risking an oversold protective coverage.
                _stop_notional = float(signal.position_size) * float(signal.stop_loss)
                try:
                    _current_bp = float(
                        self.broker.get_account().get("buying_power", 0.0)
                    )
                except Exception:
                    _current_bp = 0.0
                _avail_bp = margin_ledger.available_bp(_current_bp)
                if _stop_notional > _avail_bp:
                    msg = (
                        f"REJECTED bracket {signal.symbol} {signal.action} "
                        f"x{signal.position_size} @ stop={signal.stop_loss:.2f} -- "
                        f"stop_notional=${_stop_notional:,.2f} exceeds "
                        f"available_bp=${_avail_bp:,.2f} "
                        f"(account_bp=${_current_bp:,.2f}, "
                        f"encumbered=${margin_ledger.encumbered_total():,.2f})"
                    )
                    logger.warning(msg)
                    _log_position_monitor_warning(msg)
                    continue

                # ── Duplicate-entry preflight (Bug-2, 2026-06-10) ───────────
                # Final check before any order leaves: a same-side order already
                # working at the broker, or an in-flight BP reservation with no
                # counted position, means we are about to stack a duplicate
                # (JPM 102+102, BAC 3x, XOVR 2x). Skip this cycle.
                if self._duplicate_entry_blocked(signal.symbol, signal.action):
                    continue

                if _is_order_halted(
                    f"place_bracket_order {signal.symbol} {signal.action} qty={signal.position_size}"
                ):
                    continue
                result = self.broker.place_bracket_order(
                    signal.symbol, signal.position_size, signal.action,
                    signal.stop_loss, signal.take_profit_full,
                )
                accepted_statuses = ("filled", "accepted", "new", "pending_new")
                if result.get("status") in accepted_statuses:
                    # Stamp cooldown: blocks identical-signal re-fires for 5 min,
                    # protecting against the scanner re-emitting before fills propagate.
                    self._recently_opened[signal.symbol] = time.time()
                    # Feed the churn circuit-breaker: counts entries per symbol
                    # within CHURN_WINDOW_SEC so runaway re-entry is capped.
                    self._record_entry(signal.symbol)
                    macro_data = macro_approved.get(signal.symbol, {})
                    is_confirmed = result.get("status") == "filled"
                    # FIX 1: extract stop leg order ID from bracket result legs
                    _stop_order_id = ""
                    for _leg in result.get("legs", []):
                        _leg_type = (_leg.get("order_type") or _leg.get("type") or "").lower()
                        if _leg_type == "stop":
                            _stop_order_id = str(_leg.get("id", ""))
                            break

                    # Encumber BP for the stop leg. Use stop_order_id when the
                    # bracket exposed one; otherwise fall back to the parent
                    # order id so the reservation is still releasable.
                    _encumber_id = _stop_order_id or str(result.get("id", ""))
                    if _encumber_id:
                        margin_ledger.encumber(
                            symbol=signal.symbol,
                            qty=signal.position_size,
                            price=signal.stop_loss,
                            order_id=_encumber_id,
                        )

                    self.open_positions[signal.symbol] = Position(
                        symbol=signal.symbol,
                        action=signal.action,
                        entry_price=signal.entry_price,
                        stop_loss=signal.stop_loss,
                        take_profit_partial=signal.take_profit_partial,
                        take_profit_full=signal.take_profit_full,
                        position_size=signal.position_size,
                        scale_in_done=signal.scale_in_done,
                        half_shares=signal.half_shares,
                        signals_at_entry={
                            "signals_triggered": signal.signals_triggered,
                            "regime": signal.regime,
                            "atr": signal.atr,
                        },
                        macro_state_at_entry={
                            **macro_snapshot,
                            "macro_conviction": macro_data.get("macro_conviction", 0),
                            "macro_rationale":  macro_data.get("rationale", ""),
                        },
                        score=signal.confluence_score,
                        fill_status="open" if is_confirmed else "pending_fill",
                        order_id=result.get("id", ""),
                        stop_order_id=_stop_order_id,
                        concentration_exempt=_position_concentration_exempt(signal.symbol),
                    )
                    logger.info(
                        f"Position opened: {signal.symbol} {signal.action} "
                        f"x{signal.position_size} @ {signal.entry_price} (half-position)"
                    )
                    # ── Atomic hedge (2026-05-29 bad-day fix) ─────────
                    # Positions tagged _requires_hedge above (>20% notional)
                    # must have the protective option placed in the same
                    # transaction block as the equity entry. If the hedge
                    # fails to submit, immediately flatten the equity and
                    # release all bookkeeping — no naked oversized leg may
                    # be left open while the next 5-min monitor cycle
                    # decides what to do.
                    if _requires_hedge:
                        _hedge_ok = self._place_hedge(
                            signal.symbol, signal.action,
                            signal.position_size, signal.entry_price,
                        )
                        if not _hedge_ok:
                            logger.critical(
                                f"ATOMIC_HEDGE_FAIL {signal.symbol}: hedge did "
                                f"not place for {signal.position_size}-sh "
                                f"{signal.action} (notional "
                                f"${signal.position_size * signal.entry_price:,.2f}"
                                f"). Flattening equity immediately."
                            )
                            _reverse_side = (
                                "sell" if signal.action == "BUY" else "buy"
                            )
                            try:
                                if _is_order_halted(
                                    f"place_order hedge_fail_flat {signal.symbol}"
                                    f" {_reverse_side} qty={int(signal.position_size)}"
                                ):
                                    _flat_order = {}
                                else:
                                    _flat_order = self.broker.place_order(
                                        signal.symbol,
                                        int(signal.position_size),
                                        _reverse_side,
                                    )
                                _flat_id = (
                                    _flat_order.get("id", "")
                                    if isinstance(_flat_order, dict)
                                    else ""
                                )
                                _flat_status = (
                                    _flat_order.get("status", "")
                                    if isinstance(_flat_order, dict)
                                    else ""
                                )
                                logger.warning(
                                    f"ATOMIC_HEDGE_FAIL {signal.symbol}: "
                                    f"flatten order submitted "
                                    f"id={str(_flat_id)[:8]} "
                                    f"status={_flat_status}"
                                )
                            except Exception as _flat_exc:
                                logger.error(
                                    f"ATOMIC_HEDGE_FAIL {signal.symbol}: "
                                    f"flatten order FAILED: {_flat_exc}. "
                                    f"POSITION MAY BE NAKED -- REVIEW NOW."
                                )
                                try:
                                    notifier.send_alert(
                                        f"CRITICAL: {signal.symbol} "
                                        f"x{signal.position_size} hedge "
                                        f"failed AND flatten failed. Naked "
                                        f"position likely open.",
                                        "CRITICAL",
                                    )
                                except Exception:
                                    pass
                            # Cancel the orphan stop child if the broker
                            # exposed one and supports cancellation.
                            if _stop_order_id and hasattr(
                                self.broker, "cancel_order_by_id"
                            ):
                                try:
                                    self.broker.cancel_order_by_id(
                                        _stop_order_id
                                    )
                                except Exception as _ce:
                                    logger.warning(
                                        f"ATOMIC_HEDGE_FAIL {signal.symbol}: "
                                        f"cancel stop {_stop_order_id} "
                                        f"failed: {_ce}"
                                    )
                            # Release margin encumbrance, drop in-memory
                            # tracking, and skip the trade-log entry below.
                            if _encumber_id:
                                margin_ledger.release(_encumber_id)
                            self.open_positions.pop(signal.symbol, None)
                            self._recently_opened.pop(signal.symbol, None)
                            continue
                    log_trade({
                        "date":                 date.today().isoformat(),
                        "symbol":               signal.symbol,
                        "layer":                "SWING",
                        "action":               "entry",
                        "side":                 signal.action,
                        "entry_date":           date.today().isoformat(),
                        "entry_price":          signal.entry_price,
                        "qty":                  signal.position_size,
                        "stop_loss":            signal.stop_loss,
                        "take_profit":          signal.take_profit_full,
                        "score":                signal.confluence_score,
                        "signals_at_entry":     {"signals_triggered": signal.signals_triggered, "regime": signal.regime},
                        "macro_state_at_entry": macro_snapshot,
                        "order_id":             result.get("id", ""),
                        "fill_status":          "open" if result.get("status") == "filled" else "pending_fill",
                    })
                    notifier.send_alert(
                        f"TRADE ENTRY: {signal.symbol} {signal.action} x{signal.position_size} "
                        f"@ ${signal.entry_price:.2f} | Stop: ${signal.stop_loss:.2f} | "
                        f"Target: ${signal.take_profit_full:.2f} | Score: {signal.confluence_score:.1f}",
                        "CRITICAL",
                    )

            logger.info(f"-- Swing Scan Complete. Open Positions: {list(self.open_positions.keys())} --")
        else:
            # swing_at_max: skipping swing entry logic, falling through to other layers
            signals = []

        # ── HOLD layer (generational winner inflection points) ──────────────
        try:
            hold_slots = HOLD_MAX - len(self.hold_positions)
            if hold_slots > 0:
                for symbol in self.watchlist:
                    if hold_slots <= 0:
                        break
                    if symbol in self.hold_positions:
                        continue
                    try:
                        # Fetch 4 years for reliable ATH / DaysSinceATH
                        raw = yf.download(symbol, period="4y", interval="1d",
                                          progress=False, auto_adjust=True)
                        if raw.empty or len(raw) < 100:
                            continue
                        if isinstance(raw.columns, pd.MultiIndex):
                            raw.columns = [c[0] for c in raw.columns]
                        # hold_classifier expects Title-case columns
                        col_map = {c: c.title() for c in raw.columns}
                        raw = raw.rename(columns=col_map)
                        if "Close" not in raw.columns:
                            continue
                        as_of = pd.Timestamp(raw.index[-1])
                        sig = is_hold_candidate(symbol, raw, as_of)
                        if sig is None:
                            continue
                        # Size: 30% equity, min 1 share
                        hold_price = float(raw["Close"].iloc[-1])
                        hold_qty   = max(1, int((equity * HOLD_ALLOC) / hold_price))
                        if _is_order_halted(
                            f"place_order HOLD {symbol} buy qty={hold_qty}"
                        ):
                            continue
                        order = self.broker.place_order(symbol, hold_qty, "buy")
                        if order.get("status") in ("filled", "accepted", "new", "pending_new", "simulated"):
                            pos = {
                                "symbol":         symbol,
                                "entry_price":    hold_price,
                                "entry_date":     date.today().isoformat(),
                                "qty":            hold_qty,
                                "highest_close":  hold_price,
                                "pattern":        sig.pattern,
                                "score":          round(sig.score, 2),
                                "order_id":       order.get("id", ""),
                            }
                            self.hold_positions[symbol] = pos
                            _save_hold_positions(self.hold_positions)
                            log_trade({
                                "date":        date.today().isoformat(),
                                "symbol":      symbol,
                                "layer":       "HOLD",
                                "action":      "entry",
                                "pattern":     sig.pattern,
                                "entry_date":  date.today().isoformat(),
                                "entry_price": hold_price,
                                "qty":         hold_qty,
                                "score":       round(sig.score, 2),
                                "adx":         round(sig.adx, 1),
                                "rsi":         round(sig.rsi, 1),
                                "order_id":    order.get("id", ""),
                            })
                            notifier.send_alert(
                                f"HOLD ENTRY: {symbol} ({sig.pattern}) x{hold_qty} "
                                f"@ ${hold_price:.2f} | Score: {sig.score:.1f}",
                                "CRITICAL",
                            )
                            logger.info(
                                f"HOLD ENTRY: {symbol} {sig.pattern} x{hold_qty} "
                                f"@ {hold_price:.2f} | score={sig.score:.1f}"
                            )
                            hold_slots -= 1
                    except Exception as _he:
                        logger.error(f"HOLD scan error ({symbol}): {_he}")
        except Exception as e:
            logger.error(f"HOLD layer error: {e}")

        # ── MOONSHOT layer (long calls on score ≥ 8.5 tickers) ──────────────
        try:
            moon_closed = self.moonshot.check_exits({})
            for c in moon_closed:
                logger.info(f"MOONSHOT EXIT logged: {c.get('symbol')} pnl=${c.get('pnl', 0):+.2f}")
                log_trade({
                    "date":          date.today().isoformat(),
                    "symbol":        c.get("symbol", ""),
                    "layer":         "MOONSHOT",
                    "action":        "exit",
                    "entry_date":    c.get("entry_date", ""),
                    "exit_date":     date.today().isoformat(),
                    "contract":      c.get("contract", ""),
                    "qty":           c.get("qty", 0),
                    "entry_price":   c.get("entry_premium", 0.0),
                    "exit_price":    c.get("exit_premium", 0.0),
                    "pnl":           c.get("pnl", 0.0),
                    "pnl_pct":       round((c.get("exit_premium", 0) - c.get("entry_premium", 1)) / c.get("entry_premium", 1), 4) if c.get("entry_premium") else 0.0,
                    "exit_reason":   c.get("exit_reason", ""),
                    "days_held":     c.get("days_held", 0),
                    "score":         c.get("score", 0.0),
                    "iv_rank":       c.get("iv_rank", 0.0),
                })
            moon_order = self.moonshot.check_entry(signal_block, spy_bull)
            if moon_order:
                logger.info(f"MOONSHOT order placed: {moon_order}")
                # Entry logged inside MoonshotLayer.check_entry via self.positions append
                _moon_pos = self.moonshot.positions[-1] if self.moonshot.positions else {}
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      _moon_pos.get("symbol", ""),
                    "layer":       "MOONSHOT",
                    "action":      "entry",
                    "entry_date":  date.today().isoformat(),
                    "contract":    _moon_pos.get("contract", ""),
                    "qty":         _moon_pos.get("qty", 0),
                    "entry_price": _moon_pos.get("entry_premium", 0.0),
                    "score":       _moon_pos.get("score", 0.0),
                    "iv_rank":     _moon_pos.get("iv_rank", 0.0),
                    "expiry":      _moon_pos.get("expiry", ""),
                    "order_id":    moon_order.get("id", ""),
                })
        except Exception as e:
            logger.error(f"MOONSHOT layer error: {e}")

        # ── WHEEL layer (CSP/CC premium income) ──────────────────────────────
        try:
            wheel_closed = self.wheel.check_exits_and_rolls({})
            for c in wheel_closed:
                logger.info(f"WHEEL action={c.get('action')} {c.get('symbol')} pnl=${c.get('pnl', 0):+.2f}")
                _w_pnl = c.get("pnl", 0.0)
                _w_credit = c.get("credit", 0.0)
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      c.get("symbol", ""),
                    "layer":       "WHEEL",
                    "action":      c.get("action", "exit"),
                    "leg":         c.get("leg", ""),
                    "entry_date":  c.get("entry_date", ""),
                    "exit_date":   date.today().isoformat(),
                    "contract":    c.get("contract", ""),
                    "qty":         c.get("qty", 0),
                    "entry_price": _w_credit,
                    "exit_price":  c.get("exit_mid", _w_credit),
                    "strike":      c.get("strike", 0.0),
                    "expiry":      c.get("expiry", ""),
                    "pnl":         _w_pnl,
                    "pnl_pct":     round(_w_pnl / (_w_credit * c.get("qty", 1) * 100), 4) if _w_credit and c.get("qty") else 0.0,
                    "exit_reason": c.get("action", ""),
                    "iv_rank":     c.get("iv_rank", 0.0),
                })
            # Pass signal_block as a single-element list matching WheelLayer's expected format
            wheel_opened = self.wheel.check_entries(self.wheel.scan_candidates([signal_block]))
            if wheel_opened:
                logger.info(f"WHEEL positions opened: {[p.get('symbol') for p in wheel_opened]}")
                for w in wheel_opened:
                    log_trade({
                        "date":        date.today().isoformat(),
                        "symbol":      w.get("symbol", ""),
                        "layer":       "WHEEL",
                        "action":      "entry",
                        "leg":         w.get("leg", "CSP"),
                        "entry_date":  date.today().isoformat(),
                        "contract":    w.get("contract", ""),
                        "qty":         w.get("qty", 0),
                        "entry_price": w.get("credit", 0.0),
                        "strike":      w.get("strike", 0.0),
                        "expiry":      w.get("expiry", ""),
                        "iv_rank":     w.get("iv_rank", 0.0),
                    })
        except Exception as e:
            logger.error(f"WHEEL layer error: {e}")

        # ── FOREX layer (FX ETF directional exposure) ────────────────────────
        try:
            fx_closed = self.forex.check_exits()
            for c in fx_closed:
                logger.info(f"FOREX EXIT: {c.get('etf')} pnl=${c.get('pnl', 0):+.2f}")
                _fx_entry = c.get("entry_price", 0.0)
                _fx_exit  = c.get("exit_price", 0.0)
                _fx_qty   = c.get("qty", 1)
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      c.get("etf", ""),
                    "layer":       "FOREX",
                    "action":      "exit",
                    "entry_date":  c.get("entry_date", ""),
                    "exit_date":   date.today().isoformat(),
                    "qty":         _fx_qty,
                    "entry_price": _fx_entry,
                    "exit_price":  _fx_exit,
                    "pnl":         c.get("pnl", 0.0),
                    "pnl_pct":     round((_fx_exit - _fx_entry) / _fx_entry, 4) if _fx_entry else 0.0,
                    "exit_reason": c.get("exit_reason", ""),
                    "signal_key":  c.get("signal_key", ""),
                    "confidence":  c.get("confidence", 0.0),
                })
            fx_opened = self.forex.check_entries(signal_block)
            if fx_opened:
                logger.info(f"FOREX positions opened: {[p.get('etf') for p in fx_opened]}")
                for fx in fx_opened:
                    log_trade({
                        "date":        date.today().isoformat(),
                        "symbol":      fx.get("etf", ""),
                        "layer":       "FOREX",
                        "action":      "entry",
                        "entry_date":  date.today().isoformat(),
                        "qty":         fx.get("qty", 0),
                        "entry_price": fx.get("entry_price", 0.0),
                        "signal_key":  fx.get("signal_key", ""),
                        "confidence":  fx.get("confidence", 0.0),
                        "direction":   fx.get("direction", ""),
                        "rationale":   fx.get("rationale", ""),
                    })
        except Exception as e:
            logger.error(f"FOREX layer error: {e}")

        # ── FUTURES layer (leveraged ETF proxies, max 10d hold) ──────────────
        try:
            fut_closed = self.futures.check_exits()
            for c in fut_closed:
                logger.info(f"FUTURES EXIT: {c.get('etf')} pnl=${c.get('pnl', 0):+.2f}")
                _ft_entry = c.get("entry_price", 0.0)
                _ft_exit  = c.get("exit_price", 0.0)
                _ft_qty   = c.get("qty", 1)
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      c.get("etf", ""),
                    "layer":       "FUTURES",
                    "action":      "exit",
                    "entry_date":  c.get("entry_date", ""),
                    "exit_date":   date.today().isoformat(),
                    "qty":         _ft_qty,
                    "entry_price": _ft_entry,
                    "exit_price":  _ft_exit,
                    "pnl":         c.get("pnl", 0.0),
                    "pnl_pct":     round((_ft_exit - _ft_entry) / _ft_entry, 4) if _ft_entry else 0.0,
                    "exit_reason": c.get("exit_reason", ""),
                    "days_held":   c.get("days_held", 0),
                    "signal_key":  c.get("signal_key", ""),
                    "confidence":  c.get("confidence", 0.0),
                })
            spy_trend = "bull" if spy_bull else "bear"
            fut_opened = (
                self.futures.check_entries(signal_block, spy_trend)
                if FUTURES_LAYER_ENABLED else []
            )
            if not FUTURES_LAYER_ENABLED:
                logger.info(
                    "FUTURES entries disabled (FUTURES_LAYER_ENABLED=False) — "
                    "exits still active; existing positions wind down normally."
                )
            if fut_opened:
                logger.info(f"FUTURES positions opened: {[p.get('etf') for p in fut_opened]}")
                for ft in fut_opened:
                    log_trade({
                        "date":        date.today().isoformat(),
                        "symbol":      ft.get("etf", ""),
                        "layer":       "FUTURES",
                        "action":      "entry",
                        "entry_date":  date.today().isoformat(),
                        "qty":         ft.get("qty", 0),
                        "entry_price": ft.get("entry_price", 0.0),
                        "signal_key":  ft.get("signal_key", ""),
                        "confidence":  ft.get("confidence", 0.0),
                        "rationale":   ft.get("rationale", ""),
                    })
        except Exception as e:
            logger.error(f"FUTURES layer error: {e}")

        # ── SCALP layer (intraday ORB, 20% equity, EOD hard close 3:50 PM ET) ─
        try:
            # Always run check_exits every cycle (handles EOD force-close + broker fills)
            scalp_closed = self.scalp.check_exits()
            for c in scalp_closed:
                exit_reason = c.get("exit_reason", "unknown")
                pnl         = c.get("pnl", 0.0)
                logger.info(
                    f"SCALP EXIT [{exit_reason}]: {c.get('symbol')} x{c.get('qty')} "
                    f"entry={c.get('entry_price',0):.2f} exit={c.get('exit_price',0):.2f} "
                    f"pnl=${pnl:+.2f}"
                )
                log_trade({
                    "date":         date.today().isoformat(),
                    "symbol":       c.get("symbol", ""),
                    "layer":        "SCALP",
                    "action":       "exit",
                    "entry_date":   c.get("entry_date", ""),
                    "exit_date":    date.today().isoformat(),
                    "entry_time":   c.get("entry_time", ""),
                    "qty":          c.get("qty", 0),
                    "entry_price":  c.get("entry_price", 0.0),
                    "exit_price":   c.get("exit_price", 0.0),
                    "pnl":          pnl,
                    "pnl_pct":      c.get("pnl_pct", 0.0),
                    "exit_reason":  exit_reason,
                    "or_high":      c.get("or_high", 0.0),
                    "or_low":       c.get("or_low", 0.0),
                    "vol_ratio":    c.get("vol_ratio", 0.0),
                })

            # scan_entries only fires during 9:45–11:00 AM entry window
            scalp_entered = self.scalp.scan_entries({})
            for se in scalp_entered:
                logger.info(
                    f"SCALP ENTRY logged: {se.get('symbol')} x{se.get('qty')} "
                    f"@ {se.get('entry_price',0):.2f}"
                )
                log_trade({
                    "date":         date.today().isoformat(),
                    "symbol":       se.get("symbol", ""),
                    "layer":        "SCALP",
                    "action":       "entry",
                    "entry_date":   se.get("entry_date", ""),
                    "entry_time":   se.get("entry_time", ""),
                    "qty":          se.get("qty", 0),
                    "entry_price":  se.get("entry_price", 0.0),
                    "stop_price":   se.get("stop_price", 0.0),
                    "target_price": se.get("target_price", 0.0),
                    "or_high":      se.get("or_high", 0.0),
                    "or_low":       se.get("or_low", 0.0),
                    "vol_ratio":    se.get("vol_ratio", 0.0),
                    "order_id":     se.get("order_id", ""),
                })
        except Exception as e:
            logger.error(f"SCALP layer error: {e}")

        # Persist top candidates and macro snapshot for daily_status.py
        self._save_scan_artifacts(signals, signal_block, decider)

    def _check_fills(self) -> None:
        """Poll Alpaca for confirmed fills and upgrade pending_fill positions to open."""
        if not hasattr(self.broker, "get_filled_orders"):
            return
        pending = {sym: pos for sym, pos in self.open_positions.items()
                   if pos.fill_status == "pending_fill"}
        if not pending:
            return
        try:
            filled_by_id = {o["id"]: o for o in self.broker.get_filled_orders() if "id" in o}
            for sym, pos in pending.items():
                order = filled_by_id.get(pos.order_id)
                if order:
                    intended = pos.entry_price
                    fill_price = float(order.get("filled_avg_price") or intended)
                    # Slippage tracking — only meaningful when both prices are known.
                    if intended > 0 and fill_price > 0:
                        slip_bps = (fill_price - intended) / intended * 10_000
                        # Slippage is adverse for the bot if it's positive on a BUY
                        # (paid more) or negative on a SELL (received less).
                        adverse = (
                            (pos.action == "BUY" and slip_bps > 0)
                            or (pos.action == "SELL" and slip_bps < 0)
                        )
                        sign = "+" if slip_bps >= 0 else ""
                        flag = "ADVERSE" if adverse else "favorable"
                        logger.info(
                            f"Fill confirmed: {sym} {pos.action} intended={intended:.2f} "
                            f"filled={fill_price:.2f} slippage={sign}{slip_bps:.1f}bps ({flag})"
                        )
                    else:
                        logger.info(f"Fill confirmed: {sym} @ ${fill_price:.2f}")
                    # Recompute stop from the ACTUAL fill price, not the
                    # intended entry. Without this, a slipped fill (e.g.
                    # signal 738.02 → actual 738.58) leaves stop_loss
                    # anchored to the stale intended entry, so re-entries
                    # or compliance remediation can inherit a stop too
                    # close to the new fill (2026-05-29 QQQ ping-pong).
                    if fill_price > 0 and intended > 0 and abs(fill_price - intended) > 0.01:
                        stop_dist = abs(intended - pos.stop_loss)
                        if stop_dist > 0:
                            new_stop = (
                                fill_price - stop_dist if pos.action == "BUY"
                                else fill_price + stop_dist
                            )
                            pos.stop_loss = round(new_stop, 2)
                            logger.info(
                                f"{sym}: stop_loss re-anchored to fill "
                                f"({fill_price:.2f}) → {pos.stop_loss:.2f} "
                                f"(stop_dist preserved at {stop_dist:.2f})"
                            )
                    pos.entry_price = fill_price
                    pos.fill_status = "open"
                    # C-TRADELOG-FILL-001 (2026-06-08): persist the confirmed
                    # fill back to trade_log.jsonl so reporters/dashboards see
                    # the actual fill price instead of the pending placeholder.
                    if pos.order_id:
                        updated = update_trade_log_fill(pos.order_id, fill_price)
                        if not updated:
                            logger.warning(
                                f"_check_fills: could not update trade_log "
                                f"for {sym} order_id={pos.order_id[:8]} "
                                f"— entry may have been already updated or "
                                f"order_id not found."
                            )
        except Exception as e:
            logger.warning(f"_check_fills error: {e}")

    def _reconcile_stop_fills(self) -> None:
        """Reconcile broker-side stop fills against the internal book.

        The bot arms a GTC stop leg at the broker (the entry bracket, then a
        cancel+replace on every trail/break-even update — see
        ``_update_stop_order``), so ``pos.stop_order_id`` always points at the
        currently-live protective stop. The monitor loop normally detects an
        exit with a *close-based* test (``close <= effective_stop``). That test
        MISSES a stop that filled on an intrabar wick when the daily close then
        recovers ABOVE the stop — the common failure mode for the tight
        break-even-clamped stop, which sits right at entry. The position then
        lingers in ``self.open_positions`` even though the broker is already
        flat, which suppresses ``_close_position``'s hedge-release path and
        strands the protective option leg (the 2026-06-04 SPY put orphan).

        Fix: poll the broker's recently-filled orders and, for any open
        position whose live ``stop_order_id`` is among them, settle the
        position in the book via ``_close_position`` (logs the exit, releases
        BP, releases hedges, deletes from the book). ``_close_position`` places
        NO broker order, so this can never double-sell shares the stop already
        disposed of. Catches break-even AND ordinary/trailing stop fills — both
        flow through the same ``stop_order_id``.
        """
        if not self.open_positions or not hasattr(self.broker, "get_filled_orders"):
            return

        # Only entry-confirmed positions that carry a live stop leg can have a
        # stop fill to reconcile.
        tracked = {
            pos.stop_order_id: (sym, pos)
            for sym, pos in self.open_positions.items()
            if getattr(pos, "stop_order_id", "") and pos.fill_status == "open"
        }
        if not tracked:
            return

        try:
            filled = self.broker.get_filled_orders()
        except Exception as e:
            logger.warning(f"_reconcile_stop_fills: get_filled_orders failed: {e}")
            return
        matched = [o for o in filled if o.get("id") in tracked]
        if not matched:
            return

        # Confirm broker state so a scale-in residual (a stop leg sized for the
        # original qty while the position was later doubled) cannot falsely
        # flatten the whole book. ``positions_known=False`` means the broker
        # read failed — fall back to acting on the filled-stop signal alone,
        # which still beats stranding the protective hedge.
        live_qty: Dict[str, int] = {}
        positions_known = True
        try:
            for bp in (self.broker.get_positions() or []):
                if not isinstance(bp, dict):
                    continue
                psym = bp.get("symbol")
                if not psym:
                    continue
                try:
                    live_qty[psym] = abs(int(float(bp.get("qty", 0) or 0)))
                except (TypeError, ValueError):
                    pass
        except Exception as e:
            logger.warning(f"_reconcile_stop_fills: get_positions failed: {e}")
            positions_known = False

        for order in matched:
            symbol, pos = tracked[order["id"]]
            if symbol not in self.open_positions:
                continue  # already settled earlier this pass

            residual = live_qty.get(symbol, 0)
            if positions_known and residual > 0:
                logger.warning(
                    f"{symbol}: stop leg {order['id'][:8]} filled but broker "
                    f"still holds {residual} sh — book NOT reconciled "
                    f"(residual left for the compliance scan to re-arm)."
                )
                continue

            try:
                fill_price = float(order.get("filled_avg_price") or 0.0)
            except (TypeError, ValueError):
                fill_price = 0.0
            if fill_price <= 0:
                fill_price = pos.stop_loss or pos.entry_price

            # Label the exit: a stop clamped to (or past) the break-even floor
            # reads as a break-even stop; otherwise a protective/trailing stop.
            be = SwingTradingBot._break_even_price(
                pos.entry_price, pos.position_size, pos.action
            )
            if pos.action == "BUY":
                is_be = pos.stop_loss >= be - 0.01
            else:
                is_be = pos.stop_loss <= be + 0.01
            reason = "break_even_stop_fill" if is_be else "stop_fill_reconciled"

            logger.info(
                f"{symbol}: broker stop leg {order['id'][:8]} FILLED @ "
                f"{fill_price:.2f} (stop={pos.stop_loss:.2f} "
                f"entry={pos.entry_price:.2f}) — reconciling book + releasing "
                f"hedge [{reason}]"
            )
            self._close_position(symbol, pos, fill_price, reason)

    def _save_scan_artifacts(self, signals: list, signal_block: dict, decider) -> None:
        """Write scan_candidates.json and macro_cache.json to the reports directory."""
        reports_dir = os.path.join(os.path.dirname(__file__), "reports")
        try:
            os.makedirs(reports_dir, exist_ok=True)
        except Exception:
            return

        # Top 5 scan candidates
        try:
            candidates = [
                {
                    "symbol":            s.symbol,
                    "action":            s.action,
                    "confluence_score":  s.confluence_score,
                    "regime":            s.regime,
                    "risk_reward":       s.risk_reward,
                    "signals_triggered": s.signals_triggered,
                }
                for s in signals[:5]
            ]
            with open(os.path.join(reports_dir, "scan_candidates.json"), "w") as fh:
                json.dump(candidates, fh, indent=2, default=str)
        except Exception as e:
            logger.warning(f"Could not save scan_candidates.json: {e}")

        # Macro cache (structure mirrors signal_block from macro_sentinel)
        try:
            macro_cache = {
                "timestamp":           signal_block.get("timestamp", datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")),
                "risk_score":          signal_block.get("risk_score", 0),
                "halt_trading":        decider.halt_trading,
                "geopolitical_events": signal_block.get("geopolitical_events", []),
                "news_sentiment":      signal_block.get("news_sentiment", {}),
            }
            with open(os.path.join(reports_dir, "macro_cache.json"), "w") as fh:
                json.dump(macro_cache, fh, indent=2, default=str)
        except Exception as e:
            logger.warning(f"Could not save macro_cache.json: {e}")

    # ── Portfolio Compliance Scan ─────────────────────────────
    def _portfolio_compliance_scan(self) -> None:
        """
        Audit every open broker position and ensure each has:
          - a live stop-loss order
          - a live take-profit limit order
          - (where applicable) an options hedge for large positions
        Places any missing remediation orders and logs every fix.
        Never raises — compliance failures must not block the main scan loop.
        Addresses the JPM incident: stuck "held" bracket legs are treated as
        not-live so a fresh GTC stop/TP is placed when needed.
        """
        # ── Snapshot broker state ────────────────────────────────────────
        try:
            raw_positions = self.broker.get_positions()
        except Exception as e:
            logger.warning(f"COMPLIANCE: get_positions failed — scan aborted: {e}")
            return

        # Normalize positions to a list of dicts across broker shapes
        positions: list = []
        if isinstance(raw_positions, dict):
            for sym, p in raw_positions.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw_positions, list):
            positions = list(raw_positions)

        if not positions:
            return

        if not hasattr(self.broker, "get_open_orders"):
            logger.info("COMPLIANCE: broker has no get_open_orders — skipping scan.")
            return

        try:
            open_orders = self.broker.get_open_orders() or []
        except Exception as e:
            logger.warning(f"COMPLIANCE: get_open_orders failed — scan aborted: {e}")
            return

        # Treat "held" (and other non-live statuses) as not-active. The JPM incident
        # showed bracket child legs can sit in "held" forever in paper trading.
        _LIVE_STATUSES = {
            "new", "accepted", "partially_filled", "pending_new",
            "accepted_for_bidding", "replaced",
        }
        live_orders = [
            o for o in open_orders
            if (o.get("status") or "new").lower() in _LIVE_STATUSES
        ]

        # Index by (symbol, side, type) for dedup
        orders_by_key: dict = {}
        for o in live_orders:
            sym = o.get("symbol", "")
            key = (
                sym,
                (o.get("side") or "").lower(),
                (o.get("type") or "").lower(),
            )
            orders_by_key.setdefault(key, []).append(o)

        # Equity for hedge-threshold check
        try:
            equity = float(self.broker.get_account().get("equity", 0.0)) or 0.0
        except Exception:
            equity = 0.0

        checked = 0
        remediated = 0

        for bp in positions:
            checked += 1
            symbol = bp.get("symbol") or (bp.get("instrument") or {}).get("symbol", "")
            if not symbol:
                continue

            # Skip option (OCC-symbol) positions: this scan manages EQUITY
            # stop/TP via OCO, and Alpaca rejects complex orders on options
            # (422 code 42210000). Protective option legs are managed by the
            # hedge-release path, not here. (Coordinator-approved 2026-06-03.)
            if _OCC_PREFIX_RE.match(symbol.upper()):
                continue

            # Determine qty + side across broker shapes
            try:
                if "qty" in bp:  # Alpaca / Sim
                    qty_signed = int(float(bp.get("qty", 0) or 0))
                    side_raw = (bp.get("side") or "").lower()
                    side = side_raw if side_raw in ("long", "short") else (
                        "short" if qty_signed < 0 else "long"
                    )
                else:  # Schwab
                    long_q  = int(float(bp.get("longQuantity", 0) or 0))
                    short_q = int(float(bp.get("shortQuantity", 0) or 0))
                    if short_q > 0:
                        qty_signed, side = -short_q, "short"
                    elif long_q > 0:
                        qty_signed, side = long_q, "long"
                    else:
                        continue
            except Exception as e:
                logger.warning(f"COMPLIANCE: {symbol} qty/side parse failed: {e}")
                continue

            qty = abs(qty_signed)
            if qty <= 0:
                continue

            close_side = "sell" if side == "long" else "buy"

            # Entry price — prefer broker avg_entry_price; fall back to tracked Position
            try:
                entry_price = float(
                    bp.get("avg_entry_price")
                    or bp.get("averagePrice")
                    or 0.0
                )
            except Exception:
                entry_price = 0.0
            tracked = self.open_positions.get(symbol)
            if entry_price <= 0 and tracked and tracked.entry_price > 0:
                entry_price = tracked.entry_price
            if entry_price <= 0:
                logger.warning(f"COMPLIANCE: {symbol} — no entry_price available, skipping.")
                continue

            # ── (a+b) Stop + TP via OCO ──────────────────────────────────
            # Alpaca shares the position's qty reservation across ALL exit-side
            # orders (held_for_orders), so a standalone stop + standalone limit
            # on the same qty conflicts with "insufficient qty available" (403,
            # code 40310000). The fix is to submit both legs as a single OCO,
            # which uses one shared reservation.
            stop_key  = (symbol, close_side, "stop")
            limit_key = (symbol, close_side, "limit")
            existing_stops  = orders_by_key.get(stop_key, [])
            existing_limits = orders_by_key.get(limit_key, [])

            if not (existing_stops and existing_limits):
                # Need at least one of the two — figure out target prices.
                # Reuse any existing leg's price; otherwise compute fresh from
                # the broker's CURRENT entry_price + ATR. Do NOT fall back to
                # tracked.stop_loss — if no live broker stop exists, the
                # tracked Position may carry stale stop_loss from a prior
                # cycle (e.g. QQQ 2026-05-29 re-entry @ $738.58 inherited the
                # prior cycle's $738.04 stop, $0.54 below fill, tripped
                # immediately). Always recompute fresh from current state.
                stop_price = 0.0
                if existing_stops:
                    try:
                        stop_price = float(existing_stops[0].get("stop_price") or 0)
                    except Exception:
                        stop_price = 0.0
                if stop_price <= 0:
                    atr_val = 0.0
                    try:
                        raw_df = self.api.get_market_data(symbol)
                        df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
                        if df is not None:
                            atr_val = float(TechnicalAnalysis.atr(df).iloc[-1])
                    except Exception as e:
                        logger.warning(f"COMPLIANCE: {symbol} ATR fetch failed: {e}")
                    stop_dist = ATR_MULT_STOP * atr_val if atr_val > 0 else entry_price * 0.03
                    stop_price = round(
                        entry_price - stop_dist if side == "long" else entry_price + stop_dist,
                        2,
                    )

                tp_price = 0.0
                if existing_limits:
                    try:
                        tp_price = float(existing_limits[0].get("limit_price") or 0)
                    except Exception:
                        tp_price = 0.0
                if tp_price <= 0:
                    # FULL_TARGET (12%) target — must match the entry-path target
                    # (TradeCalculator.calculate / _hydrate_open_positions), which
                    # use entry * (1 ± FULL_TARGET). The prior `entry ± 2.0*stop_dist`
                    # (a 2R target) capped winners early whenever the stop was tight:
                    # e.g. GS entry 1081.50 w/ stop 1031.11 → 2R tp 1182.28 vs the
                    # correct 1211.28 (= 1081.50 × 1.12). Every re-OCO'd position
                    # inherited the compressed target. BLEED_STOP fix 2026-06-15.
                    tp_price = round(
                        entry_price * (1 + FULL_TARGET) if side == "long"
                        else entry_price * (1 - FULL_TARGET),
                        2,
                    )

                # Rule 1: entry-price floor. If tracked position was ever
                # profitable, clamp the OCO stop to entry so a once-winning
                # trade cannot trail into a loss.
                if tracked is not None and tracked.entry_price > 0 and tracked.highest_close > 0:
                    # Arm Rule-1 break-even floor only after a real >=2% cushion —
                    # not on a single tick above entry (DAL 2026-06-11 churn: a
                    # scale-in fill $0.03 over entry clamped this OCO stop to
                    # break-even and the next tick filled it). See BREAKEVEN_ARM_PCT.
                    _was_prof = (
                        (side == "long"  and tracked.highest_close >= tracked.entry_price * (1 + BREAKEVEN_ARM_PCT)) or
                        (side == "short" and tracked.highest_close <= tracked.entry_price * (1 - BREAKEVEN_ARM_PCT))
                    )
                    _action = "BUY" if side == "long" else "SELL"
                    stop_price = self._floor_at_break_even(
                        tracked.entry_price, qty, _was_prof, _action, stop_price,
                    )

                # Sanity: protective ordering only — stop and tp must lie on
                # opposite sides of each other with the correct direction. The
                # Rule 1 break-even clamp can push stop slightly past entry, so
                # we no longer require entry to sit strictly between stop and tp.
                if side == "long" and not (0 < stop_price < tp_price):
                    logger.warning(
                        f"COMPLIANCE: {symbol} long OCO prices look wrong "
                        f"(stop={stop_price} entry={entry_price} tp={tp_price}); skipping."
                    )
                elif side == "short" and not (0 < tp_price < stop_price):
                    logger.warning(
                        f"COMPLIANCE: {symbol} short OCO prices look wrong "
                        f"(tp={tp_price} entry={entry_price} stop={stop_price}); skipping."
                    )
                elif not hasattr(self.broker, "submit_oco_order"):
                    logger.warning(
                        f"COMPLIANCE: {symbol} broker has no submit_oco_order — "
                        f"cannot remediate stop/TP."
                    )
                else:
                    # Cancel any existing exit-side orders for this symbol so their
                    # qty reservation releases before we submit the OCO. Log each
                    # one with id+type+price so the user can audit the replacement.
                    to_cancel = [o for o in (existing_stops + existing_limits) if o.get("id")]
                    cancel_ids = [o["id"] for o in to_cancel]
                    if to_cancel:
                        details = ", ".join(
                            f"{o.get('type')}@"
                            f"{o.get('stop_price') or o.get('limit_price') or '?'}"
                            f"({o['id'][:8]})"
                            for o in to_cancel
                        )
                        logger.info(
                            f"COMPLIANCE: {symbol} replacing {len(to_cancel)} "
                            f"exit order(s) with OCO — cancelling: {details}"
                        )
                    if cancel_ids and hasattr(self.broker, "cancel_order_by_id"):
                        for oid in cancel_ids:
                            try:
                                self.broker.cancel_order_by_id(oid)
                            except Exception as e:
                                logger.warning(
                                    f"COMPLIANCE: {symbol} cancel orphan {oid[:8]} "
                                    f"failed (continuing): {e}"
                                )
                            margin_ledger.release(oid)
                        # Cancel is async — poll until qty_available reflects it.
                        if hasattr(self.broker, "wait_for_qty_available"):
                            self.broker.wait_for_qty_available(symbol, max_wait=5.0)

                    try:
                        result = self.broker.submit_oco_order(
                            symbol=symbol,
                            qty=qty,
                            side=close_side,
                            stop_price=stop_price,
                            limit_price=tp_price,
                            time_in_force="gtc",
                        )
                        logger.info(
                            f"COMPLIANCE: Placed OCO for {symbol} "
                            f"stop={stop_price} tp={tp_price} "
                            f"parent={result.get('limit_id','')[:8]} "
                            f"stop_leg={result.get('stop_leg_id','')[:8]} "
                            f"(replaced {len(cancel_ids)} order(s))"
                        )
                        remediated += 1
                        _new_stop_leg = result.get("stop_leg_id", "")
                        if _new_stop_leg:
                            margin_ledger.encumber(
                                symbol=symbol,
                                qty=qty,
                                price=stop_price,
                                order_id=_new_stop_leg,
                            )
                        if tracked:
                            tracked.stop_order_id    = _new_stop_leg or tracked.stop_order_id
                            tracked.tp_order_id      = result.get("limit_id", "")    or tracked.tp_order_id
                            tracked.stop_loss        = stop_price
                            tracked.take_profit_full = tp_price
                        # Mark both legs as present so downstream logic skips.
                        orders_by_key.setdefault(stop_key, []).append({
                            "id":         result.get("stop_leg_id", ""),
                            "symbol":     symbol,
                            "side":       close_side,
                            "type":       "stop",
                            "stop_price": str(stop_price),
                        })
                        orders_by_key.setdefault(limit_key, []).append({
                            "id":          result.get("limit_id", ""),
                            "symbol":      symbol,
                            "side":        close_side,
                            "type":        "limit",
                            "limit_price": str(tp_price),
                        })
                    except Exception as e:
                        logger.error(f"COMPLIANCE: OCO placement failed for {symbol}: {e}")
            else:
                # Both a stop and a limit are already open for this position.
                # Verify they actually cover the full qty — JPM-style state can
                # have a 102-share stop on a 476-share short with three orphan
                # limit legs, leaving 374 shares unprotected and 272+ in stale
                # bracket children. Don't auto-clean (destructive when both
                # legs exist), but loudly flag so the user can intervene.
                stop_qty_total  = sum(
                    int(float(o.get("qty") or 0)) for o in existing_stops
                )
                limit_qty_total = sum(
                    int(float(o.get("qty") or 0)) for o in existing_limits
                )
                if stop_qty_total != qty or limit_qty_total != qty:
                    ids_stops  = [
                        (o.get("id", "")[:8], int(float(o.get("qty") or 0)),
                         o.get("stop_price"))
                        for o in existing_stops
                    ]
                    ids_limits = [
                        (o.get("id", "")[:8], int(float(o.get("qty") or 0)),
                         o.get("limit_price"))
                        for o in existing_limits
                    ]
                    logger.warning(
                        f"COMPLIANCE: {symbol} partial/uneven exit coverage — "
                        f"position={qty}, stops={stop_qty_total} {ids_stops}, "
                        f"limits={limit_qty_total} {ids_limits}. "
                        f"Auto-remediation skipped (both leg types present). "
                        f"Manual cleanup recommended: cancel stale legs then "
                        f"let the scanner place a fresh full-qty OCO."
                    )

            # ── (c) Hedge check (notional > 15% equity OR high realized vol) ─
            notional = qty * entry_price
            _vol_hedge_required = self._is_high_iv(symbol)
            if equity > 0 and (notional > equity * 0.15 or _vol_hedge_required):
                # OCC symbols embed the underlying ticker followed by 6-digit YYMMDD.
                # Detect any live option order whose symbol begins with this ticker + digit.
                has_hedge = False

                # (1) active_hedges.json sidecar is the source-of-truth tracker.
                #     A filled put leaves no resting order, so the open-order
                #     scan below would never see it — check the sidecar first.
                _hedge_records = _read_active_hedges()
                _rec = _hedge_records.get(symbol) or _hedge_records.get(symbol.upper())
                if isinstance(_rec, dict) and _rec.get("symbol"):
                    has_hedge = True

                # (2) Actual broker option positions. A filled long put whose
                #     OCC root is this underlying is a live hedge even with no
                #     resting order — this is the case the old code missed.
                if not has_hedge:
                    for bp in positions:
                        osym = (bp.get("symbol") or "").upper()
                        m = _OCC_PREFIX_RE.match(osym)
                        if not m or m.group(1) != symbol.upper():
                            continue
                        opt_type = osym[len(m.group(1)) + 6]  # 'C' or 'P'
                        if opt_type != "P":
                            continue
                        # Long detection across broker position shapes.
                        _side = (bp.get("side") or "").lower()
                        try:
                            _q = float(bp.get("qty", 0) or 0)
                        except Exception:
                            _q = 0.0
                        if _side == "long" or _q > 0:
                            has_hedge = True
                            break

                # (3) Fall back to scanning open orders — a hedge order still
                #     working but not yet filled.
                if not has_hedge:
                    for o in live_orders:
                        osym = o.get("symbol", "") or ""
                        if (
                            osym.startswith(symbol)
                            and len(osym) > len(symbol)
                            and osym[len(symbol)].isdigit()
                        ):
                            has_hedge = True
                            break
                if not has_hedge:
                    try:
                        hedge_action = "BUY" if side == "long" else "SELL"
                        self._place_hedge(symbol, hedge_action, qty, entry_price)
                        logger.info(
                            f"COMPLIANCE: Placed missing hedge for {symbol} "
                            f"(notional ${notional:.0f} > 15% equity)"
                        )
                        remediated += 1
                    except Exception as e:
                        logger.error(f"COMPLIANCE: hedge placement failed for {symbol}: {e}")

        logger.info(
            f"COMPLIANCE SCAN: {checked} positions checked, {remediated} remediated."
        )

        # ── Stop-trail performance monitor (per-cycle hook) ──────────────
        try:
            self._update_trailing_stops(positions, orders_by_key)
        except Exception as _te:
            logger.error(f"TRAIL: _update_trailing_stops crashed (continuing): {_te}")

    # ── Stop Trail Performance Monitor ────────────────────────
    def _update_trailing_stops(self, positions: list, orders_by_key: dict) -> None:
        """
        Per-cycle trailing-stop monitor.
        For every open broker position:
          - Compute entry/current/ATR/unrealized_pct/distance-to-stop metrics
          - Track per-symbol high-water mark of unrealized P&L
          - Append a row to logs/stop_trail_log.csv
        Also detects positions that disappeared since the last cycle and
        writes a stop-out autopsy row. Never raises - failures must not
        block the compliance scan loop. ASCII-only log strings.

        Trail update frequency guard: the actual stop-tightening branch
        (placeholder here) is gated by self._last_trail_update so it
        only fires once per 30 minutes per symbol.
        """
        now_ts = time.time()
        ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        current_open: set = set()

        for bp in positions:
            try:
                symbol = bp.get("symbol") or (bp.get("instrument") or {}).get("symbol", "")
                if not symbol:
                    continue

                # Skip option (OCC-symbol) positions: put/call hedges have no
                # trailing stops, and fetching equity daily bars for an option
                # symbol is wasteful and emits "only 200 bars" log noise.
                # Protective option legs are managed by the hedge-release path.
                # Mirrors the _OCC_PREFIX_RE skip in _portfolio_compliance_scan.
                if _OCC_PREFIX_RE.match(symbol.upper()):
                    continue

                # Determine qty + side (cross-broker normalization)
                if "qty" in bp:
                    qty_signed = int(float(bp.get("qty", 0) or 0))
                    side_raw = (bp.get("side") or "").lower()
                    if side_raw in ("long", "short"):
                        side = side_raw
                    else:
                        side = "short" if qty_signed < 0 else "long"
                else:
                    long_q = int(float(bp.get("longQuantity", 0) or 0))
                    short_q = int(float(bp.get("shortQuantity", 0) or 0))
                    if short_q > 0:
                        qty_signed, side = -short_q, "short"
                    elif long_q > 0:
                        qty_signed, side = long_q, "long"
                    else:
                        continue
                if abs(qty_signed) <= 0:
                    continue

                # Entry price
                try:
                    entry_price = float(
                        bp.get("avg_entry_price")
                        or bp.get("averagePrice")
                        or 0.0
                    )
                except Exception:
                    entry_price = 0.0
                tracked = self.open_positions.get(symbol)
                if entry_price <= 0 and tracked and tracked.entry_price > 0:
                    entry_price = tracked.entry_price
                if entry_price <= 0:
                    continue

                current_open.add(symbol)

                # Current stop / TP from live broker orders, then tracked pos
                close_side = "sell" if side == "long" else "buy"
                stops = orders_by_key.get((symbol, close_side, "stop"), [])
                limits = orders_by_key.get((symbol, close_side, "limit"), [])
                current_stop = 0.0
                if stops:
                    try:
                        current_stop = float(stops[0].get("stop_price") or 0)
                    except Exception:
                        current_stop = 0.0
                if current_stop <= 0 and tracked and tracked.stop_loss > 0:
                    current_stop = tracked.stop_loss
                current_tp = 0.0
                if limits:
                    try:
                        current_tp = float(limits[0].get("limit_price") or 0)
                    except Exception:
                        current_tp = 0.0
                if current_tp <= 0 and tracked and tracked.take_profit_full > 0:
                    current_tp = tracked.take_profit_full

                # Fetch market data (close + ATR14)
                try:
                    raw_df = self.api.get_market_data(symbol)
                    df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
                except Exception as e:
                    logger.warning(f"TRAIL: {symbol} market data fetch failed: {e}")
                    df = None
                if df is None or len(df) < 14:
                    continue
                try:
                    current_price = float(df["close"].iloc[-1])
                    atr_val = float(TechnicalAnalysis.atr(df).iloc[-1])
                except Exception as e:
                    logger.warning(f"TRAIL: {symbol} price/ATR compute failed: {e}")
                    continue
                if not (current_price > 0):
                    continue
                if not (atr_val > 0):
                    atr_val = 0.0

                # Unrealized % (needed by the 2D conviction state)
                if side == "long":
                    unrealized_pct = (current_price - entry_price) / entry_price
                else:
                    unrealized_pct = (entry_price - current_price) / entry_price

                # -- Live re-score (diagnostic only; feeds the trail log) --
                # Re-run the entry scorer on the latest bars and apply the same
                # +0.5 macro confirmation bonus when the cached macro bias agrees
                # with this position's direction. The score is recorded for
                # post-trade analysis ONLY — it no longer drives any exit.
                # Matching the backtester (Sharpe 2.99), a held SWING position
                # exits ONLY on STOP/TARGET/DEADMONEY/TIME (see monitor_positions).
                # The old score-tie and sub-threshold conviction-band exits were
                # removed: they had no backtested edge and churned winners out of
                # trends the backtester would have held.
                pos_dir = "BUY" if side == "long" else "SELL"
                live_score = 0.0
                live_direction = "NONE"
                try:
                    live_raw, live_direction, _live_sigs = (
                        SignalScorer.score_trending(df)
                    )
                    if live_direction == pos_dir:
                        live_score = float(live_raw)
                        macro_bias = (
                            getattr(self, "_cycle_macro_biases", {}) or {}
                        ).get(symbol)
                        if (
                            (macro_bias == "bearish" and pos_dir == "SELL")
                            or (macro_bias == "bullish" and pos_dir == "BUY")
                        ):
                            live_score += 0.5
                except Exception as e:
                    logger.warning(f"TRAIL: {symbol} live re-score failed: {e}")
                    live_score = 0.0

                # -- Trailing-stop ATR multiplier (sizing only; never an exit) --
                multiplier_used = _live_trail_multiplier(unrealized_pct)

                # High-water mark: best unrealized_pct seen for this position
                hwm = self._high_water_marks.get(symbol)
                if hwm is None or unrealized_pct > hwm.get("pct", float("-inf")):
                    hwm = {"price": current_price, "pct": unrealized_pct}
                    self._high_water_marks[symbol] = hwm

                # Pullback from HWM in % of entry (always >= 0)
                if side == "long":
                    pullback_dollars = max(0.0, hwm["price"] - current_price)
                else:
                    pullback_dollars = max(0.0, current_price - hwm["price"])
                pullback_from_hwm_pct = (
                    pullback_dollars / entry_price if entry_price > 0 else 0.0
                )

                # Distance to stop
                if current_stop > 0:
                    dist_dollars = abs(current_price - current_stop)
                    distance_to_stop_pct = dist_dollars / current_price
                    distance_to_stop_atr = (
                        dist_dollars / atr_val if atr_val > 0 else 0.0
                    )
                else:
                    distance_to_stop_pct = 0.0
                    distance_to_stop_atr = 0.0

                # Desired stop from live multiplier (HWM-anchored trail).
                # Stored on the snapshot for the stop-tightening branch
                # (gated by the 30-min guard) to consume. Zeroed only when ATR
                # is unavailable — the trail never market-closes a position.
                if atr_val <= 0:
                    desired_stop = 0.0
                elif side == "long":
                    desired_stop = hwm["price"] - multiplier_used * atr_val
                else:
                    desired_stop = hwm["price"] + multiplier_used * atr_val

                # -- Break-even hard floor (Rule 1) --
                # A trade that has banked a real cushion (HWM >= BREAKEVEN_ARM_PCT
                # past entry) must never have a stop worse than break-even (entry
                # +/- exit fees). The cushion gate is REQUIRED: arming on a bare
                # HWM > entry (any fraction) yanked the ATR stop up to entry and
                # the spread filled it instantly — the DAL/LUV 2026-06-11 churn.
                # Applied every cycle; only kicks in when a stop is queued.
                was_profitable = (
                    (side == "long" and hwm["price"] >= entry_price * (1 + BREAKEVEN_ARM_PCT))
                    or (side == "short" and hwm["price"] <= entry_price * (1 - BREAKEVEN_ARM_PCT))
                )
                if was_profitable and desired_stop > 0:
                    break_even, fee_per_share = _break_even_price(
                        entry_price, abs(qty_signed), side
                    )
                    pre_clamp = desired_stop
                    if side == "long":
                        desired_stop = max(desired_stop, break_even)
                    else:
                        desired_stop = min(desired_stop, break_even)
                    if desired_stop != pre_clamp:
                        logger.info(
                            f"TRAIL: {symbol} Break-even floor: "
                            f"entry={entry_price:.2f} "
                            f"fees={fee_per_share:.4f}/sh "
                            f"break_even={break_even:.2f} "
                            f"(stop clamped from {pre_clamp:.2f} to "
                            f"{desired_stop:.2f})"
                        )

                # Rule 1: break-even floor on the broker-side trail.
                # If the position has banked a real cushion (hwm["pct"] >=
                # BREAKEVEN_ARM_PCT), the proposed stop is clamped at the
                # round-trip-fee-adjusted break-even price so a winning trade can
                # never trail back into a loss after fees. The cushion gate is
                # REQUIRED — a bare hwm pct > 0 armed break-even on a sub-percent
                # blip and the spread stopped it out (DAL/LUV 2026-06-11 churn).
                if desired_stop > 0 and hwm.get("pct", 0.0) >= BREAKEVEN_ARM_PCT and entry_price > 0:
                    _action = "BUY" if side == "long" else "SELL"
                    desired_stop = self._floor_at_break_even(
                        entry_price, abs(qty_signed), True, _action, desired_stop,
                    )

                # Append trail log row (ASCII-only)
                _append_stop_log_row(
                    _STOP_TRAIL_LOG_PATH,
                    _STOP_TRAIL_HEADER,
                    [
                        ts_str, symbol, side,
                        f"{entry_price:.4f}", f"{current_price:.4f}",
                        f"{unrealized_pct:.6f}", f"{current_stop:.4f}",
                        f"{distance_to_stop_pct:.6f}",
                        f"{distance_to_stop_atr:.4f}",
                        f"{hwm['price']:.4f}",
                        f"{pullback_from_hwm_pct:.6f}",
                        f"{live_score:.4f}",
                        f"{multiplier_used:.4f}",
                        "RUNNING",   # held until STOP/TARGET/DEADMONEY/TIME
                    ],
                )

                # Refresh snapshot for next-cycle autopsy detection
                self._position_snapshot[symbol] = {
                    "entry_price": entry_price,
                    "side": side,
                    "current_price": current_price,
                    "current_stop": current_stop,
                    "current_tp": current_tp,
                    "atr": atr_val,
                    "hwm_price": hwm["price"],
                    "hwm_pct": hwm["pct"],
                    "unrealized_pct": unrealized_pct,
                    "live_score": live_score,
                    "multiplier_used": multiplier_used,
                    "conviction_state": "RUNNING",
                    "desired_stop": desired_stop,
                }

                # -- 30-min per-symbol guard for trailing-stop adjustments --
                # Fires at most once per 30 minutes per symbol.
                # Only tightens (moves stop closer to price); never widens.
                # On broker failure: logs warning and leaves existing stop in
                # place — position is never orphaned.
                last_upd = self._last_trail_update.get(symbol, 0.0)
                if now_ts - last_upd >= 1800.0:
                    self._last_trail_update[symbol] = now_ts
                    tracked = self.open_positions.get(symbol)
                    tighten_ok = (
                        desired_stop > 0
                        and tracked is not None
                        and (
                            (side == "long"  and desired_stop > tracked.stop_loss)
                            or (side == "short" and desired_stop < tracked.stop_loss)
                        )
                    )
                    if tighten_ok:
                        old_stop = tracked.stop_loss
                        tracked.stop_loss = round(desired_stop, 2)
                        logger.info(
                            f"TRAIL: {symbol} 30-min stop tighten "
                            f"{old_stop:.2f} -> {tracked.stop_loss:.2f} "
                            f"(side={side} hwm={hwm['price']:.2f} "
                            f"mult={multiplier_used:.2f}x atr={atr_val:.4f})"
                        )
                        try:
                            self._update_stop_order(tracked, symbol)
                        except Exception as _trail_e:
                            # _update_stop_order absorbs its own exceptions, so
                            # this outer catch is an extra safety net only.
                            logger.warning(
                                f"TRAIL: {symbol} cancel/replace stop raised "
                                f"unexpectedly — reverting to {old_stop:.2f}: "
                                f"{_trail_e}"
                            )
                            tracked.stop_loss = old_stop

            except Exception as e:
                logger.warning(f"TRAIL: per-position update failed: {e}")

        # -- Stop-out autopsy: symbols that vanished since last cycle --
        vanished = set(self._position_snapshot.keys()) - current_open
        for symbol in list(vanished):
            try:
                snap = self._position_snapshot.pop(symbol, None)
                hwm_meta = self._high_water_marks.pop(symbol, None)
                self._last_trail_update.pop(symbol, None)
                if snap:
                    self._autopsy_stop_out(symbol, snap, hwm_meta, ts_str)
            except Exception as e:
                logger.warning(f"AUTOPSY: {symbol} autopsy failed: {e}")

    def _autopsy_stop_out(
        self,
        symbol: str,
        snap: dict,
        hwm_meta: Optional[dict],
        ts_str: str,
    ) -> None:
        """
        Write a stop-out autopsy row for a position that closed since the
        last cycle. Uses last-known snapshot as a best-effort exit proxy.
        ASCII-only output. Never raises.
        """
        try:
            entry_price = float(snap.get("entry_price", 0.0))
            side = snap.get("side", "long")
            exit_price = float(snap.get("current_price", 0.0))
            current_stop = float(snap.get("current_stop", 0.0))
            current_tp = float(snap.get("current_tp", 0.0))
            atr_val = float(snap.get("atr", 0.0))
            hwm_price = float(
                snap.get("hwm_price", entry_price)
                if (hwm_meta is None) else hwm_meta.get("price", entry_price)
            )
            hwm_pct = float(
                snap.get("hwm_pct", 0.0)
                if (hwm_meta is None) else hwm_meta.get("pct", 0.0)
            )

            if entry_price <= 0 or exit_price <= 0:
                logger.info(
                    f"AUTOPSY: {symbol} skipped - missing entry/exit price."
                )
                return

            # Exit type classification (0.5% slack for slippage)
            if side == "long":
                entry_to_exit_pct = (exit_price - entry_price) / entry_price
                gave_back_dollars = max(0.0, hwm_price - exit_price)
                if current_stop > 0 and exit_price <= current_stop * 1.005:
                    exit_type = "stop"
                elif current_tp > 0 and exit_price >= current_tp * 0.995:
                    exit_type = "tp"
                else:
                    exit_type = "manual"
            else:
                entry_to_exit_pct = (entry_price - exit_price) / entry_price
                gave_back_dollars = max(0.0, exit_price - hwm_price)
                if current_stop > 0 and exit_price >= current_stop * 0.995:
                    exit_type = "stop"
                elif current_tp > 0 and exit_price <= current_tp * 1.005:
                    exit_type = "tp"
                else:
                    exit_type = "manual"

            # Verdict: gave_back (dollars) compared to ATR multiples
            if atr_val > 0:
                ratio = gave_back_dollars / atr_val
                if ratio < 0.5:
                    verdict = "TOO_TIGHT"
                elif ratio <= 2.0:
                    verdict = "GOOD"
                else:
                    verdict = "TOO_LOOSE"
            else:
                verdict = "UNKNOWN"

            # gave_back_pct field stores dollars (per task formula "hwm - exit")
            _append_stop_log_row(
                _STOP_AUTOPSY_LOG_PATH,
                _STOP_AUTOPSY_HEADER,
                [
                    ts_str, symbol,
                    f"{entry_price:.4f}", f"{exit_price:.4f}", exit_type,
                    f"{entry_to_exit_pct:.6f}", f"{hwm_pct:.6f}",
                    f"{gave_back_dollars:.4f}", verdict,
                ],
            )

            logger.info(
                f"STOP AUTOPSY {symbol}: entry={entry_price:.2f} "
                f"exit={exit_price:.2f} HWM={hwm_price:.2f} "
                f"gave_back={gave_back_dollars:.2f} verdict={verdict}"
            )
        except Exception as e:
            logger.error(f"AUTOPSY: {symbol} write failed: {e}")

    # -- Stop calibration report (on-demand) --
    def _stop_calibration_report(self) -> Optional[str]:
        """
        Read stop_autopsy_log.csv and write a calibration summary to
        logs/stop_calibration_report.txt (overwriting each call).
        Returns the report path on success, None otherwise. ASCII-only.
        """
        try:
            if not os.path.exists(_STOP_AUTOPSY_LOG_PATH):
                logger.info("CALIBRATION: no autopsy log yet - report skipped.")
                return None

            rows: list = []
            with open(
                _STOP_AUTOPSY_LOG_PATH, "r", encoding="utf-8", newline=""
            ) as fh:
                reader = csv.DictReader(fh)
                for r in reader:
                    rows.append(r)
            if not rows:
                logger.info("CALIBRATION: autopsy log empty - report skipped.")
                return None

            total = len(rows)
            buckets: dict = {
                "TOO_TIGHT": [], "GOOD": [], "TOO_LOOSE": [], "UNKNOWN": [],
            }
            for r in rows:
                v = (r.get("stop_tightness_verdict") or "UNKNOWN").strip()
                if v not in buckets:
                    buckets[v] = []
                try:
                    gbp = float(r.get("gave_back_pct", 0.0) or 0.0)
                except Exception:
                    gbp = 0.0
                buckets[v].append(gbp)

            pct = {k: (100.0 * len(v) / total) for k, v in buckets.items()}
            avg = {k: (sum(v) / len(v)) if v else 0.0 for k, v in buckets.items()}

            too_tight_pct = pct.get("TOO_TIGHT", 0.0)
            too_loose_pct = pct.get("TOO_LOOSE", 0.0)
            if too_tight_pct > 40.0:
                recommendation = (
                    f"Loosen stops: ATR multiplier +0.25x "
                    f"({too_tight_pct:.0f}% of stops were TOO_TIGHT)."
                )
            elif too_loose_pct > 40.0:
                recommendation = (
                    f"Tighten stops: ATR multiplier -0.25x "
                    f"({too_loose_pct:.0f}% of stops were TOO_LOOSE)."
                )
            else:
                recommendation = (
                    "Stops appear well-calibrated. No change recommended."
                )

            lines = [
                "Stop Calibration Report",
                "=======================",
                f"Generated:    {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"Sample size:  {total} stop-out events",
                f"Source file:  {_STOP_AUTOPSY_LOG_PATH}",
                "",
                "Verdict distribution:",
                f"  TOO_TIGHT:  {len(buckets['TOO_TIGHT']):>4d}  ({pct['TOO_TIGHT']:5.1f}%)",
                f"  GOOD:       {len(buckets['GOOD']):>4d}  ({pct['GOOD']:5.1f}%)",
                f"  TOO_LOOSE:  {len(buckets['TOO_LOOSE']):>4d}  ({pct['TOO_LOOSE']:5.1f}%)",
                f"  UNKNOWN:    {len(buckets['UNKNOWN']):>4d}  ({pct['UNKNOWN']:5.1f}%)",
                "",
                "Average gave_back (dollars) by verdict:",
                f"  TOO_TIGHT:  {avg['TOO_TIGHT']:.2f}",
                f"  GOOD:       {avg['GOOD']:.2f}",
                f"  TOO_LOOSE:  {avg['TOO_LOOSE']:.2f}",
                "",
                f"Current ATR_MULT_STOP:  {ATR_MULT_STOP}",
                f"Recommendation:         {recommendation}",
                "",
            ]

            os.makedirs(os.path.dirname(_STOP_CALIBRATION_REPORT_PATH), exist_ok=True)
            with open(_STOP_CALIBRATION_REPORT_PATH, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
            logger.info(
                f"CALIBRATION: report written to {_STOP_CALIBRATION_REPORT_PATH} "
                f"(n={total}, too_tight={too_tight_pct:.1f}%, "
                f"too_loose={too_loose_pct:.1f}%)"
            )
            return _STOP_CALIBRATION_REPORT_PATH
        except Exception as e:
            logger.error(f"CALIBRATION: report failed: {e}")
            return None

    # ── Break-even price (Alpaca equity round-trip fees) ──────
    @staticmethod
    def _break_even_price(entry_price: float, qty: int, side: str) -> float:
        """Round-trip-fee-adjusted break-even price for an Alpaca equity trade.

        Alpaca equities have no commission. Regulatory fees fire on the
        SELL leg of the round trip:
          - FINRA TAF: $0.000119 / share, capped at $5.95 per order.
          - SEC fee:   $0.0000278 x notional (approximated with entry_price).

        For a long, the sell leg is the exit -> stop must be HIGHER than
        entry by fees-per-share to break even after exit fees.
        For a short, the sell leg is the entry -> stop (buy-back) must be
        LOWER than entry by fees-per-share to recover entry-leg fees.

        `side` accepts "BUY"/"long" for long and "SELL"/"short" for short.
        Returns entry_price unchanged for invalid inputs.
        """
        if entry_price <= 0 or qty <= 0:
            return entry_price
        taf = min(0.000119 * qty, 5.95)
        sec_fee = 0.0000278 * entry_price * qty
        fees_per_share = (taf + sec_fee) / qty
        if side in ("BUY", "long"):
            return round(entry_price + fees_per_share, 4)
        if side in ("SELL", "short"):
            return round(entry_price - fees_per_share, 4)
        return entry_price

    # ── Stop floor: profitable trades never become losses ─────
    @staticmethod
    def _floor_at_break_even(
        entry_price: float,
        qty: int,
        was_profitable: bool,
        action: str,
        proposed_stop: float,
    ) -> float:
        """Clamp a proposed stop to the break-even floor once a position
        has been profitable. The floor is `_break_even_price` (entry plus
        round-trip fees per share for longs, entry minus for shorts), not
        raw entry, so a touch-the-stop exit nets at least breakeven after
        regulatory fees. Returns proposed_stop unchanged for never-
        profitable trades or invalid inputs.
        """
        if proposed_stop <= 0 or entry_price <= 0 or qty <= 0 or not was_profitable:
            return proposed_stop
        be = SwingTradingBot._break_even_price(entry_price, qty, action)
        if action == "BUY":
            return max(proposed_stop, be)
        return min(proposed_stop, be)

    def _add_to_reentry_block(self, symbol: str, exit_reason: str) -> None:
        """Bar ``symbol`` from same-day re-entry after a CONFIRMED exit.

        MUST only be called from a confirmed-fill exit path (``_close_position``).
        A failed/rejected market exit never reaches here, so a symbol whose exit
        failed is never wrongly blocked from re-entry (GS, 2026-06-15).

        Exception: ``trailing_stop`` exits are deliberately left re-entry-eligible
        — the INTRADAY_TRAIL block already discarded the symbol from the block and
        added it to ``_trail_reentry_eligible`` so a qualified setup can re-enter.
        """
        if exit_reason == "trailing_stop":
            logger.info(
                f"{symbol}: trailing_stop exit -- same-day re-entry eligible "
                f"(score >= {MIN_SCORE_TREND} AND trend filter required)."
            )
            return
        self._same_day_exits.add(symbol)
        logger.info(
            f"{symbol}: added to same-day re-entry block (exit_reason={exit_reason}); "
            f"no re-entry until next trading day."
        )

    # ── Position close helper ─────────────────────────────────
    def _close_position(self, symbol: str, pos: "Position", exit_price: float, exit_reason: str) -> None:
        """Log trade, update daily P&L, delete from open_positions, check circuit breaker."""
        if pos.action == "BUY":
            pnl = (exit_price - pos.entry_price) * pos.position_size
            pnl_pct = (exit_price - pos.entry_price) / pos.entry_price if pos.entry_price else 0.0
        else:
            pnl = (pos.entry_price - exit_price) * pos.position_size
            pnl_pct = (pos.entry_price - exit_price) / pos.entry_price if pos.entry_price else 0.0

        today = date.today()
        hold_days = (today - pos.entry_time.date()).days

        log_trade({
            "date":                  today.isoformat(),
            "symbol":                symbol,
            "layer":                 "SWING",
            "entry_date":            pos.entry_time.date().isoformat(),
            "exit_date":             today.isoformat(),
            "entry_price":           pos.entry_price,
            "exit_price":            exit_price,
            "pnl":                   round(pnl, 2),
            "pnl_pct":               round(pnl_pct, 4),
            "exit_reason":           exit_reason,
            "signals_at_entry":      pos.signals_at_entry,
            "macro_state_at_entry":  pos.macro_state_at_entry,
            "score":                 pos.score,
            "hold_days":             hold_days,
        })

        notifier.send_alert(
            f"TRADE EXIT: {symbol} {pos.action} x{pos.position_size} | "
            f"Reason: {exit_reason} | Exit: ${exit_price:.2f} | "
            f"Entry: ${pos.entry_price:.2f} | P&L: ${pnl:+.2f} ({pnl_pct*100:+.1f}%)",
            "CRITICAL",
        )

        self.daily_realized_pnl += pnl
        # Release any BP encumbrance tied to this position's protective stop.
        # Covers both the broker stop-leg id and the parent bracket id (used
        # as a fallback at entry when the stop leg id was not yet known).
        if getattr(pos, "stop_order_id", ""):
            margin_ledger.release(pos.stop_order_id)
        if getattr(pos, "order_id", ""):
            margin_ledger.release(pos.order_id)

        # Hedge lifecycle (coordinator rule, 2026-06-10): disposition the
        # protective put by exit reason. A stop / signal-reversal / macro-veto
        # exit means the underlying went the WRONG way — the put was right and
        # is now the standalone directional trade, so RETAIN (promote) it
        # rather than releasing it. A take-profit / limit / max-hold exit
        # means the thesis completed — CLOSE the now-orphaned hedge as before.
        _disposition = _hedge_disposition_for_exit(exit_reason)
        if _disposition == "retain":
            try:
                self._retain_hedge_as_standalone(symbol, exit_reason)
            except Exception as e:
                logger.warning(
                    f"HEDGE_RETAIN: promotion for {symbol} raised: {e}"
                )
        else:
            # Release any open option hedges whose underlying matches the
            # closed stock. Two-pass design (active_hedges.json sidecar +
            # broker walk by OCC prefix) so neither stale in-memory state
            # nor a missed sidecar write can strand a contract. Best-effort.
            try:
                self._release_hedges_for_underlying(symbol)
            except Exception as e:
                logger.warning(
                    f"HEDGE_RELEASE: post-close release for {symbol} raised: {e}"
                )

            # Fix C: completeness check. If active_hedges.json still has any
            # entry for this underlying, something in the release path failed
            # silently. Log CRITICAL and sweep all worthless options as a
            # last-resort safety net. (Retain path skips this — the entry is
            # SUPPOSED to remain.)
            try:
                self._verify_hedge_release_complete(symbol)
            except Exception as e:
                logger.warning(
                    f"HEDGE_RELEASE: completeness check raised for {symbol}: {e}"
                )

        # Fix A (call site b): sweep any options that have already gone
        # to ~zero — runs after every close so a stranded contract on
        # ANY underlying gets cleaned up at the natural cadence of
        # position turnover.
        try:
            close_worthless_options(self.broker)
        except Exception as e:
            logger.warning(
                f"close_worthless_options: post-close sweep raised: {e}"
            )

        del self.open_positions[symbol]

        # Clean up intraday peak tracking for closed position (any exit path).
        # The trailing_stop path already cleaned up before calling _close_position,
        # so this is a no-op for trail exits and a safety net for all other paths.
        try:
            if symbol in self._intraday_peaks:
                del self._intraday_peaks[symbol]
                _save_position_peaks(self._intraday_peaks)
        except Exception:
            pass  # peak cleanup is best-effort; never block the close path

        # Same-day re-entry block: this symbol exited today — bar it from re-entry
        # for the rest of the calendar day so the bot cannot cycle straight back
        # into a just-closed name (DAL/BAC/GLD 2026-06-11 churn). Reached only from
        # _close_position, i.e. a CONFIRMED exit — a failed/rejected market exit
        # never gets here, so a symbol whose exit failed is never wrongly blocked.
        self._add_to_reentry_block(symbol, exit_reason)

        # The flag exits with the position: drop any one-time position-instance
        # concentration exemption so a future entry of this symbol follows normal
        # concentration rules. No-op when the symbol was never exempt.
        _revoke_concentration_exempt(symbol)

        # Portfolio daily loss circuit breaker (-5% of starting equity)
        if (
            self.daily_start_equity > 0
            and self.daily_realized_pnl < -0.05 * self.daily_start_equity
            and not self.daily_halt
        ):
            self.daily_halt = True
            msg = (
                f"Daily loss limit hit: realized P&L {self.daily_realized_pnl:+.2f} "
                f"({self.daily_realized_pnl / self.daily_start_equity * 100:.1f}% of "
                f"starting equity {self.daily_start_equity:.2f}). "
                "Halting new entries for remainder of day."
            )
            logger.warning(msg)
            notifier.send_alert(msg, "CRITICAL")

    # ── Exit Order Cancel Helper ─────────────────────────────
    def _cancel_exit_orders(self, symbol: str, pos: "Position") -> None:
        """Cancel all exit-side broker orders (stop, TP, OCO legs) for a symbol.

        Call before any bot-initiated exit to prevent double-execution
        (bot market order + resting OCO leg firing on the same position).
        Best-effort: logs warnings but never raises.
        """
        if not hasattr(self.broker, "cancel_order_by_id"):
            return

        canceled = []

        _stop_id = getattr(pos, "stop_order_id", "")
        if _stop_id:
            try:
                self.broker.cancel_order_by_id(_stop_id)
                margin_ledger.release(_stop_id)
                canceled.append(f"stop:{_stop_id[:8]}")
            except Exception as e:
                if _order_already_gone(e):
                    # 404/422: stop already filled/expired — release its hold and
                    # treat as canceled so the exit proceeds (no false warning).
                    margin_ledger.release(_stop_id)
                    canceled.append(f"stop:{_stop_id[:8]}(gone)")
                    logger.info(
                        f"CANCEL_EXIT {symbol}: stop {_stop_id[:8]} already gone "
                        f"(HTTP {_http_status_code(e)}) — proceeding with exit."
                    )
                else:
                    logger.warning(f"CANCEL_EXIT {symbol}: stop {_stop_id[:8]} cancel failed: {e}")

        _tp_id = getattr(pos, "tp_order_id", "")
        if _tp_id:
            try:
                self.broker.cancel_order_by_id(_tp_id)
                canceled.append(f"tp:{_tp_id[:8]}")
            except Exception as e:
                if _order_already_gone(e):
                    # 404/422: TP already filled/expired — nothing to cancel, the
                    # qty it was holding is free. Proceed with the exit.
                    canceled.append(f"tp:{_tp_id[:8]}(gone)")
                    logger.info(
                        f"CANCEL_EXIT {symbol}: TP {_tp_id[:8]} already gone "
                        f"(HTTP {_http_status_code(e)}) — proceeding with exit."
                    )
                else:
                    logger.warning(f"CANCEL_EXIT {symbol}: TP {_tp_id[:8]} cancel failed: {e}")

        try:
            if hasattr(self.broker, "get_open_orders"):
                _exit_side = "sell" if pos.action == "BUY" else "buy"
                for o in (self.broker.get_open_orders() or []):
                    _oid = o.get("id", "")
                    if (o.get("symbol") == symbol
                            and (o.get("side") or "").lower() == _exit_side
                            and _oid
                            and _oid not in (_stop_id, _tp_id)):
                        try:
                            self.broker.cancel_order_by_id(_oid)
                            margin_ledger.release(_oid)
                            canceled.append(f"{o.get('type', '?')}:{_oid[:8]}")
                        except Exception as e:
                            if _order_already_gone(e):
                                margin_ledger.release(_oid)
                                canceled.append(f"{o.get('type', '?')}:{_oid[:8]}(gone)")
                            # else: best-effort sweep, leave for the cancel-all pass
        except Exception as e:
            logger.warning(f"CANCEL_EXIT {symbol}: sweep failed: {e}")

        if canceled:
            logger.info(
                f"CANCEL_EXIT {symbol}: canceled {len(canceled)} order(s): "
                f"{', '.join(canceled)}"
            )

    def _cancel_all_orders_for_symbol(self, symbol: str) -> int:
        """Cancel EVERY open broker order for ``symbol`` (any side) and free holds.

        A market exit fails 403 "insufficient qty available" when shares are held
        by a resting order (e.g. a working take-profit limit). ``_cancel_exit_orders``
        targets only the tracked stop/TP and the exit side; this is the
        belt-and-braces pass that clears ANY remaining working order on the symbol
        — stale legs, OCO siblings, entry-side leftovers — so the full position qty
        is available before the market order goes in.

        Best-effort: never raises. A 404/422 (order already gone) counts as
        success. Returns the number of orders cleared.
        """
        if not (hasattr(self.broker, "get_open_orders")
                and hasattr(self.broker, "cancel_order_by_id")):
            return 0
        try:
            open_orders = self.broker.get_open_orders() or []
        except Exception as e:
            logger.warning(f"CANCEL_ALL {symbol}: get_open_orders failed: {e}")
            return 0

        cleared = 0
        for o in open_orders:
            if not isinstance(o, dict) or o.get("symbol") != symbol:
                continue
            _oid = o.get("id", "")
            if not _oid:
                continue
            try:
                self.broker.cancel_order_by_id(_oid)
                margin_ledger.release(_oid)
                cleared += 1
            except Exception as e:
                if _order_already_gone(e):
                    margin_ledger.release(_oid)
                    cleared += 1
                else:
                    logger.warning(
                        f"CANCEL_ALL {symbol}: order {_oid[:8]} cancel failed: {e}"
                    )
        if cleared:
            logger.info(
                f"CANCEL_ALL {symbol}: cleared {cleared} working order(s) "
                f"before market exit."
            )
        return cleared

    # ── Bot-Initiated Exit Helper ─────────────────────────────
    def _force_exit_position(
        self, symbol: str, pos: "Position", exit_price: float,
        exit_reason: str, time_in_force: str = "day",
    ) -> bool:
        """Cancel exit orders, place market close order, then bookkeep.

        Use for exits triggered by the bot's logic (trailing stop, profit
        lock, overnight gate, time stop, dead money, graduated trail) where
        the broker has NOT already executed the close.  For broker-initiated
        exits (stop fill reconciliation), use ``_close_position`` directly.

        Returns True if the position was closed, False if the broker order
        failed (position stays tracked; compliance will re-arm).
        """
        try:
            self._cancel_exit_orders(symbol, pos)
        except Exception as e:
            logger.warning(
                f"FORCE_EXIT {symbol}: cancel_exit_orders error (continuing): {e}"
            )

        # Verify position still exists at broker before sending market order.
        # If the OCO stop filled in the meantime, placing a market sell would
        # accidentally open a SHORT — the exact double-exit we're preventing.
        try:
            _positions = self.broker.get_positions() or []
            _found = False
            for _bp in (_positions if isinstance(_positions, list) else []):
                if isinstance(_bp, dict) and _bp.get("symbol") == symbol:
                    _qty = abs(int(float(_bp.get("qty", 0) or 0)))
                    if _qty > 0:
                        _found = True
                        break
            if not _found:
                logger.info(
                    f"FORCE_EXIT {symbol}: broker position already flat — "
                    f"skipping market order (exit-side order likely filled)."
                )
                self._close_position(symbol, pos, exit_price, exit_reason)
                return True
        except Exception as e:
            logger.warning(
                f"FORCE_EXIT {symbol}: position check failed: {e} — "
                f"proceeding with market order"
            )

        _exit_side = "sell" if pos.action == "BUY" else "buy"
        _halt_msg = (
            f"force_exit {symbol} {_exit_side} qty={pos.position_size} "
            f"reason={exit_reason}"
        )
        if _is_order_halted(_halt_msg):
            logger.warning(
                f"FORCE_EXIT {symbol}: ORDER_HALT — market {_exit_side} "
                f"skipped. Position remains at broker; compliance will re-arm."
            )
            return False

        # Clear ANY working order on the symbol before the market exit so the full
        # position qty is available. Shares held by a resting TP/limit order cause
        # Alpaca to 403 "insufficient qty available" (the 2026-06-15 BAC/GS/JPM
        # after-hours rejections). _cancel_exit_orders handles the tracked legs;
        # this guarantees nothing is left holding qty.
        self._cancel_all_orders_for_symbol(symbol)

        _result = None
        for _attempt in (1, 2):
            try:
                _result = self.broker.place_order(
                    symbol, pos.position_size, _exit_side,
                    order_type="market",
                    time_in_force=time_in_force,
                )
                logger.info(
                    f"FORCE_EXIT {symbol}: market {_exit_side} x{pos.position_size} "
                    f"tif={time_in_force} for {exit_reason}: "
                    f"status={_result.get('status', '?')}"
                )
                break
            except Exception as e:
                _insufficient_qty = (
                    _http_status_code(e) == 403 and "insufficient" in str(e).lower()
                )
                if _insufficient_qty and _attempt == 1:
                    # A working order still held shares despite the cancel pass
                    # above (broker release lag / an order placed in between).
                    # Clear all working orders again and retry the exit ONCE.
                    logger.warning(
                        f"FORCE_EXIT {symbol}: market order 403 insufficient qty "
                        f"(shares held by a working order) — clearing all working "
                        f"orders and retrying once."
                    )
                    self._cancel_all_orders_for_symbol(symbol)
                    continue
                logger.error(
                    f"FORCE_EXIT {symbol}: market order FAILED: {e}. "
                    f"Position may remain open at broker — compliance will catch."
                )
                return False

        # Only book the close (and the same-day re-entry block) when the exit is
        # actually confirmed. A terminal reject/cancel status means the position is
        # still open — booking it would falsely bar same-day re-entry on a symbol
        # we never exited (GS, 2026-06-15). Leave it for compliance to re-arm.
        _status = (_result.get("status") or "").lower() if _result else ""
        if _status in _TERMINAL_REJECT_STATUSES:
            logger.error(
                f"FORCE_EXIT {symbol}: market order returned terminal status "
                f"'{_status}' — exit NOT confirmed, position remains open. Not "
                f"booking close / re-entry block; compliance will re-arm."
            )
            return False

        self._close_position(symbol, pos, exit_price, exit_reason)
        return True

    # ── Stop Order Cancel+Replace Helper (Fix 1) ─────────────
    def _update_stop_order(self, pos: "Position", symbol: str) -> None:
        """Cancel the active GTC stop order and resubmit at the updated pos.stop_loss price.
        Wraps everything in try/except; logs WARNING on failure but never aborts monitoring."""
        if orders_halted():
            logger.warning(
                f"ORDER_HALT: aborting stop update for {symbol} -- "
                "cancel+replace would strand position if halt clears mid-flight"
            )
            return
        if not pos.stop_order_id:
            return
        # Broker may not expose these methods (e.g. SchwabBroker in LIVE mode).
        # Skip silently rather than AttributeError-crash monitor_positions.
        if not (hasattr(self.broker, "cancel_order_by_id")
                and hasattr(self.broker, "submit_stop_order")):
            logger.debug(
                f"{symbol}: broker lacks cancel_order_by_id/submit_stop_order — "
                f"stop order update skipped (in-memory pos.stop_loss still tracked)."
            )
            return
        try:
            # Fund-encumbrance gate: verify replacement stop still fits within
            # available BP once the prior reservation is freed.
            new_notional = float(pos.position_size) * float(round(pos.stop_loss, 2))
            try:
                _bp = float(self.broker.get_account().get("buying_power", 0.0))
            except Exception:
                _bp = 0.0
            _prior = margin_ledger.get_reservation(pos.stop_order_id)
            _prior_notional = float(_prior.get("notional", 0.0)) if _prior else 0.0
            _avail_after_release = margin_ledger.available_bp(_bp) + _prior_notional
            if new_notional > _avail_after_release:
                msg = (
                    f"REJECTED stop update {symbol} qty={pos.position_size} "
                    f"new_stop={pos.stop_loss:.2f} -- new_notional="
                    f"${new_notional:,.2f} exceeds available_bp="
                    f"${_avail_after_release:,.2f} (account_bp=${_bp:,.2f}). "
                    f"Old broker stop left intact."
                )
                logger.warning(msg)
                _log_position_monitor_warning(msg)
                return

            self.broker.cancel_order_by_id(pos.stop_order_id)
            margin_ledger.release(pos.stop_order_id)
            side = "sell" if pos.action == "BUY" else "buy"
            new_order = self.broker.submit_stop_order(
                symbol=symbol,
                qty=pos.position_size,
                side=side,
                stop_price=round(pos.stop_loss, 2),
                time_in_force="gtc",
            )
            pos.stop_order_id = new_order.get("id", "") or ""
            if pos.stop_order_id:
                margin_ledger.encumber(
                    symbol=symbol,
                    qty=pos.position_size,
                    price=round(pos.stop_loss, 2),
                    order_id=pos.stop_order_id,
                )
            logger.info(
                f"{symbol}: Broker stop order updated → {pos.stop_loss:.2f} "
                f"(new order id={pos.stop_order_id})"
            )
        except Exception as _e:
            logger.warning(
                f"{symbol}: cancel+replace stop order failed — broker stop unchanged: {_e}"
            )

    # ── Hedge-release completeness check (Fix C) ───────────────
    def _verify_hedge_release_complete(self, symbol: str) -> bool:
        """Verify that ``data/active_hedges.json`` has no remaining entry
        for ``symbol`` after a release pass. If it does, log a CRITICAL
        line to ``agents/agent_position_monitor_log.md`` and run a
        worthless-options sweep as a last-resort cleanup.

        Returns True if release was clean (or sidecar unavailable),
        False if a residual entry was found. Never raises.
        """
        if not symbol:
            return True
        target = symbol.upper()
        try:
            active = _read_active_hedges()
        except Exception as e:
            logger.warning(
                f"HEDGE_RELEASE_VERIFY: _read_active_hedges failed: {e}"
            )
            return True  # Be permissive when sidecar is unreadable.
        residual = active.get(target) or active.get(symbol)
        if not residual:
            return True

        msg = (
            f"CRITICAL: hedge-release completeness check failed for "
            f"{target}. active_hedges.json still has entry: {residual!r}. "
            f"Running close_worthless_options sweep as cleanup."
        )
        logger.critical(msg)
        try:
            _log_position_monitor_warning(msg)
        except Exception:
            pass
        try:
            close_worthless_options(self.broker)
        except Exception as e:
            logger.warning(
                f"HEDGE_RELEASE_VERIFY: cleanup sweep raised: {e}"
            )
        # Even if the sweep does not match (e.g. contract still has
        # value), drop the stale sidecar entry — the underlying is gone.
        try:
            release_hedge_record(target)
        except Exception:
            pass
        return False

    # ── Options Hedge Release ──────────────────────────────────
    def _release_hedges_for_underlying(self, symbol: str) -> int:
        """Close every open option whose underlying matches ``symbol``.

        Called from ``_close_position`` so that selling a stock auto-unwinds
        any protective put / call placed against it. Two-pass design (Fix B
        + belt-and-suspenders broker walk):

          1. Read ``data/active_hedges.json`` for the underlying. This is
             the source-of-truth populated at hedge placement time
             (``record_hedge``), keyed by underlying — no positional
             lookup, no in-memory state that can be cleared.
          2. Walk every broker option position by OCC prefix. Catches
             contracts that were placed before the sidecar existed, or by
             an out-of-band path, or after a sidecar write failed.

        Then clear the sidecar entry. The DDOG260918P00070000 leak on
        2026-05-29 happened because the prior release path inspected a
        per-symbol dict that had already been cleared, missing the orphan
        contract.

        Best-effort, never raises. Returns the number of contracts
        successfully submitted for close. Fix D (worthless options) takes
        effect inside ``signal_exit`` — we pass ``self.broker`` so the
        fast-path triggers when applicable.
        """
        if not symbol:
            return 0
        target = symbol.upper()
        closed = 0

        # Track OCC symbols already handled so the broker-walk pass doesn't
        # duplicate the sidecar pass.
        handled_occs: set = set()

        # Bug 3: a contract tracked in the sidecar that FAILS to close must not
        # have its tracker wiped — leaving it lets _verify_hedge_release_complete
        # detect the residual and run the safety-net sweep. sidecar_tracked = a
        # real contract was recorded; sidecar_closed = it was queued/closed OK.
        sidecar_tracked = False
        sidecar_closed = False

        # ── Pass 1: sidecar (source-of-truth) ─────────────────────────
        try:
            active = _read_active_hedges()
        except Exception as e:
            logger.warning(
                f"HEDGE_RELEASE: _read_active_hedges failed: {e}"
            )
            active = {}
        sidecar_entry = active.get(target) or active.get(symbol)
        if isinstance(sidecar_entry, dict):
            sidecar_occ = (sidecar_entry.get("symbol") or "").upper()
            try:
                sidecar_qty = int(sidecar_entry.get("qty") or 0)
            except Exception:
                sidecar_qty = 0
            if sidecar_occ and sidecar_qty > 0:
                sidecar_tracked = True
                try:
                    written = signal_exit(
                        symbol=sidecar_occ,
                        reason=f"HEDGE_RELEASE_{target}",
                        qty=sidecar_qty,
                        action="EXIT",
                        broker=self.broker,
                    )
                except Exception as e:
                    logger.warning(
                        f"HEDGE_RELEASE: sidecar signal_exit failed for "
                        f"{sidecar_occ}: {e}"
                    )
                    written = False
                if written:
                    sidecar_closed = True
                    closed += 1
                    handled_occs.add(sidecar_occ)
                    logger.info(
                        f"HEDGE_RELEASE: sidecar-driven close for {sidecar_occ} "
                        f"qty={sidecar_qty} (underlying {target} closed)"
                    )

        # ── Pass 2: broker walk (catches orphans the sidecar missed) ──
        try:
            raw_positions = self.broker.get_positions()
        except Exception as e:
            logger.warning(
                f"HEDGE_RELEASE: get_positions failed for {symbol}: {e}"
            )
            raw_positions = []

        positions: list = []
        if isinstance(raw_positions, dict):
            for sym, p in raw_positions.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw_positions, list):
            positions = list(raw_positions)

        for bp in positions:
            occ = (bp.get("symbol") or "").upper()
            if not occ:
                continue
            m = _OCC_PREFIX_RE.match(occ)
            if not m:
                continue
            if m.group(1) != target:
                continue
            if occ in handled_occs:
                continue

            try:
                qty_signed = int(float(bp.get("qty", 0) or 0))
            except Exception:
                qty_signed = 0
            if qty_signed == 0:
                continue
            close_side = "sell" if qty_signed > 0 else "buy"
            abs_qty = abs(qty_signed)

            # Queue the close via the autonomous executor so the request
            # survives a bot restart. Falls back to a direct
            # submit_options_order so legacy paths still work in tests
            # where signal_exit may be mocked. ``broker=self.broker`` so
            # Fix D's direct-close fast-path activates for worthless
            # options without a separate code branch here.
            written = False
            try:
                written = signal_exit(
                    symbol=occ,
                    reason=f"HEDGE_RELEASE_{target}",
                    qty=abs_qty,
                    action="EXIT",
                    broker=self.broker,
                )
            except Exception as e:
                logger.warning(
                    f"HEDGE_RELEASE: signal_exit failed for {occ}: {e}"
                )
            if written:
                closed += 1
                handled_occs.add(occ)
                logger.info(
                    f"HEDGE_RELEASE: queued EXIT for {occ} qty={abs_qty} "
                    f"(underlying {target} closed)"
                )
                continue
            # Fallback: direct broker call if signal_exit was unavailable.
            if hasattr(self.broker, "submit_options_order"):
                try:
                    if _is_order_halted(
                        f"submit_options_order HEDGE_RELEASE {occ} {close_side} qty={abs_qty}"
                    ):
                        continue
                    self.broker.submit_options_order(
                        occ_symbol=occ,
                        qty=abs_qty,
                        side=close_side,
                        order_type="market",
                        time_in_force="day",
                    )
                    closed += 1
                    handled_occs.add(occ)
                    logger.info(
                        f"HEDGE_RELEASE: market {close_side} {abs_qty}x {occ} "
                        f"submitted (underlying {target} closed)"
                    )
                except Exception as e:
                    logger.warning(
                        f"HEDGE_RELEASE: submit_options_order failed for "
                        f"{occ}: {e}"
                    )

        # ── Sidecar cleanup (Bug 3: conditional, not unconditional) ────
        # Clear the tracker only when there was nothing tracked, or the tracked
        # contract was actually queued/closed. If a tracked contract FAILED to
        # close, KEEP the entry: wiping it here is what stranded the 2026-06
        # DDOG/SPY puts (ORPHAN_OPTION_NO_EQUITY) — it blinded
        # _verify_hedge_release_complete, whose worthless-sweep safety net never
        # fired because the residual it checks for had already been deleted.
        if sidecar_tracked and not sidecar_closed:
            logger.warning(
                f"HEDGE_RELEASE: tracked hedge for {target} did NOT close; "
                f"retaining active_hedges.json entry for the completeness check."
            )
        else:
            try:
                release_hedge_record(target)
            except Exception as e:
                logger.warning(
                    f"HEDGE_RELEASE: release_hedge_record failed for {target}: {e}"
                )

        if closed == 0:
            logger.debug(
                f"HEDGE_RELEASE: no open options for underlying {target}."
            )
        return closed

    # ── Orphan Options Sweep (2026-05-29 bad-day fix) ──────────
    def _release_orphaned_options(self) -> int:
        """Close any option position whose underlying has no matching equity.

        Run at startup (alongside ``close_worthless_options``) to clean up
        protective hedges left behind when a prior session ended without
        unwinding the option leg — e.g. a manual stock-side close that
        bypassed ``_close_position``'s hedge-release path. Unlike
        ``close_worthless_options`` (value-based: contracts pinned to ~zero),
        this is structure-based: a still-valuable put on a stock we no
        longer hold is orphaned regardless of its premium.

        Two-pass: read every broker position, partition into options vs.
        equities by OCC pattern, then for each long option contract whose
        OCC underlying does not appear in the equities set, queue a close
        via ``signal_exit`` (worthless contracts take the direct-close
        fast-path inside ``signal_exit``). Best-effort; never raises.
        Returns the number of orphan close orders queued.
        """
        broker = getattr(self, "broker", None)
        if broker is None:
            return 0
        try:
            raw_positions = broker.get_positions()
        except Exception as e:
            logger.warning(
                f"_release_orphaned_options: get_positions failed: {e}"
            )
            return 0

        positions: list = []
        if isinstance(raw_positions, dict):
            for sym, p in raw_positions.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw_positions, list):
            positions = list(raw_positions)
        else:
            return 0

        equity_underlyings: set = set()
        option_legs: list = []
        for bp in positions:
            sym = (bp.get("symbol") or "").upper()
            if not sym:
                continue
            asset_class = (bp.get("asset_class") or "").lower()
            is_option = (
                asset_class in ("us_option", "option")
                or bool(_OCC_PREFIX_RE.match(sym))
            )
            if is_option:
                option_legs.append(bp)
            else:
                equity_underlyings.add(sym)

        if not option_legs:
            return 0

        # Standalone directional puts (promoted from a hedge after a stop /
        # reversal exit) intentionally have NO underlying equity — they are
        # the trade now. They must NOT be swept as orphans. Read the sidecar
        # once and skip any contract flagged standalone=True.
        try:
            _records = _read_active_hedges()
            standalone_occs = {
                str((r or {}).get("symbol", "")).upper()
                for r in _records.values()
                if isinstance(r, dict) and r.get("standalone") is True
            }
        except Exception as e:
            logger.warning(
                f"_release_orphaned_options: sidecar read failed "
                f"(no standalone guard this pass): {e}"
            )
            standalone_occs = set()

        released = 0
        for op in option_legs:
            occ = (op.get("symbol") or "").upper()
            m = _OCC_PREFIX_RE.match(occ)
            if not m:
                continue
            underlying = m.group(1)
            if occ in standalone_occs:
                logger.debug(
                    f"_release_orphaned_options: {occ} is a retained standalone "
                    f"directional put — not an orphan, skipping."
                )
                continue
            if underlying in equity_underlyings:
                continue  # matched equity is still open — hedge stays.
            try:
                qty_signed = int(float(op.get("qty", 0) or 0))
            except Exception:
                qty_signed = 0
            if qty_signed <= 0:
                # Only sweep LONG protective legs; short options going to
                # zero is the profitable outcome for the short writer.
                continue
            # C-BP-PHANTOM-001 (2026-06-08): The initial position snapshot
            # (equity_underlyings) may have been stale or suffered a
            # classification miss (wrong asset_class field, OCC regex edge
            # case).  Re-verify the underlying at the broker with a fresh
            # targeted call before queuing an irreversible hedge exit.
            recheck_qty, _ = self._get_existing_position_qty(underlying)
            if recheck_qty != 0:
                # recheck_qty > 0  → equity confirmed open; hedge stays.
                # recheck_qty == -1 → broker error; err on the side of caution.
                logger.warning(
                    f"_release_orphaned_options: {occ} appeared orphaned in "
                    f"initial snapshot (underlying {underlying} absent) but "
                    f"real-time recheck shows qty={recheck_qty} — skipping "
                    f"orphan exit to avoid stranding a live hedge. "
                    f"(C-BP-PHANTOM-001)"
                )
                continue
            abs_qty = abs(qty_signed)
            try:
                written = signal_exit(
                    symbol=occ,
                    reason=f"ORPHAN_OPTION_NO_EQUITY_{underlying}",
                    qty=abs_qty,
                    action="EXIT",
                    broker=broker,
                )
            except Exception as e:
                logger.warning(
                    f"_release_orphaned_options: signal_exit failed for "
                    f"{occ}: {e}"
                )
                written = False
            if written:
                released += 1
                logger.warning(
                    f"_release_orphaned_options: queued close for orphan "
                    f"{abs_qty}x {occ} (underlying {underlying} has no "
                    f"equity position)."
                )
            # Sidecar cleanup — release_hedge_record is idempotent.
            try:
                release_hedge_record(underlying)
            except Exception:
                pass

        if released:
            logger.warning(
                f"_release_orphaned_options: queued {released} orphan "
                f"option close(s)."
            )
        return released

    # ── Hedge existence check (Bug 2 — no duplicate protective legs) ──
    def _has_existing_hedge(self, symbol: str, option_type: str) -> bool:
        """True when a protective ``option_type`` leg already exists for
        ``symbol``. Checks two sources (defense-in-depth), mirroring the
        compliance-scan detection order:

          1. ``active_hedges.json`` sidecar (source-of-truth; survives a bot
             restart and catches a *filled* put that leaves no resting order).
          2. Live broker option positions whose OCC root == ``symbol`` and
             whose type matches (``P`` for a long-protecting put, ``C`` for a
             short-protecting call), held long (qty > 0).

        Best-effort: any read error returns False (fail-open → place the hedge),
        since an unhedged concentrated position is the more dangerous state.
        """
        target = (symbol or "").upper()
        if not target:
            return False
        want = "P" if option_type == "put" else "C"

        # (1) Sidecar tracker.
        try:
            records = _read_active_hedges()
            rec = records.get(target) or records.get(symbol)
            if isinstance(rec, dict) and rec.get("symbol"):
                occ = str(rec.get("symbol")).upper()
                m = _OCC_PREFIX_RE.match(occ)
                if m and m.group(1) == target and occ[len(m.group(1)) + 6] == want:
                    return True
        except Exception as e:
            logger.debug(f"_has_existing_hedge: sidecar read failed for {target}: {e}")

        # (2) Live broker option positions.
        try:
            raw = self.broker.get_positions()
        except Exception as e:
            logger.debug(f"_has_existing_hedge: get_positions failed for {target}: {e}")
            return False
        positions: list = []
        if isinstance(raw, dict):
            for sym, p in raw.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw, list):
            positions = list(raw)
        for bp in positions:
            occ = (bp.get("symbol") or "").upper()
            m = _OCC_PREFIX_RE.match(occ)
            if not m or m.group(1) != target:
                continue
            if occ[len(m.group(1)) + 6] != want:
                continue
            side = (bp.get("side") or "").lower()
            try:
                q = float(bp.get("qty", 0) or 0)
            except Exception:
                q = 0.0
            if side == "long" or q > 0:
                return True
        return False

    def _refresh_active_hedges(self) -> bool:
        """Sync ``data/active_hedges.json`` against live broker truth at the
        start of each scan cycle so every hedge decision this cycle (the
        ``_requires_hedge`` entry guard, ``eod_concentration_check``, and
        ``_portfolio_compliance_scan``) reads a non-stale tracker.

        Two-way reconciliation:
          - REMOVE a sidecar entry when its OCC contract is neither held in
            ``/v2/positions`` NOR resting as an open order. The open-order
            check is essential: a hedge submitted last cycle is recorded
            immediately (``record_hedge`` fires on submission, not fill), so an
            unfilled hedge is absent from positions but present as an open
            order — stripping it would make ``_has_existing_hedge`` return False
            and stack a duplicate protective leg.
          - ADD an untracked long put whose underlying root has a held long
            equity position (a clear concentration hedge) so the release path
            can find it by underlying. Standalone puts with no underlying
            equity are directional positions and are left alone.

        Standalone entries (``standalone=True``, promoted from a hedge after a
        stop / reversal exit) are first-class here: the REMOVE pass keeps them
        as long as the CONTRACT is still held — they do NOT require a matching
        equity position to remain valid (the whole point is the equity is
        gone). The ADD pass never re-adopts them as concentration hedges (the
        ``underlying in after`` guard), and ``after = dict(before)`` preserves
        the ``standalone`` flag across the refresh.

        Read-only broker calls. Best-effort: any error logs a warning and
        leaves the existing file untouched — it never raises and never blocks
        the scan cycle. Returns True only when the file was rewritten.
        """
        try:
            raw = self.broker.get_positions()
        except Exception as e:
            logger.warning(
                f"_refresh_active_hedges: get_positions failed — keeping "
                f"existing tracker for this cycle: {e}"
            )
            return False

        # Normalize dict|list position shape (mirrors _has_existing_hedge).
        positions: list = []
        if isinstance(raw, dict):
            for sym, p in raw.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw, list):
            positions = list(raw)

        live_option_symbols: set = set()  # OCC contracts currently held
        live_long_puts: dict = {}         # OCC -> underlying (long puts only)
        live_put_qty: dict = {}           # OCC -> contracts held
        held_long_equity: set = set()     # underlyings with a long equity leg
        for p in positions:
            occ = (p.get("symbol") or "").upper()
            try:
                qty = float(p.get("qty", 0) or 0)
            except Exception:
                qty = 0.0
            side = (p.get("side") or "").lower()
            m = _OCC_PREFIX_RE.match(occ)
            if m:
                live_option_symbols.add(occ)
                if occ[len(m.group(1)) + 6] == "P" and (side == "long" or qty > 0):
                    live_long_puts[occ] = m.group(1)
                    live_put_qty[occ] = int(qty)
            elif side == "long" or qty > 0:
                held_long_equity.add(occ)

        # Open option orders (resting, unfilled) — spare these from removal so
        # a hedge submitted last cycle is not stripped before it fills.
        open_option_symbols: set = set()
        get_open = getattr(self.broker, "get_open_orders", None)
        if callable(get_open):
            try:
                for o in (get_open() or []):
                    osym = (o.get("symbol") or "").upper()
                    if _OCC_PREFIX_RE.match(osym):
                        open_option_symbols.add(osym)
            except Exception as e:
                logger.debug(
                    f"_refresh_active_hedges: get_open_orders failed "
                    f"(continuing without in-flight guard): {e}"
                )

        before = _read_active_hedges()
        after = dict(before)

        removed = []
        for underlying, rec in list(after.items()):
            occ = str((rec or {}).get("symbol", "")).upper()
            if occ and occ not in live_option_symbols and occ not in open_option_symbols:
                removed.append((underlying, occ))
                del after[underlying]

        added = []
        tracked_occ = {str((r or {}).get("symbol", "")).upper() for r in after.values()}
        for occ, underlying in live_long_puts.items():
            if occ in tracked_occ or underlying in after:
                continue
            if underlying not in held_long_equity:
                continue  # standalone put — directional, not a concentration hedge
            after[underlying] = {
                "symbol": occ,
                "qty": live_put_qty.get(occ, 0),
                "opened_at": datetime.now().astimezone().isoformat(),
                "reason": "concentration_guard",
                "standalone": False,
            }
            added.append((underlying, occ))

        if after == before:
            return False

        if not _write_active_hedges(after):
            logger.warning(
                "_refresh_active_hedges: atomic write failed — tracker may be "
                "stale this cycle."
            )
            return False
        if removed:
            logger.info(
                f"active_hedges refresh: removed "
                f"{[f'{u}:{o}' for u, o in removed]} "
                f"(contract not held and no open order)."
            )
        if added:
            logger.info(
                f"active_hedges refresh: added "
                f"{[f'{u}:{o}' for u, o in added]} (untracked live hedge)."
            )
        return True

    # ── Hedge → Standalone Promotion (coordinator rule, 2026-06-10) ──
    def _retain_hedge_as_standalone(self, symbol: str, exit_reason: str) -> bool:
        """Promote the protective put for ``symbol`` to a standalone
        directional position instead of releasing it.

        Called from ``_close_position`` when the equity exit reason indicates
        the underlying went the wrong direction (stop / signal-reversal /
        macro-veto). The put was the correct directional bet and is now the
        trade on its own.

        Sidecar-first (``active_hedges.json`` recorded at placement), with a
        broker-walk fallback: if a missed ``record_hedge`` write left the put
        untracked, adopt the live long put directly so the startup orphan
        sweep (``_release_orphaned_options``) does not close it on the next
        restart. Best-effort; never raises. Returns True when a put was
        promoted/adopted.
        """
        target = (symbol or "").upper()
        if not target:
            return False

        promoted = False
        try:
            promoted = mark_hedge_standalone(target, promoted_from_reason=exit_reason)
        except Exception as e:
            logger.warning(
                f"HEDGE_RETAIN: mark_hedge_standalone failed for {target}: {e}"
            )

        if not promoted:
            # Sidecar missed it — try to adopt a live long put from the broker.
            try:
                promoted = self._adopt_broker_put_as_standalone(target, exit_reason)
            except Exception as e:
                logger.warning(
                    f"HEDGE_RETAIN: broker-walk adopt failed for {target}: {e}"
                )

        if promoted:
            logger.info(
                f"HEDGE_RETAIN: {target} hedge promoted to standalone directional "
                f"put (equity exited {exit_reason!r}); underlying was "
                f"wrong-direction, the put is now the trade. NOT releasing."
            )
        else:
            logger.info(
                f"HEDGE_RETAIN: no protective put found to retain for {target} "
                f"(exit_reason={exit_reason!r}) — nothing to promote."
            )
        return promoted

    def _adopt_broker_put_as_standalone(self, target: str, exit_reason: str) -> bool:
        """Record a live long put on ``target`` as a standalone entry when the
        sidecar has no record for it. Returns True on success. Best-effort."""
        try:
            raw = self.broker.get_positions()
        except Exception as e:
            logger.warning(
                f"HEDGE_RETAIN: get_positions failed adopting {target}: {e}"
            )
            return False

        positions: list = []
        if isinstance(raw, dict):
            for sym, p in raw.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw, list):
            positions = list(raw)

        for bp in positions:
            occ = (bp.get("symbol") or "").upper()
            m = _OCC_PREFIX_RE.match(occ)
            if not m or m.group(1) != target:
                continue
            if occ[len(m.group(1)) + 6] != "P":   # protective puts only
                continue
            try:
                qty = int(float(bp.get("qty", 0) or 0))
            except Exception:
                qty = 0
            if qty <= 0:
                continue
            record_hedge(target, occ, qty, reason="standalone_directional")
            return mark_hedge_standalone(target, promoted_from_reason=exit_reason)
        return False

    # ── Standalone Put Scoring (each scan cycle) ──────────────
    def _score_standalone_puts(self) -> list:
        """Score every retained standalone put against current macro bias and
        live P&L. Runs each scan cycle (after macro biases are loaded).

        For each ``active_hedges.json`` entry flagged ``standalone=True`` we
        read the live broker P&L, read the cached macro bias for the
        underlying, compute a directional score (``score_standalone_put``), and
        log it as a held directional position with P&L tracked. Returns the
        list of per-put result dicts (for monitoring/tests). Best-effort;
        never raises and never blocks the scan cycle.
        """
        results: list = []
        try:
            records = _read_active_hedges()
        except Exception as e:
            logger.warning(f"_score_standalone_puts: read failed: {e}")
            return results

        standalone = {
            u: r for u, r in records.items()
            if isinstance(r, dict) and r.get("standalone") is True
        }
        if not standalone:
            return results

        try:
            raw = self.broker.get_positions()
        except Exception as e:
            logger.warning(
                f"_score_standalone_puts: get_positions failed — scoring "
                f"without live P&L: {e}"
            )
            raw = []

        by_occ: dict = {}
        if isinstance(raw, dict):
            for sym, p in raw.items():
                if isinstance(p, dict):
                    by_occ[(sym or "").upper()] = {"symbol": sym, **p}
        elif isinstance(raw, list):
            for p in raw:
                if isinstance(p, dict):
                    by_occ[(p.get("symbol") or "").upper()] = p

        biases = getattr(self, "_cycle_macro_biases", {}) or {}
        for underlying, rec in standalone.items():
            occ = (rec.get("symbol") or "").upper()
            pos = by_occ.get(occ, {})
            try:
                plpc = float(pos.get("unrealized_plpc") or 0.0)
            except Exception:
                plpc = 0.0
            try:
                upl = float(pos.get("unrealized_pl") or 0.0)
            except Exception:
                upl = 0.0
            bias = biases.get(underlying) or ""
            score = score_standalone_put(bias, plpc)
            logger.info(
                f"STANDALONE_PUT {underlying} {occ}: macro_bias="
                f"{bias or 'none'} unrealized_plpc={plpc:+.2%} "
                f"pnl=${upl:+.2f} directional_score={score:+.2f}"
            )
            results.append({
                "underlying":      underlying,
                "symbol":          occ,
                "qty":             rec.get("qty"),
                "macro_bias":      bias,
                "unrealized_plpc": plpc,
                "unrealized_pl":   upl,
                "score":           score,
            })
        return results

    # ── Options Hedge Helper ──────────────────────────────────
    def _place_hedge(self, symbol: str, action: str, shares: int, entry_price: float) -> bool:
        """
        Buy a protective option when a position is large.
        action = "BUY"  → buy OTM put  (protects long)
        action = "SELL" → buy OTM call (protects short)

        Returns True when the underlying is protected — either because a hedge
        contract was freshly submitted, OR because one already existed (Bug 2
        dedup: never stack a second protective leg on the same underlying).
        False is returned on any skip that leaves the position UNHEDGED (too
        small, missing broker capability, no tradable contracts, or submission
        failure). The atomic-entry rollback path in ``_scan_market_body`` uses
        this signal to decide whether to flatten the equity leg just opened, so
        an already-hedged underlying must report True (do not flatten).
        """
        # Coordinator policy 2026-06-03: overhedge partial lots (ceil not floor)
        # so positions like QQQ (77sh) and SMH (38sh) get >=1 contract instead
        # of rounding down to 0 and being left unhedged.
        contracts = math.ceil(shares / 100)
        if contracts < 1:
            return False  # Too small to hedge (only shares <= 0)

        option_type = "put" if action == "BUY" else "call"

        # ── Dedup guard (Bug 2): never place a second hedge on the same
        # underlying. A filled put leaves no resting order, so re-running the
        # entry/compliance/EOD hedge path would otherwise stack a duplicate
        # protective leg and burn premium. Return True so the atomic-entry
        # rollback treats the position as protected and does NOT flatten it.
        if self._has_existing_hedge(symbol, option_type):
            logger.info(
                f"HEDGE skip for {symbol}: existing {option_type} hedge already "
                f"present for underlying — not placing a duplicate."
            )
            return True

        # Strike: 5% OTM
        if option_type == "call":
            strike = round(entry_price * 1.05, 2)
        else:
            strike = round(entry_price * 0.95, 2)

        # Nearest monthly expiry >= 30 DTE
        from datetime import date, timedelta
        today = date.today()
        target = today + timedelta(days=30)
        # Find the third Friday of target month (standard monthly expiry)
        y, m = target.year, target.month
        first_day = date(y, m, 1)
        # third Friday: find first Friday, add 14 days
        days_to_friday = (4 - first_day.weekday()) % 7  # Friday = weekday 4
        third_friday = first_day + timedelta(days=days_to_friday + 14)
        if third_friday < target:  # too close, use next month
            m2 = m % 12 + 1
            y2 = y + (1 if m == 12 else 0)
            first_day2 = date(y2, m2, 1)
            days_to_friday2 = (4 - first_day2.weekday()) % 7
            third_friday = first_day2 + timedelta(days=days_to_friday2 + 14)

        expiry_str = third_friday.strftime("%Y-%m-%d")

        # SchwabBroker (LIVE mode) does not implement submit_options_order.
        # Skip the hedge rather than crash _scan_market_body / compliance scan.
        if not hasattr(self.broker, "submit_options_order"):
            logger.warning(
                f"HEDGE skipped for {symbol}: broker lacks submit_options_order. "
                f"({shares} sh {action}, notional ${shares * entry_price:.0f} — "
                f"position is unhedged.)"
            )
            return False

        try:
            # Constructed OCC symbols (SYMBOL+YYMMDD+C/P+strike*1000) fail with
            # 422 "asset not found" when the strike isn't a real contract
            # (most equity options trade at $1/$2.50/$5 increments, so 5%-OTM
            # values like 48.46 don't exist). Look up real contracts instead.
            if not hasattr(self.broker, "get_option_contracts"):
                logger.warning(
                    f"HEDGE skipped for {symbol}: broker lacks get_option_contracts. "
                    f"({shares} sh {action}, notional ${shares * entry_price:.0f} — unhedged.)"
                )
                return False

            # Search ~3 weeks of expiries around the target third Friday and
            # ~15% strike range around the 5%-OTM target.
            from datetime import timedelta as _td
            min_expiry = (third_friday - _td(days=14)).strftime("%Y-%m-%d")
            max_expiry = (third_friday + _td(days=21)).strftime("%Y-%m-%d")
            min_strike = round(strike * 0.85, 2)
            max_strike = round(strike * 1.15, 2)

            contracts_list = self.broker.get_option_contracts(
                underlying=symbol,
                option_type=option_type,
                min_strike=min_strike,
                max_strike=max_strike,
                min_expiry=min_expiry,
                max_expiry=max_expiry,
            )
            # Keep only tradable, then pick closest strike, then nearest expiry.
            target_expiry_str = third_friday.strftime("%Y-%m-%d")
            tradable = [
                c for c in contracts_list
                if c.get("tradable", True) and c.get("status") == "active"
            ]
            if not tradable:
                logger.warning(
                    f"HEDGE skipped for {symbol}: no tradable {option_type} contracts "
                    f"in strike [{min_strike}, {max_strike}] expiry [{min_expiry}, {max_expiry}]"
                )
                return False

            def _rank(c):
                strike_dist = abs(float(c.get("strike_price", 0)) - strike)
                expiry_dist = abs(
                    (date.fromisoformat(c["expiration_date"]) -
                     date.fromisoformat(target_expiry_str)).days
                )
                return (strike_dist, expiry_dist)

            tradable.sort(key=_rank)
            chosen = tradable[0]
            occ = chosen["symbol"]

            if _is_order_halted(
                f"submit_options_order _place_hedge {symbol} {option_type}"
                f" qty={contracts} ({occ})"
            ):
                return False
            self.broker.submit_options_order(
                occ_symbol=occ,
                qty=contracts,
                side="buy",
                order_type="market",
                time_in_force="day",
            )
            logger.info(
                f"HEDGE placed: {contracts}x {occ} "
                f"(strike {chosen.get('strike_price')} expiry {chosen.get('expiration_date')}) "
                f"{option_type.upper()} hedge for {shares} {symbol} {action} @ {entry_price:.2f}"
            )
            # Fix B: record in active_hedges.json so the release path can
            # find this contract by underlying without relying on
            # in-memory state or broker positional iteration.
            try:
                record_hedge(
                    underlying=symbol,
                    occ_symbol=occ,
                    qty=int(contracts),
                    reason="concentration_guard",
                )
            except Exception as _re:
                logger.warning(
                    f"HEDGE recorded broker submission OK but sidecar write "
                    f"failed for {symbol}/{occ}: {_re}"
                )
            # Broker submission succeeded; sidecar write is best-effort.
            return True
        except Exception as e:
            logger.warning(f"HEDGE failed for {symbol}: {e}")
            return False

    # ── EOD Concentration / Overnight Hedge Enforcement ──────────────────
    def eod_concentration_check(self) -> None:
        """Mandatory overnight options-hedge enforcement (~15:45 ET).

        Per coordinator policy: any position whose notional exposure crosses
        the concentration threshold (10% near a scheduled catalyst, else 20%
        of account equity) must be hedged with options overnight — stop
        orders do not cover after-hours gap risk at this size.

        For each unhedged concentrated position this method:
          1. Tries the existing _place_hedge() path (protective put for long,
             protective call for short).
          2. If hedge placement is unavailable or fails, logs CRITICAL and
             appends a coordinator-review item to agents/agent_night_queue.md.
          3. NEVER closes the position — reduction/closure is a coordinator
             decision (option (b) or (c) of the policy).

        Safe to call outside market hours; if no positions are open it logs
        and returns. Never raises.
        """
        if not _CONCENTRATION_GUARD_AVAILABLE or _concentration_guard is None:
            logger.warning("EOD_CONCENTRATION: concentration_guard unavailable — skipping.")
            return

        # Weekday-only — schedule.every().day fires on weekends too.
        if datetime.now().weekday() >= 5:
            return

        logger.info("-- EOD Concentration Check Starting (15:45 ET) --")

        # ── Snapshot positions ─────────────────────────────────────────────
        try:
            raw_positions = self.broker.get_positions()
        except Exception as e:
            logger.warning(f"EOD_CONCENTRATION: get_positions failed — {e}")
            return

        positions: list = []
        if isinstance(raw_positions, dict):
            for sym, p in raw_positions.items():
                if isinstance(p, dict):
                    positions.append({"symbol": sym, **p})
        elif isinstance(raw_positions, list):
            positions = list(raw_positions)
        if not positions:
            logger.info("EOD_CONCENTRATION: no open positions to check.")
            return

        # ── Snapshot open option orders/holdings for hedge detection ──────
        try:
            open_orders = (
                self.broker.get_open_orders() if hasattr(self.broker, "get_open_orders") else []
            ) or []
        except Exception as e:
            logger.warning(f"EOD_CONCENTRATION: get_open_orders failed — {e}")
            open_orders = []

        hedged_underlyings: set = set()
        for o in open_orders:
            osym = (o.get("symbol") or "")
            m = _OCC_PREFIX_RE.match(osym)
            if m:
                hedged_underlyings.add(m.group(1))

        # ── Equity (prefer live broker; fall back to equity_log) ──────────
        try:
            equity = float(self.broker.get_account().get("equity", 0.0)) or 0.0
        except Exception:
            equity = 0.0
        if equity <= 0:
            equity = _concentration_guard.get_account_equity()

        # ── Normalise positions for the guard ─────────────────────────────
        normalised: list = []
        price_by_symbol: Dict[str, float] = {}
        for bp in positions:
            symbol = bp.get("symbol") or (bp.get("instrument") or {}).get("symbol", "")
            if not symbol:
                continue
            try:
                if "qty" in bp:  # Alpaca / Sim
                    qty_signed = int(float(bp.get("qty", 0) or 0))
                    side_raw = (bp.get("side") or "").lower()
                    side = side_raw if side_raw in ("long", "short") else (
                        "short" if qty_signed < 0 else "long"
                    )
                else:  # Schwab
                    long_q  = int(float(bp.get("longQuantity", 0) or 0))
                    short_q = int(float(bp.get("shortQuantity", 0) or 0))
                    if short_q > 0:
                        qty_signed, side = -short_q, "short"
                    elif long_q > 0:
                        qty_signed, side = long_q, "long"
                    else:
                        continue
            except Exception:
                continue
            qty = abs(qty_signed)
            if qty <= 0:
                continue

            try:
                entry_price = float(
                    bp.get("avg_entry_price") or bp.get("averagePrice") or 0.0
                )
            except Exception:
                entry_price = 0.0
            try:
                current_price = float(bp.get("current_price") or 0.0)
            except Exception:
                current_price = 0.0
            if current_price <= 0:
                try:
                    mv = float(bp.get("market_value") or bp.get("marketValue") or 0.0)
                    if mv and qty:
                        current_price = abs(mv) / qty
                except Exception:
                    current_price = 0.0
            if current_price <= 0:
                current_price = entry_price
            if current_price <= 0:
                continue

            notional = qty * current_price
            normalised.append({
                "symbol":            symbol,
                "side":              side,
                "qty":               qty,
                "notional":          notional,
                "current_price":     current_price,
                "has_options_hedge": symbol in hedged_underlyings,
            })
            price_by_symbol[symbol] = current_price

        # ── Run guard ─────────────────────────────────────────────────────
        try:
            actionable = _concentration_guard.eod_concentration_check(normalised, equity)
        except Exception as e:
            logger.error(f"EOD_CONCENTRATION: guard raised — {e}")
            return

        if not actionable:
            logger.info(
                f"EOD_CONCENTRATION: {len(normalised)} position(s) within policy."
            )
            return

        logger.warning(
            f"EOD_CONCENTRATION: {len(actionable)} unhedged concentrated "
            f"position(s) require action before close."
        )

        for item in actionable:
            sym  = item["symbol"]
            side = item["side"]
            qty  = int(item["qty"])
            check = item["check"]
            hedge_action = "BUY" if side == "long" else "SELL"
            price = price_by_symbol.get(sym, item.get("current_price", 0.0))

            logger.warning(
                f"EOD_CONCENTRATION: {sym} {side} qty={qty} — {check.get('reason')}"
            )

            hedge_supported = hasattr(self.broker, "submit_options_order")
            hedge_ok = False
            if hedge_supported:
                try:
                    self._place_hedge(sym, hedge_action, qty, float(price))
                    hedge_ok = True
                except Exception as e:
                    logger.error(f"EOD_CONCENTRATION: _place_hedge raised for {sym} — {e}")
                    hedge_ok = False
            else:
                logger.error(
                    f"EOD_CONCENTRATION: broker lacks submit_options_order — "
                    f"cannot place hedge for {sym}"
                )

            if not hedge_ok:
                logger.critical(
                    f"EOD_CONCENTRATION: {sym} REMAINS UNHEDGED at EOD — "
                    f"coordinator review required ({check.get('reason')})"
                )
                try:
                    _escalate_concentration_to_coordinator(sym, item, check)
                except Exception as e:
                    logger.error(
                        f"EOD_CONCENTRATION: coordinator escalation write failed for {sym} — {e}"
                    )

        logger.info("-- EOD Concentration Check Complete --")

    # ── Position Monitor ──────────────────────────────────────
    def monitor_positions(self):
        """
        Daily-bar monitor: close-based stops, scale-in (days 1-3),
        time stop (day 30), partial/full targets on daily high/low.
        """
        if not self.open_positions:
            return

        # Reconcile any broker-side stop fills FIRST — especially the tight
        # break-even stop that an intrabar wick fills while the daily close
        # recovers above it. This must run before the close-based monitor so
        # the post-close hedge-release path fires and no protective option leg
        # is stranded (2026-06-04 SPY put orphan). Never aborts the monitor.
        try:
            self._reconcile_stop_fills()
        except Exception as e:
            logger.error(f"_reconcile_stop_fills crashed: {e}")
        if not self.open_positions:
            return

        logger.info(f"Monitoring {len(self.open_positions)} position(s)...")
        today = date.today()

        for symbol, pos in list(self.open_positions.items()):
            try:
                raw_df = self.api.get_market_data(symbol)
                df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
                if df is None:
                    continue

                # Most recent completed daily bar
                close   = float(df["close"].iloc[-1])
                high    = float(df["high"].iloc[-1])
                low     = float(df["low"].iloc[-1])
                atr_val = float(TechnicalAnalysis.atr(df).iloc[-1])
                hold_days = (today - pos.entry_time.date()).days

                # ── Scale-in: add second half within 3 trading days ──────────
                if not pos.scale_in_done:
                    confirmed = (
                        (pos.action == "BUY"  and close > pos.entry_price) or
                        (pos.action == "SELL" and close < pos.entry_price)
                    )
                    if hold_days <= 3 and confirmed:
                        logger.info(
                            f"{symbol}: Scale-in confirmed day {hold_days} — "
                            f"adding {pos.half_shares} shares @ {close:.2f}"
                        )
                        pos.position_size += pos.half_shares
                        # FIX 3: submit scale-in market order to broker; revert on failure
                        _scale_side = "buy" if pos.action == "BUY" else "sell"
                        try:
                            if _is_order_halted(
                                f"place_order scale-in {symbol} {_scale_side}"
                                f" qty={pos.half_shares}"
                            ):
                                raise RuntimeError("ORDER_HALT")
                            _scale_result = self.broker.place_order(
                                symbol, pos.half_shares, _scale_side
                            )
                            if _scale_result.get("status") not in (
                                "filled", "accepted", "new", "pending_new", "simulated"
                            ):
                                raise ValueError(
                                    f"Unexpected status: {_scale_result.get('status')}"
                                )
                            logger.info(
                                f"{symbol}: Scale-in order placed — "
                                f"{pos.half_shares} shares {_scale_side}"
                            )
                        except Exception as _scale_err:
                            pos.position_size -= pos.half_shares
                            logger.warning(
                                f"{symbol}: Scale-in broker order failed — "
                                f"position_size reverted to {pos.position_size}: {_scale_err}"
                            )
                        pos.scale_in_done = True
                    elif hold_days > 3:
                        pos.scale_in_done = True  # window closed; stay at half size

                # ── Change 3: track highest close for graduated trailing stop ──
                if pos.highest_close == 0.0:
                    pos.highest_close = pos.entry_price
                if pos.action == "BUY" and close > pos.highest_close:
                    pos.highest_close = close
                elif pos.action == "SELL" and close < pos.highest_close:
                    pos.highest_close = close

                # ── INTRADAY TRAILING STOP (TRAILING_STOP_IMPL_2026-06-15) ────
                # Operator-authorized: enabled by default at 1% (TRAILING_STOP_PCT).
                # One-way ratchet: peak_price only moves in direction of profit.
                # Session-aware: fires every scan cycle regardless of session.
                # Outside RTH: submit MOO (market-on-open) instead of market order.
                # Re-entry: trail exit allows same-day re-entry if score >=
                #   MIN_SCORE_TREND AND EMA20>EMA50 AND price>EMA50 AND churn OK.
                # The existing 12% TP stays as secondary exit for runners.
                if INTRADAY_TRAIL_ENABLED and pos.fill_status == "open":
                    try:
                        _peak_key = symbol
                        _ep = pos.entry_price
                        _cur_peak = self._intraday_peaks.get(_peak_key)

                        # Initialize peak at entry if not set (startup recovery)
                        if _cur_peak is None or _cur_peak <= 0:
                            _cur_peak = _ep
                            self._intraday_peaks[_peak_key] = _cur_peak

                        # One-way ratchet: update peak only when price moves in
                        # direction of profit (longs: up; shorts: down).
                        _activation_price = _ep * (
                            1.0 + INTRADAY_TRAIL_ACTIVATION_PCT
                            if pos.action == "BUY"
                            else 1.0 - INTRADAY_TRAIL_ACTIVATION_PCT
                        )
                        if pos.action == "BUY":
                            if close >= _activation_price and close > _cur_peak:
                                _cur_peak = close
                                self._intraday_peaks[_peak_key] = _cur_peak
                                _save_position_peaks(self._intraday_peaks)
                            _trail_fire_price = _cur_peak * (1.0 - TRAILING_STOP_PCT)
                            _trail_fired = (
                                close <= _trail_fire_price and _cur_peak > _ep
                            )
                        else:  # SELL / short
                            if close <= _activation_price and close < _cur_peak:
                                _cur_peak = close
                                self._intraday_peaks[_peak_key] = _cur_peak
                                _save_position_peaks(self._intraday_peaks)
                            _trail_fire_price = _cur_peak * (1.0 + TRAILING_STOP_PCT)
                            _trail_fired = (
                                close >= _trail_fire_price and _cur_peak < _ep
                            )

                        logger.debug(
                            f"INTRADAY_TRAIL {symbol}: close={close:.2f} "
                            f"peak={_cur_peak:.2f} trail_px={_trail_fire_price:.2f} "
                            f"fired={_trail_fired}"
                        )

                        if _trail_fired:
                            # Determine if we are inside regular trading hours
                            try:
                                from zoneinfo import ZoneInfo as _ZI
                                _now_et = datetime.now(_ZI("America/New_York"))
                            except Exception:
                                _now_et = datetime.now()
                            _in_rth = (
                                9 * 60 + 30 <= _now_et.hour * 60 + _now_et.minute
                                < 16 * 60
                                and _now_et.weekday() < 5
                            )

                            _exit_px = _trail_fire_price if _in_rth else close
                            _exit_reason = "trailing_stop"

                            logger.info(
                                f"INTRADAY_TRAIL {symbol}: trail FIRED "
                                f"close={close:.2f} peak={_cur_peak:.2f} "
                                f"trail_px={_trail_fire_price:.2f} "
                                f"rth={_in_rth} exit_px={_exit_px:.2f}"
                            )

                            # EXIT_COHERENCE_2026-06-15: cancel OCO first, then
                            # place market (RTH) or MOO (after hours) to actually
                            # close the position at the broker. Previous code
                            # called _close_position (bookkeeping only) without a
                            # broker order during RTH.
                            _tif = "day" if _in_rth else "opg"
                            _exited = self._force_exit_position(
                                symbol, pos, _exit_px, _exit_reason,
                                time_in_force=_tif,
                            )
                            if _exited:
                                self._trail_reentry_eligible.add(symbol)
                                self._same_day_exits.discard(symbol)
                            continue

                    except Exception as _trail_err:
                        logger.warning(
                            f"INTRADAY_TRAIL {symbol}: trail block error "
                            f"(non-fatal, continuing monitor): {_trail_err}"
                        )

                # ── SAME-DAY PROFIT LOCK (15:30 ET) ──────────────────────────
                # At/after 15:30 ET: if same-day long is >0.5% in profit and
                # the trail hasn't fired, exit at market to lock the gain.
                # Flat/negative positions at 15:30 are NOT force-sold --
                # they continue under normal stop logic (don't add loss).
                # Config: SAME_DAY_PROFIT_LOCK_MIN_GAIN=0.005, cutoff 15:30 ET.
                if (SAME_DAY_PROFIT_LOCK_ENABLED and hold_days == 0
                        and pos.action == "BUY" and not pos.partial_exited
                        and pos.entry_price > 0):
                    try:
                        try:
                            from zoneinfo import ZoneInfo as _ZI2
                            _now_et2 = datetime.now(_ZI2("America/New_York"))
                        except Exception:
                            _now_et2 = datetime.now()
                        _profit_cutoff = (
                            _now_et2.hour > SAME_DAY_PROFIT_LOCK_HOUR or
                            (_now_et2.hour == SAME_DAY_PROFIT_LOCK_HOUR
                             and _now_et2.minute >= SAME_DAY_PROFIT_LOCK_MIN)
                        )
                        if _profit_cutoff:
                            _gain_pct = (close - pos.entry_price) / pos.entry_price
                            if _gain_pct >= SAME_DAY_PROFIT_LOCK_MIN_GAIN:
                                logger.info(
                                    f"{symbol}: SAME_DAY_PROFIT_LOCK: position is "
                                    f"{100*_gain_pct:.2f}% in profit at "
                                    f"{_now_et2.strftime('%H:%M')} ET "
                                    f"(min={100*SAME_DAY_PROFIT_LOCK_MIN_GAIN:.1f}%) "
                                    f"-- locking gain @ {close:.2f}."
                                )
                                self._force_exit_position(
                                    symbol, pos, close, "same_day_profit_lock"
                                )
                                continue
                    except Exception as _lock_err:
                        logger.warning(
                            f"SAME_DAY_PROFIT_LOCK {symbol}: error (non-fatal): {_lock_err}"
                        )

                # ── OVERNIGHT HOLD GATE ───────────────────────────────────────
                # Only hold past close if position is up >3% AND setup justifies
                # multi-day continuation. Evaluated at/after 15:45 ET to coordinate
                # with eod_concentration_check (which runs at 15:45). If position
                # is flat or down, exits before close so we re-enter cleanly next
                # session (if the setup resets).
                if (OVERNIGHT_HOLD_ENABLED and hold_days == 0 and pos.action == "BUY"):
                    try:
                        try:
                            from zoneinfo import ZoneInfo as _ZI3
                            _now_et3 = datetime.now(_ZI3("America/New_York"))
                        except Exception:
                            _now_et3 = datetime.now()
                        # Guard: only in the [15:45, 16:00) ET pre-close window.
                        # Never fire after the 16:00 close — Alpaca 403s market
                        # orders after hours (the 21:09 ET churn, 2026-06-15).
                        _near_close = _is_overnight_gate_window(_now_et3)
                        if _near_close:
                            _onh_gain = (close - pos.entry_price) / pos.entry_price
                            _above_ema50 = False
                            try:
                                _ema50 = float(
                                    df["close"].ewm(span=50, adjust=False).mean().iloc[-1]
                                )
                                _above_ema50 = close > _ema50
                            except Exception:
                                pass
                            # Hold overnight if gain > 3% AND still above EMA50
                            # (multi-day continuation setup present). Otherwise exit.
                            if _onh_gain < OVERNIGHT_HOLD_MIN_GAIN_PCT or not _above_ema50:
                                logger.info(
                                    f"{symbol}: OVERNIGHT_HOLD_GATE: gain={100*_onh_gain:.2f}% "
                                    f"(min={100*OVERNIGHT_HOLD_MIN_GAIN_PCT:.1f}%) "
                                    f"above_ema50={_above_ema50} -- exiting before close "
                                    f"to re-enter next session if setup resets."
                                )
                                self._force_exit_position(
                                    symbol, pos, close, "overnight_hold_exit"
                                )
                                continue
                    except Exception as _onh_err:
                        logger.warning(
                            f"OVERNIGHT_HOLD_GATE {symbol}: error (non-fatal): {_onh_err}"
                        )

                # Entry-floor flag: once the position has banked a real cushion
                # (>= BREAKEVEN_ARM_PCT), every stop update is clamped to entry.
                # Profitable trades never become losses (Rule 1) — but the floor
                # must NOT arm on a sub-percent blip above entry, or it yanks the
                # ATR stop up to break-even and the spread fills it instantly
                # (DAL 2026-06-11 break_even_stop_fill churn).
                _was_profitable = (
                    (pos.action == "BUY"  and pos.highest_close >= pos.entry_price * (1 + BREAKEVEN_ARM_PCT)) or
                    (pos.action == "SELL" and pos.highest_close <= pos.entry_price * (1 - BREAKEVEN_ARM_PCT))
                )

                # Pre-iteration clamp: in case anything else mutated stop_loss
                # before this cycle (e.g., compliance scan, trailing branch),
                # re-assert the floor so downstream effective_stop math is safe.
                _pre_clamp_stop = pos.stop_loss
                pos.stop_loss = self._floor_at_break_even(
                    pos.entry_price, pos.position_size,
                    _was_profitable, pos.action, pos.stop_loss,
                )

                # ── Time stop ────────────────────────────────────────────────
                if hold_days >= TIME_STOP_DAYS:
                    logger.info(
                        f"{symbol}: Time stop hit on day {hold_days} @ {close:.2f} — closing flat."
                    )
                    self._force_exit_position(symbol, pos, close, "time_stop")
                    continue

                # ── Change 2: 3-bar dead-money exit ──────────────────────────
                if hold_days == 3 and not pos.partial_exited:
                    no_move = (
                        (pos.action == "BUY"  and close <= pos.entry_price) or
                        (pos.action == "SELL" and close >= pos.entry_price)
                    )
                    if no_move:
                        logger.info(f"{symbol}: 3-bar dead-money exit @ {close:.2f}")
                        self._force_exit_position(symbol, pos, close, "dead_money")
                        continue

                # ── Same-day below-threshold exit (default OFF) ───────────────
                # EXIT_REMEDIATION_2026-06-15: if SAME_DAY_EXIT_IF_BELOW=True,
                # close a same-day long position that is still more than
                # SAME_DAY_EXIT_IF_BELOW_PCT below entry at or after the cutoff
                # time. This is a LIVE INTRADAY exit (uses current price, not
                # daily close), so it is checked here against the live quote
                # obtained by monitor_positions rather than the daily close.
                # Default is OFF — walk-forward on intraday bars required before
                # enabling (daily-bar approximation not computable; see analysis).
                # The one-way ratchet is trivially satisfied: we only close losers,
                # never re-open on the same bar.
                if (SAME_DAY_EXIT_IF_BELOW and hold_days == 0 and pos.action == "BUY"
                        and not pos.partial_exited and pos.entry_price > 0):
                    try:
                        from zoneinfo import ZoneInfo
                        _now_et = datetime.now(ZoneInfo("America/New_York"))
                    except Exception:
                        _now_et = datetime.now()
                    _cutoff_passed = (
                        _now_et.hour > SAME_DAY_EXIT_CUTOFF_HOUR or
                        (_now_et.hour == SAME_DAY_EXIT_CUTOFF_HOUR
                         and _now_et.minute >= SAME_DAY_EXIT_CUTOFF_MIN)
                    )
                    if _cutoff_passed:
                        _pct_below = (pos.entry_price - close) / pos.entry_price
                        if _pct_below >= SAME_DAY_EXIT_IF_BELOW_PCT:
                            logger.info(
                                f"{symbol}: Same-day exit gate: position is "
                                f"{100*_pct_below:.2f}% below entry at "
                                f"{_now_et.strftime('%H:%M')} ET "
                                f"(threshold={100*SAME_DAY_EXIT_IF_BELOW_PCT:.1f}%) "
                                f"— closing."
                            )
                            self._force_exit_position(
                                symbol, pos, close, "same_day_below_threshold_exit"
                            )
                            continue

                if pos.action == "BUY":
                    # Breakeven trail after +2%
                    pct_gain = (close - pos.entry_price) / pos.entry_price
                    if pct_gain >= 0.02 and _pre_clamp_stop < pos.entry_price:
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action, pos.entry_price,
                        )
                        logger.info(f"{symbol}: Stop trailed to breakeven @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 1: partial TP → stop at BE+0.5% (guaranteed winner)
                    if not pos.partial_exited and high >= pos.take_profit_partial:
                        logger.info(f"{symbol}: Partial target hit @ {pos.take_profit_partial:.2f}")
                        pos.partial_exited = True
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action,
                            round(pos.entry_price * 1.005, 2),
                        )
                        logger.info(f"{symbol}: Stop moved to BE+0.5% @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 3: graduated trailing stop from highest close
                    # Breakpoints recalibrated for SWING targets (6-12%).
                    # Old thresholds (50%/100%) were HOLD-layer scale and never fired
                    # for swing moves; trail_pct=0.20 gave back the entire target gain.
                    # New: 12% trail early, 8% at partial-TP, 5% when well-extended.
                    grad_gain = (pos.highest_close - pos.entry_price) / pos.entry_price
                    if grad_gain >= 0.15:    # 15%+ gain → tight 5% trail
                        _trail_pct = 0.05
                    elif grad_gain >= 0.06:  # 6%+ gain (at/past partial TP) → 8% trail
                        _trail_pct = 0.08
                    else:                    # early-stage → 12% trail (was 20%)
                        _trail_pct = 0.12
                    grad_trail_stop = pos.highest_close * (1.0 - _trail_pct)

                    # Close-based stop: higher of hard stop_loss and graduated trail
                    effective_stop = max(pos.stop_loss, grad_trail_stop)
                    if close <= effective_stop:
                        reason = "grad_trail_stop" if grad_trail_stop > pos.stop_loss else "stop_loss"
                        logger.info(
                            f"{symbol}: {reason} hit @ close={close:.2f} "
                            f"(stop={pos.stop_loss:.2f}, grad={grad_trail_stop:.2f})"
                        )
                        if reason == "grad_trail_stop":
                            self._force_exit_position(symbol, pos, close, reason)
                        else:
                            self._close_position(symbol, pos, close, reason)
                        continue

                    # Full target on daily high (12%)
                    if high >= pos.take_profit_full:
                        logger.info(f"{symbol}: Full target hit @ {pos.take_profit_full:.2f} — closing.")
                        self._close_position(symbol, pos, pos.take_profit_full, "full_tp")
                        continue

                else:  # SELL / short
                    pct_gain = (pos.entry_price - close) / pos.entry_price
                    if pct_gain >= 0.02 and _pre_clamp_stop > pos.entry_price:
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action, pos.entry_price,
                        )
                        logger.info(f"{symbol}: Short stop trailed to breakeven @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 1: short partial TP → stop at BE-0.5%
                    if not pos.partial_exited and low <= pos.take_profit_partial:
                        logger.info(f"{symbol}: Short partial target hit @ {pos.take_profit_partial:.2f}")
                        pos.partial_exited = True
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action,
                            round(pos.entry_price * 0.995, 2),
                        )
                        logger.info(f"{symbol}: Short stop moved to BE-0.5% @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 3: graduated trailing stop for shorts (from lowest close)
                    # Breakpoints recalibrated for SWING targets (6-12%).
                    # Mirrors BUY recalibration — see BUY block comment above.
                    short_gain = (pos.entry_price - pos.highest_close) / pos.entry_price
                    if short_gain >= 0.15:    # 15%+ gain → tight 5% trail
                        _trail_pct = 0.05
                    elif short_gain >= 0.06:  # 6%+ gain (at/past partial TP) → 8% trail
                        _trail_pct = 0.08
                    else:                     # early-stage → 12% trail (was 20%)
                        _trail_pct = 0.12
                    grad_trail_stop_s = pos.highest_close * (1.0 + _trail_pct)

                    effective_stop_s = min(pos.stop_loss, grad_trail_stop_s)
                    if close >= effective_stop_s:
                        reason = "grad_trail_stop" if grad_trail_stop_s < pos.stop_loss else "stop_loss"
                        logger.info(f"{symbol}: Short {reason} hit @ close={close:.2f} — closing.")
                        if reason == "grad_trail_stop":
                            self._force_exit_position(symbol, pos, close, reason)
                        else:
                            self._close_position(symbol, pos, close, reason)
                        continue

                    if low <= pos.take_profit_full:
                        logger.info(f"{symbol}: Short full target hit @ {pos.take_profit_full:.2f} — closing.")
                        self._close_position(symbol, pos, pos.take_profit_full, "full_tp")
                        continue

            except Exception as e:
                logger.error(f"Monitor error for {symbol}: {e}")

        # ── HOLD exit monitoring ─────────────────────────────────────────────
        try:
            self._monitor_hold_exits()
        except Exception as e:
            logger.error(f"HOLD monitor wrapper error: {e}")

    # ── HOLD exit monitoring ─────────────────────────────────
    def _monitor_hold_exits(self) -> None:
        """
        Check HOLD positions for graduated trailing stop and SPY bear-streak exit.
        Called from monitor_positions() each cycle.
        """
        if not self.hold_positions:
            return

        # Update SPY bear streak
        try:
            spy_df = yf.download("SPY", period="2mo", interval="1d",
                                 progress=False, auto_adjust=True)
            if not spy_df.empty:
                if isinstance(spy_df.columns, pd.MultiIndex):
                    spy_df.columns = [c[0].lower() for c in spy_df.columns]
                else:
                    spy_df.columns = [c.lower() for c in spy_df.columns]
                spy_close = spy_df["close"].dropna()
                if len(spy_close) >= 2:
                    spy_bull = spy_close.iloc[-1] > spy_close.ewm(span=20).mean().iloc[-1]
                    if not spy_bull:
                        self._hold_spy_bear_streak += 1
                    else:
                        self._hold_spy_bear_streak = 0
        except Exception as e:
            logger.warning(f"HOLD SPY bear streak update failed: {e}")

        to_close = []
        for symbol, pos in list(self.hold_positions.items()):
            try:
                current_df = yf.download(symbol, period="5d", interval="1d",
                                         progress=False, auto_adjust=True)
                if current_df.empty:
                    continue
                if isinstance(current_df.columns, pd.MultiIndex):
                    current_df.columns = [c[0].lower() for c in current_df.columns]
                else:
                    current_df.columns = [c.lower() for c in current_df.columns]
                current = float(current_df["close"].iloc[-1])
                entry   = float(pos.get("entry_price", current))
                qty     = int(pos.get("qty", 1))
                highest = float(pos.get("highest_close", entry))

                # Update highest close
                if current > highest:
                    pos["highest_close"] = current
                    highest = current
                    _save_hold_positions(self.hold_positions)

                # Graduated trailing stop: 20% → 15% → 10% based on gain tier
                gain = (highest - entry) / entry if entry else 0.0
                if gain >= 1.0:
                    trail_pct = 0.10
                elif gain >= 0.5:
                    trail_pct = 0.15
                else:
                    trail_pct = HOLD_TRAIL_PCT
                trail_stop = highest * (1.0 - trail_pct)

                exit_reason = None
                if current <= trail_stop:
                    exit_reason = f"hold_trail_{trail_pct*100:.0f}pct"
                elif self._hold_spy_bear_streak >= HOLD_SPY_BEAR:
                    exit_reason = "hold_spy_bear"

                if exit_reason:
                    to_close.append((symbol, pos, current, exit_reason))
            except Exception as e:
                logger.error(f"HOLD monitor error ({symbol}): {e}")

        for symbol, pos, exit_price, exit_reason in to_close:
            try:
                qty       = int(pos.get("qty", 1))
                entry     = float(pos.get("entry_price", exit_price))
                pnl       = (exit_price - entry) * qty
                pnl_pct   = (exit_price - entry) / entry if entry else 0.0
                entry_dt  = pos.get("entry_date", "")
                hold_days = (date.today() - date.fromisoformat(entry_dt[:10])).days if entry_dt else 0
                if _is_order_halted(f"place_order HOLD_EXIT {symbol} sell qty={qty}"):
                    continue
                self.broker.place_order(symbol, qty, "sell")
                del self.hold_positions[symbol]
                _save_hold_positions(self.hold_positions)
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      symbol,
                    "layer":       "HOLD",
                    "action":      "exit",
                    "pattern":     pos.get("pattern", ""),
                    "entry_date":  entry_dt,
                    "exit_date":   date.today().isoformat(),
                    "entry_price": entry,
                    "exit_price":  exit_price,
                    "qty":         qty,
                    "pnl":         round(pnl, 2),
                    "pnl_pct":     round(pnl_pct, 4),
                    "exit_reason": exit_reason,
                    "hold_days":   hold_days,
                    "score":       pos.get("score", 0.0),
                })
                notifier.send_alert(
                    f"HOLD EXIT: {symbol} | {exit_reason} | "
                    f"Entry: ${entry:.2f} Exit: ${exit_price:.2f} | "
                    f"P&L: ${pnl:+.2f} ({pnl_pct*100:+.1f}%) | {hold_days}d held",
                    "CRITICAL",
                )
                logger.info(
                    f"HOLD EXIT: {symbol} | {exit_reason} | pnl=${pnl:+.2f} | days={hold_days}"
                )
            except Exception as e:
                logger.error(f"HOLD close error ({symbol}): {e}")

    # ── Pre-market morning scan ───────────────────────────────
    @staticmethod
    def _run_morning_scan_job() -> None:
        """9:15 ET pre-market scan — weekdays only."""
        if datetime.now().weekday() >= 5:   # 5=Saturday, 6=Sunday
            return
        logger.info("-- Pre-Market Morning Scan Starting (9:15 ET) --")
        try:
            morning_scan.run_morning_scan()
        except Exception as e:
            logger.error(f"Morning scan failed: {e}")

    @staticmethod
    def _run_daily_status() -> None:
        """4:15 PM ET — generate HTML daily status report via daily_status.py."""
        if datetime.now().weekday() >= 5:        return
        try:
            import daily_status
            daily_status.main()
        except Exception as e:
            logger.error(f"Daily status report failed: {e}")


# ── HOLD layer constants ─────────────────────────────────────────────────────
HOLD_MAX       = 3
HOLD_ALLOC     = 0.30
HOLD_TRAIL_PCT = 0.20
HOLD_SPY_BEAR  = 20
_HOLD_POS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "hold_positions.json")
_MACRO_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agents", "agent_macro_log.md")

# ── Macro agent bias loader ──────────────────────────────────────────────────
_BEARISH_KEYWORDS = ("bearish", "short", "downgrade", "negative", "headwind", "sell", "weakness")
_BULLISH_KEYWORDS = ("bullish", "long", "upgrade", "positive", "tailwind", "buy", "strength")
_DATE_HEADER_RE = re.compile(r"^##\s+(\d{4})-(\d{2})-(\d{2})")


def _macro_gate_decision(direction: str, macro_bias: Optional[str]) -> str:
    """Decide how the macro layer gates a candidate entry.

    Returns one of:
      * "veto"     — macro bias contradicts the trade direction; block entry.
      * "confirm"  — macro bias agrees with direction; award +0.5 bonus.
      * "untagged" — symbol has NO macro bias on record. Treat as NEUTRAL
                     (allow the entry) but the caller WARNs for visibility:
                     we are taking a directional trade the macro layer has
                     never evaluated (e.g. a ticker freshly added to
                     watchlist.json, or one outside the macro universe).

    The veto is SYMMETRIC by design: a BEARISH bias blocks BUY (long) entries
    AND a BULLISH bias blocks SELL (short) entries. This is what stops a short
    being opened into a bullish tape — the JPM-into-a-bullish-tape failure
    mode — just as it stops a long into a bearish tape. Any unrecognised bias
    value fails safe to NEUTRAL rather than silently blocking or confirming.
    """
    if not macro_bias:
        return "untagged"
    if (macro_bias == "bearish" and direction == "BUY") or \
       (macro_bias == "bullish" and direction == "SELL"):
        return "veto"
    if (macro_bias == "bearish" and direction == "SELL") or \
       (macro_bias == "bullish" and direction == "BUY"):
        return "confirm"
    # Unrecognised bias literal — fail safe to neutral (allow + warn).
    return "untagged"


def _load_macro_biases(watchlist: Optional[List[str]] = None) -> Dict[str, str]:
    """Scan agents/agent_macro_log.md for directional bias on watchlist symbols.

    Returns dict like {"JPM": "bearish", "SNOW": "bullish"}. Only entries from
    the last 48 hours are considered (based on `## YYYY-MM-DD` section headers
    in the log). If a symbol appears with both directions, the most recent
    direction wins. Returns {} on any error so callers proceed without bias.
    """
    biases: Dict[str, str] = {}
    try:
        if not os.path.exists(_MACRO_LOG_FILE):
            return biases
        with open(_MACRO_LOG_FILE, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except Exception as e:
        logger.warning(f"macro biases load error: {e}")
        return biases

    cutoff = datetime.now() - timedelta(hours=48)
    in_window = False
    saw_any_header = False
    symbols = [s.upper() for s in (watchlist or [])]

    for raw_line in lines:
        header_match = _DATE_HEADER_RE.match(raw_line.strip())
        if header_match:
            saw_any_header = True
            try:
                section_date = datetime(
                    int(header_match.group(1)),
                    int(header_match.group(2)),
                    int(header_match.group(3)),
                )
                in_window = section_date >= cutoff
            except ValueError:
                in_window = False
            continue

        # If no dated headers exist in the file, parse the whole file.
        if saw_any_header and not in_window:
            continue

        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        for sym in symbols:
            if sym not in line:
                continue
            bearish_hit = any(kw in low for kw in _BEARISH_KEYWORDS)
            bullish_hit = any(kw in low for kw in _BULLISH_KEYWORDS)
            if bearish_hit and not bullish_hit:
                biases[sym] = "bearish"
            elif bullish_hit and not bearish_hit:
                biases[sym] = "bullish"
            # Mixed/neither: leave any prior bias in place.

    return biases


# ── HOLD position persistence ────────────────────────────────────────────────
def _load_hold_positions() -> dict:
    try:
        os.makedirs(os.path.dirname(_HOLD_POS_FILE), exist_ok=True)
        if os.path.exists(_HOLD_POS_FILE):
            with open(_HOLD_POS_FILE) as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"hold_positions load error: {e}")
    return {}

def _save_hold_positions(positions: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_HOLD_POS_FILE), exist_ok=True)
        with open(_HOLD_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"hold_positions save error: {e}")


# ── EOD Concentration helpers ────────────────────────────────────────────────
# OCC option symbols start with the underlying ticker (1-5 caps) followed
# immediately by the 6-digit YYMMDD expiry. We use this to detect whether any
# live option leg already exists for a given underlying.
_NIGHT_QUEUE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "agents",
    "agent_night_queue.md",
)


def _escalate_concentration_to_coordinator(symbol: str, position: dict, check: dict) -> None:
    """Append a PENDING_REVIEW block to agents/agent_night_queue.md.

    Called from eod_concentration_check() when automated hedge placement
    fails or the broker lacks options support. Never closes the position —
    surfaces a decision for the coordinator: (a) place hedge, (b) reduce
    position below threshold, or (c) close.
    """
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        threshold = check.get("threshold_used", 0.20)
        pct = check.get("pct_of_account", 0.0)
        catalyst = check.get("catalyst_detail") or "none in 5 trading days"
        block = (
            "\n\n---\n\n"
            f"## CONCENTRATION_ESCALATION [{ts}] — {symbol}\n"
            "PENDING_REVIEW. Auto-generated by concentration_guard EOD check.\n\n"
            f"- symbol: {symbol}\n"
            f"- side: {position.get('side')}\n"
            f"- qty: {position.get('qty')}\n"
            f"- notional: ${float(position.get('notional', 0) or 0):,.0f}\n"
            f"- pct_of_equity: {pct:.2%}\n"
            f"- threshold: {threshold:.0%}\n"
            f"- catalyst: {catalyst}\n"
            f"- recommended hedge: {position.get('hedge_instrument')}\n"
            f"- action options: {position.get('action_required')}\n"
            "- automated hedge attempt: FAILED (broker lacks options support OR placement errored)\n"
            f"- decision required by next open: (a) coordinator places hedge, "
            f"(b) reduce position below {threshold:.0%}, or (c) close position\n"
            "- DO NOT close autonomously — manual coordinator review per policy.\n"
        )
        os.makedirs(os.path.dirname(_NIGHT_QUEUE_PATH), exist_ok=True)
        with open(_NIGHT_QUEUE_PATH, "a", encoding="utf-8") as fh:
            fh.write(block)
        logger.warning(
            f"EOD_CONCENTRATION: PENDING_REVIEW escalation appended to "
            f"agent_night_queue.md for {symbol}"
        )
    except Exception as e:
        logger.error(
            f"EOD_CONCENTRATION: escalation write failed for {symbol} — {e}"
        )


# ── Daily Review Job ─────────────────────────────────────────────────────────
def _run_daily_review_job() -> None:
    """5:00 PM ET — run daily_review analysis and feed kaizen pipeline."""
    if datetime.now().weekday() >= 5:
        return
    logger.info("-- Daily Trade Review Starting (5:00 PM ET) --")
    try:
        import daily_review
        daily_review.run_daily_review()
    except Exception as e:
        logger.error(f"Daily review failed: {e}")


# ── Entry Point ───────────────────────────────────────────────────────────────
def main():  # Fix 2: single def wraps all startup logic; eliminates duplicate __main__ + NameError
    from poison_pill import check_restart_trigger  # KAIZEN-017: poison-pill restart support

    import config as _cfg

    # FIX 5: warn loudly if EXPECTED_ACCOUNT_SUFFIX is empty in LIVE mode
    _trading_mode = getattr(_cfg, "TRADING_MODE", "PAPER")
    _expected_suffix = getattr(_cfg, "EXPECTED_ACCOUNT_SUFFIX", "")
    if _trading_mode == "LIVE" and _expected_suffix == "":
        logger.warning(
            "SAFETY: EXPECTED_ACCOUNT_SUFFIX is empty — account identity check is disabled "
            "in LIVE mode. Set this in config.py before going live."
        )

    # Load watchlist — priority: watchlist.json > config.WATCHLIST > DEFAULT_WATCHLIST
    _watchlist = None
    _wl_path = os.path.join(os.path.dirname(__file__), "watchlist.json")
    if os.path.exists(_wl_path):
        try:
            import json as _json
            with open(_wl_path) as _wf:
                _wl_data = _json.load(_wf)
            _watchlist = _wl_data.get("symbols") or None
            if _watchlist:
                logger.info(f"Watchlist loaded from watchlist.json: {len(_watchlist)} symbols")
        except Exception as _e:
            logger.warning(f"Failed to load watchlist.json: {_e} — using default")
    if not _watchlist:
        _watchlist = getattr(_cfg, "WATCHLIST", None) or None

    bot = SwingTradingBot(
        client_id=_cfg.SCHWAB_CLIENT_ID,
        client_secret=_cfg.SCHWAB_CLIENT_SECRET,
        account_id=_cfg.SCHWAB_ACCOUNT_ID,
        watchlist=_watchlist,
    )

    logger.info("=" * 60)
    logger.info("BattureBot v2 starting — PAPER MODE")
    logger.info(f"Broker: {type(bot.broker).__name__}")
    logger.info(f"Watchlist: {len(bot.watchlist)} symbols")
    logger.info("=" * 60)

    # Fix A (call site a): worthless-options sweep on startup.
    try:
        _swept = close_worthless_options(bot.broker)
        if _swept:
            logger.info(
                f"STARTUP_SWEEP: closed {_swept} worthless option leg(s) "
                f"left over from a prior session."
            )
    except Exception as _e:
        logger.warning(f"STARTUP_SWEEP: close_worthless_options raised: {_e}")

    # 2026-05-29 bad-day fix: sweep orphaned options.
    try:
        _orphans = bot._release_orphaned_options()
        if _orphans:
            logger.warning(
                f"STARTUP_ORPHAN_SWEEP: queued close for {_orphans} "
                f"orphan option leg(s) with no matching equity."
            )
    except Exception as _e:
        logger.warning(
            f"STARTUP_ORPHAN_SWEEP: _release_orphaned_options raised: {_e}"
        )

    # ── Scheduled jobs ────────────────────────────────────────────────────
    # Pre-market morning scan at 9:15 ET
    schedule.every().day.at("09:15").do(SwingTradingBot._run_morning_scan_job)

    # Hedge roll check at 9:45 ET — after open, before first scan.
    # Reads open hedges, evaluates roll eligibility, logs to
    # data/hedge_roll_opportunities.jsonl. NO orders are placed.
    try:
        from tools.hedge_roll_checker import HedgeRollChecker as _HedgeRollChecker
        _hedge_roll_checker = _HedgeRollChecker()
        schedule.every().day.at("09:45").do(_hedge_roll_checker.check_all_hedges)
        logger.info("HedgeRollChecker scheduled: daily hedge roll check at 09:45 ET.")
    except Exception as _hrc_err:
        logger.warning(
            f"HedgeRollChecker init failed — hedge roll check disabled: {_hrc_err}"
        )

    # Market scan every 5 minutes
    schedule.every(5).minutes.do(bot.scan_market)
    # Position monitoring every 5 minutes
    schedule.every(5).minutes.do(bot.monitor_positions)
    # Worthless-options sweep every 30 minutes
    schedule.every(30).minutes.do(lambda: close_worthless_options(bot.broker))
    # SCALP layer hard EOD close at 3:50 PM ET (dedicated job — belt-and-suspenders
    # alongside the check_exits() call in every scan_market cycle)
    def _scalp_eod_close():
        try:
            closed = bot.scalp.check_exits()
            for c in closed:
                logger.warning(
                    f"SCALP EOD JOB closed: {c.get('symbol')} x{c.get('qty')} "
                    f"pnl=${c.get('pnl', 0):+.2f}"
                )
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      c.get("symbol", ""),
                    "layer":       "SCALP",
                    "action":      "exit",
                    "entry_date":  c.get("entry_date", ""),
                    "exit_date":   date.today().isoformat(),
                    "qty":         c.get("qty", 0),
                    "entry_price": c.get("entry_price", 0.0),
                    "exit_price":  c.get("exit_price", 0.0),
                    "pnl":         c.get("pnl", 0.0),
                    "exit_reason": c.get("exit_reason", "eod_job"),
                })
        except Exception as e:
            logger.error(f"SCALP EOD close job failed: {e}")

    schedule.every().day.at("15:50").do(_scalp_eod_close)
    # EOD overnight-hedge enforcement at 3:45 PM ET
    schedule.every().day.at("15:45").do(bot.eod_concentration_check)
    # Daily status report at 4:15 PM ET
    schedule.every().day.at("16:15").do(SwingTradingBot._run_daily_status)
    # Daily trade review at 5:00 PM ET
    schedule.every().day.at("17:00").do(_run_daily_review_job)

    # Daily performance report + dashboard regeneration at 5:15 PM ET
    def _run_daily_report_job():
        try:
            from tools.daily_report import generate_daily_report
            generate_daily_report()
            logger.info("Daily performance report generated.")
        except Exception as e:
            logger.error(f"Daily report job failed: {e}")

    schedule.every().day.at("17:15").do(_run_daily_report_job)

    logger.info("Scheduler running. Press Ctrl+C to stop.")
    logger.info("First scan will run within 5 minutes (or immediately if during market hours).")

    # Run scan immediately on start if in valid trading window
    bot.scan_market()
    bot.monitor_positions()

    while True:
        schedule.run_pending()

        # ── KAIZEN-017: Poison-pill restart check ─────────────────────────
        # Agents request a restart by writing .restart_requested (via
        # poison_pill.request_restart()).  We detect it here and exit with
        # code 1 so NSSM's AppExit Default Restart policy fires.
        # NOTE: sys.exit(0) maps to AppExit 0 Exit (no NSSM restart) per
        # services/install_services.ps1 — non-zero is required here.
        if check_restart_trigger():
            logger.info("Restart requested via poison pill — exiting for NSSM reload.")
            sys.exit(1)

        time.sleep(30)

        # Auto-exit decision uses the SAME clock as the `schedule` library
        # (naive datetime.now()) so the hard stop never pre-empts the last
        # scheduled job — see _auto_exit_decision for the full rationale.
        _exit, _reason = _auto_exit_decision(datetime.now(), bool(bot.open_positions))
        if _exit:
            logger.info(f"Market closed — auto-exit ({_reason})")
            # Go dormant until the next session instead of exiting now. With NSSM
            # AppExit=Restart (all codes, 30s delay) an exit here would restart
            # immediately, re-hit the hard stop, and re-run the failing EOD
            # liquidation in a tight ~30-60s loop all night. Dormancy collapses
            # that to ONE clean restart at pre-open.
            _dormant_until_next_session()
            break

    # exit(1): NSSM AppExit=Restart brings up a fresh process for the new session.
    # Reached only after dormancy (one restart/day) or a poison-pill request.
    sys.exit(1)


def _auto_exit_decision(now: datetime, has_open_positions: bool) -> tuple[bool, str]:
    """Decide whether the main loop should auto-exit for the day.

    ``now`` MUST be naive host-local time (``datetime.now()``) — the same clock
    the ``schedule`` library uses to fire jobs. A previous version computed this
    with ``ZoneInfo("America/New_York")``; on a host whose clock is not set to NY
    wall time (e.g. a fixed -0500 offset that ignores DST) that ran ~1 hour ahead
    of the scheduler, so the hard stop fired before the 16:15 daily_status
    (equity_log) and 17:00 daily_review jobs — they never ran and equity_log went
    stale. Keeping this on the scheduler's clock guarantees those jobs run first.

    Returns (should_exit, reason). Hard stop 17:05 (after the last 17:00 job);
    soft stop 16:30 when flat.
    """
    total = now.hour * 60 + now.minute
    hard_stop = 17 * 60 + 5      # 5:05 PM — after the last scheduled (17:00) job
    soft_stop = 16 * 60 + 30     # 4:30 PM — exit early only if no open positions
    if total >= hard_stop:
        return True, f"hard stop {now.strftime('%H:%M')}"
    if total >= soft_stop and not has_open_positions:
        return True, f"soft stop {now.strftime('%H:%M')}, no open positions"
    return False, ""


# Host-local hour the next session "wakes" (pre-open). After hours the bot stays
# dormant (alive, not exiting) until this time rather than exit-restart-looping.
PREOPEN_HOUR = 9
DORMANT_POLL_SECONDS = 60  # poison-pill check cadence during dormancy


def _next_session_start(now: datetime) -> datetime:
    """Next host-local pre-open (PREOPEN_HOUR:00) strictly after ``now``."""
    preopen = now.replace(hour=PREOPEN_HOUR, minute=0, second=0, microsecond=0)
    if now >= preopen:
        preopen = preopen + timedelta(days=1)
    return preopen


def _is_overnight_gate_window(now_et: datetime) -> bool:
    """True only in the pre-close window [15:45, 16:00) ET on a weekday.

    The OVERNIGHT_HOLD_GATE is an "exit before close" decision, so it must only
    fire in the last 15 minutes of the regular session — never after the 16:00 ET
    close (Alpaca rejects market orders 403 after hours) nor on weekends. A prior
    version checked only ``>= 15:45`` with no upper bound, so it fired all evening
    (seen 21:09 ET on 2026-06-15) churning failed liquidations.
    """
    if now_et.weekday() >= 5:
        return False
    mod = now_et.hour * 60 + now_et.minute
    return 15 * 60 + 45 <= mod < 16 * 60


def _dormant_until_next_session(*, now_fn=datetime.now, sleep_fn=time.sleep,
                                restart_check=None) -> bool:
    """Sleep until the next session pre-open instead of exiting after hours.

    NSSM is configured AppExit=Restart for ALL codes (incl. 0) with a 30s delay,
    so exiting after hours triggers an immediate restart that re-hits the >=17:05
    hard stop and exits again — a tight overnight loop that also re-runs the
    (failing) OVERNIGHT_HOLD_GATE liquidation on every cycle. Changing the exit
    code cannot fix that. Staying dormant — alive, but running NO scan/monitor —
    until pre-open eliminates the loop; the caller then exits ONCE for a clean
    fresh-process restart at the new session.

    Sleeps in DORMANT_POLL_SECONDS chunks so a poison-pill restart stays
    responsive. Returns True if a restart was requested during dormancy (caller
    should exit immediately), else False once pre-open is reached.
    """
    if restart_check is None:
        from poison_pill import check_restart_trigger
        restart_check = check_restart_trigger
    target = _next_session_start(now_fn())
    logger.info(
        "Dormant until next session ~%s (host-local) — no scan/monitor while the "
        "market is closed; one clean restart at pre-open.",
        target.strftime("%Y-%m-%d %H:%M"),
    )
    while now_fn() < target:
        if restart_check():
            logger.info("Poison-pill restart requested during dormancy — exiting for NSSM reload.")
            return True
        sleep_fn(DORMANT_POLL_SECONDS)
    return False


if __name__ == "__main__":  # Fix 2: single entry point — main() is defined above
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
