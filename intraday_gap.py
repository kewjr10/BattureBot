"""
intraday_gap.py — Intraday gap-continuation module (PENDING_REVIEW, staging).

A small, self-contained scanner for the "gap and go" pattern, separate from
the swing engine. It runs once at 09:35 ET (after the first 5-minute bar
closes) and looks for names that gapped away from the prior close and then
*continued* in the gap direction on the opening bar.

    Gap DOWN > 0.5%  + first 5-min bar closed lower than it opened  -> SHORT
    Gap   UP > 0.5%  + first 5-min bar closed higher than it opened -> LONG

Risk model (mirrors the swing layer where it can):
    * stop   = the gap-fill level (previous close)
    * target = 1.5 x risk minimum (1.5:1 R:R)
    * size   = 1% account risk per trade
    * exit   = cover/flatten by 10:30 ET, or stop hit, or target hit
    * gate   = only names whose swing signal score is >= 7.0, so the gap
               confirms an existing trend rather than chasing a random gap.

----------------------------------------------------------------------------
STATUS: PENDING_REVIEW — staging only, NOT production.
Validate against live data before promoting. The 0.5% gap threshold and the
1.5:1 R:R floor are initial estimates and need calibration.
----------------------------------------------------------------------------

Design note — dependency injection
-----------------------------------
The scanner takes three injected providers so it carries no broker or network
dependency and is fully unit-testable:

    data_provider(symbol)  -> dict | None
        {"prev_close", "today_open", "first_bar_open", "first_bar_close"}
    score_provider(symbol) -> float        # swing signal score for the name
    equity_provider()      -> float        # current account equity

In live wiring these are thin closures over the broker / data API and the
swing scorer (see `build_live_scanner` and the schedule notes at the bottom).
"""

from __future__ import annotations

from datetime import time as _dtime
from typing import Callable, Dict, List, Optional


