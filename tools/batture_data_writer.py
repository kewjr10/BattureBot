"""
tools/batture_data_writer.py — Shared BattureData.inc heartbeat writer.
========================================================================

Called by every bot layer (SWING, FOREX, FUTURES, OVERNIGHT) after each scan
cycle to keep the Rainmeter widget's LastUpdate timestamp fresh.

Design
------
- Partial-patch strategy: reads the existing BattureData.inc, updates only the
  fields the calling bot owns, and writes back.  Avoids clobbering Alpaca equity
  / position data that only fetch_dashboard_data.py (the full-fidelity writer)
  has access to.
- Fields always patched: LastUpdate, BotStatus.
- Per-bot optional patches:
    FOREX     → OandaPosList, OandaPositions, OandaPnL, OandaRowText, OandaEquity
    (others)  → no position-level patch; heartbeat only.
- Thread/process safe: OneDrive locks prevent os.replace() on the Skins folder
  (same constraint as fetch_dashboard_data._atomic_write), so we write directly.
  The write is small (a few KB) and completes well under the ~100 ms OneDrive
  sync window; no external lock is needed.
- Silent failure: if the OneDrive path is absent or unwritable (CI, Linux, dev
  checkout) the function logs a debug line and returns without raising.

Usage
-----
    from tools.batture_data_writer import write_batture_data_inc

    # Heartbeat only (SWING, FUTURES, OVERNIGHT):
    write_batture_data_inc(positions=None, equity=None, bot_name="SWING")

    # FOREX — pass normalised positions list from broker:
    write_batture_data_inc(
        positions=open_positions_list,   # [{symbol, side, qty, unrealized_pl}, ...]
        equity=oanda_equity_float,       # account NAV in USD
        bot_name="FOREX",
    )

Public API
----------
    write_batture_data_inc(
        positions : list | dict | None,
        equity    : float | None,
        bot_name  : str   = "SWING",
    ) -> None
"""

from __future__ import annotations

import datetime
import logging
import os
import sys
from typing import Dict, List, Optional, Union

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Output path — same logic as fetch_dashboard_data.py so they point to the
# same file.
# ---------------------------------------------------------------------------
_RAINMETER_SKINS_DIR = r"C:\Users\kewjr\OneDrive\Documents\Rainmeter\Skins\BattureBot"

if sys.platform == "win32" and os.path.isdir(_RAINMETER_SKINS_DIR):
    _OUT_INC = os.path.join(_RAINMETER_SKINS_DIR, "BattureData.inc")
else:
    # Fallback: next to this file's parent directory (repo root / BattureData.inc)
    _OUT_INC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "BattureData.inc")

# ---------------------------------------------------------------------------
# Rainmeter color constants (must match fetch_dashboard_data.py exactly).
# ---------------------------------------------------------------------------
_GREEN = "0,255,136,255"
_RED   = "255,59,59,255"
_GOLD  = "255,184,0,255"
_MUTED = "74,85,104,255"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_inc(path: str) -> Dict[str, str]:
    """Parse an existing BattureData.inc into a key→value dict.

    The file format is:
        [Variables]
        Key=Value
        ...

    Values may contain any characters (including '=' in DataJSON base64).
    We split only on the FIRST '=' per line so base64 DataJSON survives intact.
    Returns an empty dict if the file is missing or unreadable.
    """
    result: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n\r")
                if line.startswith("[") or not line:
                    continue
                if "=" in line:
                    k, _, v = line.partition("=")
                    result[k] = v
    except (OSError, IOError):
        pass
    return result