class IntradayGapScanner:
    """Scan a watchlist for confirmed gap-continuation setups."""

    # --- tunables (PENDING_REVIEW — initial estimates, need calibration) ---
    GAP_THRESHOLD = 0.005      # 0.5% minimum gap from prior close
    MIN_SIGNAL_SCORE = 7.0     # only trade names with a strong swing score
    MIN_RR = 1.5               # minimum reward:risk
    RISK_PCT = 0.01            # 1% account risk per trade
    SCAN_TIME = _dtime(9, 35)  # ET — after the first 5-min bar closes
    EXIT_TIME = _dtime(10, 30) # ET — hard flat-by deadline

    def __init__(
        self,
        watchlist: List[str],
        data_provider: Callable[[str], Optional[Dict[str, float]]],
        score_provider: Callable[[str], float],
        equity_provider: Optional[Callable[[], float]] = None,
    ) -> None:
        self.watchlist = list(watchlist)
        self.data_provider = data_provider
        self.score_provider = score_provider
        self.equity_provider = equity_provider or (lambda: 100_000.0)

    # ------------------------------------------------------------------ #
    # Entry gating
    # ------------------------------------------------------------------ #
    def should_enter(
        self, symbol: str, gap_pct: float, first_bar_confirms: bool
    ) -> bool:
        """True when a name clears all three gates: the first bar confirmed
        the gap direction, the gap magnitude clears the threshold, and the
        swing signal score is strong enough that the gap confirms an existing
        trend rather than being a random gap."""
        if not first_bar_confirms:
            return False
        if abs(gap_pct) < self.GAP_THRESHOLD:
            return False
        if self.score_provider(symbol) < self.MIN_SIGNAL_SCORE:
            return False
        return True

    # ------------------------------------------------------------------ #
    # Level + size math
    # ------------------------------------------------------------------ #
    def calculate_stop(
        self, entry: float, gap_direction: str, prev_close: float
    ) -> float:
        """Stop sits at the gap-fill level (the previous close).

        For a gap-down short that level is *above* entry; for a gap-up long it
        is *below* entry. Either way it is the price at which the gap fully
        closes, so it is the natural invalidation point for "gap and go".
        """
        if gap_direction not in ("down", "up"):
            raise ValueError(f"gap_direction must be 'down' or 'up', got {gap_direction!r}")
        return float(prev_close)

    def calculate_target(self, entry: float, stop: float, min_rr: float = 1.5) -> float:
        """Project a target at `min_rr` times the per-share risk, on the
        profitable side of entry. Direction is inferred from stop vs entry:
        stop above entry => short (target below); stop below => long (above).
        """
        risk = abs(entry - stop)
        if stop > entry:           # short: stop above entry, profit is downside
            return entry - min_rr * risk
        return entry + min_rr * risk  # long: stop below entry, profit is upside

    def calculate_position_size(self, entry: float, stop: float, equity: float) -> int:
        """Share count for 1% account risk per trade, floored to whole shares."""
        risk_per_share = abs(entry - stop)
        if risk_per_share <= 0:
            return 0
        risk_budget = equity * self.RISK_PCT
        return int(risk_budget // risk_per_share)

    # ------------------------------------------------------------------ #
    # Scan
    # ------------------------------------------------------------------ #
    def scan(self) -> List[Dict]:
        """Return the list of confirmed gap-continuation setups."""
        setups: List[Dict] = []
        equity = self.equity_provider()

        for symbol in self.watchlist:
            data = self.data_provider(symbol)
            if not data:
                continue
            prev_close = float(data.get("prev_close", 0.0) or 0.0)
            today_open = float(data.get("today_open", 0.0) or 0.0)
            first_bar_open = float(data.get("first_bar_open", 0.0) or 0.0)
            first_bar_close = float(data.get("first_bar_close", 0.0) or 0.0)
            if prev_close <= 0:
                continue

            gap_pct = (today_open - prev_close) / prev_close

            if gap_pct <= -self.GAP_THRESHOLD:
                gap_direction, side = "down", "SELL"
                first_bar_confirms = first_bar_close < first_bar_open  # continued lower
            elif gap_pct >= self.GAP_THRESHOLD:
                gap_direction, side = "up", "BUY"
                first_bar_confirms = first_bar_close > first_bar_open  # continued higher
            else:
                continue  # gap inside the threshold — ignore

            if not self.should_enter(symbol, gap_pct, first_bar_confirms):
                continue

            entry = first_bar_close  # enter at current price (first 5-min close)
            stop = self.calculate_stop(entry, gap_direction, prev_close)
            target = self.calculate_target(entry, stop, self.MIN_RR)
            qty = self.calculate_position_size(entry, stop, equity)
            if qty < 1:
                continue

            setups.append(
                {
                    "symbol": symbol,
                    "side": side,
                    "gap_direction": gap_direction,
                    "gap_pct": gap_pct,
                    "entry": entry,
                    "stop": stop,
                    "target": target,
                    "qty": qty,
                    "exit_by": self.EXIT_TIME.strftime("%H:%M"),
                    "signal_score": self.score_provider(symbol),
                }
            )
        return setups


# --------------------------------------------------------------------------
# Live wiring helper (illustrative — not invoked by the unit tests)
# --------------------------------------------------------------------------
def build_live_scanner(bot) -> IntradayGapScanner:
    """Construct a scanner wired to a live `SwingTradingBot`-style instance.

    Expects `bot` to expose `.watchlist`, `.api.get_market_data(symbol)`
    (a daily/intraday OHLC DataFrame), `.scan_symbol(...)` for the swing score,
    and `.broker.get_account()`. Kept here so the live and test entry points
    share one definition of the providers.
    """
    def _data(symbol: str) -> Optional[Dict[str, float]]:
        df = bot.api.get_market_data(symbol)
        if df is None or len(df) < 2:
            return None
        return {
            "prev_close": float(df["close"].iloc[-2]),
            "today_open": float(df["open"].iloc[-1]),
            # First 5-min bar of the day — caller supplies an intraday frame;
            # falls back to the daily open/close if only daily bars exist.
            "first_bar_open": float(df["open"].iloc[-1]),
            "first_bar_close": float(df["close"].iloc[-1]),
        }

    def _score(symbol: str) -> float:
        try:
            sig = bot.scan_symbol(symbol, equity=bot.broker.get_account().get("equity", 0.0))
            return float(getattr(sig, "confluence_score", 0.0)) if sig else 0.0
        except Exception:
            return 0.0

    def _equity() -> float:
        try:
            return float(bot.broker.get_account().get("equity", 0.0)) or 100_000.0
        except Exception:
            return 100_000.0

    return IntradayGapScanner(
        watchlist=list(getattr(bot, "watchlist", [])),
        data_provider=_data,
        score_provider=_score,
        equity_provider=_equity,
    )


# --------------------------------------------------------------------------
# Schedule wiring notes (PENDING_REVIEW — apply in staging, not production)
# --------------------------------------------------------------------------
# Two ways to run this at 09:35 ET, after the first 5-minute bar closes:
#
# 1. Inside the bot's position monitor (preferred — shares the broker session):
#        # once per trading day, when ET clock first passes 09:35
#        from intraday_gap import build_live_scanner
#        scanner = build_live_scanner(self)
#        for setup in scanner.scan():
#            # coordinator-directed execution only — place the short/long bracket
#            # with stop=setup["stop"], target=setup["target"], qty=setup["qty"];
#            # register a hard flat-by timer for setup["exit_by"] (10:30 ET).
#            ...
#
# 2. Separate NSSM task (isolated process):
#        nssm install BattureGapScan "C:\Path\to\python.exe" ^
#            "C:\Users\kewjr\BattureBot-Staging\intraday_gap_runner.py"
#        # gate the runner on an ET-time check (09:35) and exit after one pass;
#        # let Task Scheduler / NSSM fire it each market morning.
#
# Order placement is intentionally NOT in this module: per project hard rules a
# research/scan task never places orders. scan() only proposes setups; a
# coordinator-directed execution path is responsible for any bracket orders.