def _write_inc(path: str, kvs: Dict[str, str]) -> None:
    """Write kvs as a [Variables] block.

    Preserves insertion order.  Uses direct open/write (no atomic rename)
    because OneDrive locks prevent os.replace() on the Skins folder — same
    constraint as fetch_dashboard_data._atomic_write().
    """
    lines = ["[Variables]"]
    for k, v in kvs.items():
        lines.append("{}={}".format(k, v))
    content = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def _fmt_oanda_pos_lines(positions: List[dict]) -> str:
    """Format OANDA positions into the '#CRLF#'-delimited line format."""
    if not positions:
        return "No open positions"

    parts = []
    for p in positions[:8]:
        sym = p.get("display") or p.get("symbol", "")
        side = p.get("side", "")
        qty  = p.get("qty", "")
        upl  = float(p.get("unrealized_pl", 0) or 0)
        sign = "+" if upl >= 0 else "-"
        parts.append("{}  {} {}  {}${:,.2f}".format(sym, side, qty, sign, abs(upl)))

    return "#CRLF#".join(parts)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def write_batture_data_inc(
    positions: Union[List[dict], Dict[str, dict], None],
    equity:    Optional[float],
    bot_name:  str = "SWING",
) -> None:
    """Patch BattureData.inc with a fresh LastUpdate and bot-specific data.

    Parameters
    ----------
    positions:
        Open positions in any of these forms:
          - None / empty → no position-level patch; heartbeat only.
          - list of dicts: [{symbol, side, qty, unrealized_pl, ...}, ...]
            (format returned by OANDABroker.get_positions())
          - dict keyed by symbol: {sym: {side, qty, unrealized_pl, ...}}
            (format returned by ForexBot._open_positions())
        Only consumed when bot_name == "FOREX".
    equity:
        Account NAV in USD (OANDA practice account).  Only consumed when
        bot_name == "FOREX".
    bot_name:
        Label for the active bot layer.  Embedded in BotStatus so the widget
        shows which layer is alive.  Expected values: "SWING", "FOREX",
        "FUTURES", "OVERNIGHT".
    """
    try:
        _do_write(positions, equity, bot_name)
    except Exception as exc:  # noqa: BLE001
        # Never let a dashboard write crash a trading bot.
        logger.debug("write_batture_data_inc: silent error: %s", exc)


def _do_write(
    positions: Union[List[dict], Dict[str, dict], None],
    equity:    Optional[float],
    bot_name:  str,
) -> None:
    path = _OUT_INC

    # Bail out early if the path doesn't exist and we can't create its parent.
    parent = os.path.dirname(path)
    if not os.path.isdir(parent):
        logger.debug("write_batture_data_inc: parent dir absent (%s) — skipping", parent)
        return

    # Read the current file contents so we preserve everything we don't own.
    kvs = _read_inc(path)

    # If the file was empty / missing, seed with a minimal valid structure so
    # Rainmeter doesn't see a blank file.
    if not kvs:
        kvs = {
            "Equity": "N/A",
            "EquityDate": "",
            "EquitySource": "pending",
            "TodayPnL": "N/A",
            "PnLColor": _MUTED,
            "PnLSource": "pending",
            "PosCount": "0",
            "PosList": "No open positions",
            "BotStatus": "UNKNOWN",
            "BotColor": _GOLD,
            "AlertCount": "0",
            "LastUpdate": "",
        }

    # ── Always-patched fields ──────────────────────────────────────────────────
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    kvs["LastUpdate"] = now_str
    kvs["BotStatus"]  = "RUNNING ({})".format(bot_name)
    kvs["BotColor"]   = _GREEN

    # ── FOREX-specific patches ────────────────────────────────────────────────
    if bot_name == "FOREX":
        # Normalise positions to a list.
        pos_list: List[dict] = []
        if isinstance(positions, dict):
            pos_list = list(positions.values())
        elif isinstance(positions, list):
            pos_list = positions

        upl_total = sum(float(p.get("unrealized_pl", 0) or 0) for p in pos_list)
        pos_count = len(pos_list)

        kvs["OandaPositions"] = str(pos_count)
        kvs["OandaPosList"]   = _fmt_oanda_pos_lines(pos_list)

        sign = "+" if upl_total >= 0 else "-"
        kvs["OandaPnL"]      = "{}${:,.2f}".format(sign, abs(upl_total))
        kvs["OandaPnLColor"] = _GREEN if upl_total > 0 else _RED if upl_total < 0 else _MUTED

        if equity is not None:
            kvs["OandaEquity"] = "${:,.2f}".format(equity)
            pnl_short = "{}${:,.0f}".format(sign, abs(upl_total))
            kvs["OandaRowText"] = "  {}   {}   {} pos".format(
                kvs["OandaEquity"], pnl_short, pos_count)

    _write_inc(path, kvs)
    logger.debug("write_batture_data_inc: patched %s for bot_name=%s", path, bot_name)
