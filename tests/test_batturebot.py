"""
test_batturebot.py — BattureBot critical-path test suite
=========================================================
Covers:
  1. Signal scoring — MIN_SCORE threshold gates entries
  2. Trailing stop update — _update_stop_order called when stop is raised
  3. Scale-in — broker.place_order called for second lot (not just memory update)
  4. structural_filter — rejects candidates below 7.5 score threshold
  5. Risk sizing — position size calculations (2% risk, notional cap)
  6. EOD safety — daily loss limit halts new entries

Run with:  pytest tests/ -v  (from BattureBot directory)
"""

import sys
import os
import json
import types
import importlib
from datetime import datetime, date, timedelta
from unittest.mock import MagicMock, patch, call, PropertyMock
import pandas as pd
import numpy as np
import pytest

# ---------------------------------------------------------------------------
# PATH SETUP — ensure BattureBot root is importable
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


# ---------------------------------------------------------------------------
# STUB OUT MODULES THAT REQUIRE LIVE CREDENTIALS / NETWORK
# ---------------------------------------------------------------------------

def _make_stub(name: str, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


# config — provide fake credentials so nothing tries to connect
_config_stub = _make_stub(
    "config",
    SCHWAB_CLIENT_ID="fake-id",
    SCHWAB_CLIENT_SECRET="fake-secret",
    SCHWAB_ACCOUNT_ID="fake-acct",
    BROKER_MODE="BACKTEST",
    TRADING_MODE="PAPER",
    EXPECTED_ACCOUNT_SUFFIX="",
    ANTHROPIC_API_KEY="",
    ALPACA_API_KEY="",
    ALPACA_SECRET_KEY="",
)
sys.modules["config"] = _config_stub

# schwab_auth
_schwab_stub = _make_stub("schwab_auth")
_schwab_stub.SchwabTokenManager = MagicMock()
sys.modules["schwab_auth"] = _schwab_stub

# anthropic
_anthropic_stub = _make_stub("anthropic")
_anthropic_stub.Anthropic = MagicMock()
sys.modules["anthropic"] = _anthropic_stub

# notifier
_notifier_stub = _make_stub("notifier", send_alert=MagicMock())
_notifier_stub.SlackAlerter = MagicMock()
sys.modules["notifier"] = _notifier_stub

# macro_sentinel
_macro_stub = _make_stub("macro_sentinel", get_signal_block=MagicMock(return_value={}))
sys.modules["macro_sentinel"] = _macro_stub

# morning_scan
sys.modules["morning_scan"] = _make_stub("morning_scan", run_morning_scan=MagicMock())

# daily_status / daily_review
sys.modules["daily_status"] = _make_stub("daily_status", main=MagicMock())
sys.modules["daily_review"] = _make_stub("daily_review", run_daily_review=MagicMock())

# schedule
_schedule_stub = _make_stub("schedule")
_schedule_stub.every = MagicMock(return_value=MagicMock())
sys.modules["schedule"] = _schedule_stub

# options_broker / moonshot / wheel / forex / futures layers
for _mod_name in ("options_broker", "moonshot_layer", "wheel_layer", "forex_layer", "futures_layer"):
    _m = _make_stub(_mod_name)
    # Provide the classes referenced in SwingTradingBot.__init__
    _cls = MagicMock()
    _cls.return_value = MagicMock()
    if _mod_name == "options_broker":
        _m.AlpacaOptionsBroker = _cls
    elif _mod_name == "moonshot_layer":
        _m.MoonshotLayer = _cls
    elif _mod_name == "wheel_layer":
        _m.WheelLayer = _cls
    elif _mod_name == "forex_layer":
        _m.ForexLayer = _cls
    elif _mod_name == "futures_layer":
        _m.FuturesLayer = _cls
    sys.modules[_mod_name] = _m

# contrarian_monitor
_cm_stub = _make_stub("contrarian_monitor", contrarian_threshold_bump=MagicMock(return_value=0.0))
sys.modules["contrarian_monitor"] = _cm_stub

# execution_score
_es_stub = _make_stub("execution_score", execution_threshold_bump=MagicMock(return_value=0.0))
sys.modules["execution_score"] = _es_stub

# hold_classifier
_hc_stub = _make_stub("hold_classifier", is_hold_candidate=MagicMock(return_value=None))
_hc_stub.HoldSignal = MagicMock()
sys.modules["hold_classifier"] = _hc_stub

# yfinance — return empty DataFrame by default (tests supply their own data)
_yf_stub = _make_stub("yfinance")
_yf_stub.download = MagicMock(return_value=pd.DataFrame())
_yf_stub.Ticker = MagicMock(return_value=MagicMock(calendar=None))
sys.modules["yfinance"] = _yf_stub

# requests (keep real module but tests can patch individual calls)
# broker uses requests — keep real; individual tests mock broker methods directly

# ---------------------------------------------------------------------------
# NOW import the modules under test
# ---------------------------------------------------------------------------
import trade_decider as td
from trade_decider import structural_filter

# Import broker — needs config stub already in place
import broker as bk

# Import the main bot module (heavy, but stubs are all in place)
import swing_trading_bot_v2 as bot_mod
from swing_trading_bot_v2 import (
    TradeCalculator,
    SignalScorer,
    TechnicalAnalysis,
    Position,
    TradeSignal,
    SwingTradingBot,
    MIN_SCORE_TREND,
)


# ===========================================================================
# HELPERS
# ===========================================================================

def _make_trending_df(n: int = 200, seed: int = 42) -> pd.DataFrame:
    """
    Synthetic daily OHLCV DataFrame with a clear uptrend so that EMA alignment
    (20 > 50 > 200) is satisfied and ADX is high.  Volume is always 2x SMA.
    """
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.4, 0.5, n))   # steady drift up
    close = np.maximum(close, 1.0)
    high   = close * (1 + rng.uniform(0.001, 0.01, n))
    low    = close * (1 - rng.uniform(0.001, 0.01, n))
    open_  = close * (1 + rng.uniform(-0.005, 0.005, n))
    volume = rng.integers(2_000_000, 3_000_000, n).astype(float)
    idx = pd.date_range("2025-01-01", periods=n, freq="B")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close,
                         "volume": volume}, index=idx)


def _make_bot_with_sim_broker() -> SwingTradingBot:
    """
    Return a SwingTradingBot instance wired to a SimBroker, with all external
    calls (API, yfinance, macro_sentinel, etc.) pre-stubbed.
    """
    with patch.object(bot_mod, "_load_hold_positions", return_value={}):
        b = SwingTradingBot.__new__(SwingTradingBot)
        b.watchlist = ["AAPL"]
        b.max_positions = 3
        b.capital_per_trade = 50_000.0
        b.open_positions = {}
        b.equity = 50_000.0
        b.is_running = False
        b.broker = bk.SimBroker(starting_equity=50_000.0)
        b.hold_positions = {}
        b._hold_spy_bear_streak = 0
        b._today = None
        b.daily_start_equity = 50_000.0
        b.daily_realized_pnl = 0.0
        b.daily_halt = False
        b._recently_opened = {}
        b.api = MagicMock()
        b.ta = TechnicalAnalysis()
        b.moonshot = MagicMock()
        b.wheel = MagicMock()
        b.forex = MagicMock()
        b.futures = MagicMock()
    return b


def _make_position(
    symbol: str = "AAPL",
    action: str = "BUY",
    entry_price: float = 100.0,
    stop_loss: float = 95.0,
    take_profit_partial: float = 106.0,
    take_profit_full: float = 112.0,
    position_size: int = 10,
    half_shares: int = 5,
    scale_in_done: bool = False,
    partial_exited: bool = False,
    highest_close: float = 0.0,
    stop_order_id: str = "",
) -> Position:
    return Position(
        symbol=symbol,
        action=action,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit_partial=take_profit_partial,
        take_profit_full=take_profit_full,
        position_size=position_size,
        half_shares=half_shares,
        scale_in_done=scale_in_done,
        partial_exited=partial_exited,
        highest_close=highest_close,
        stop_order_id=stop_order_id,
        entry_time=datetime.now() - timedelta(days=1),
    )


# ===========================================================================
# 1. SIGNAL SCORING — MIN_SCORE threshold gates entries
# ===========================================================================

class TestSignalScoring:
    """Verify that scan_symbol returns None when the confluence score is below threshold."""

    def test_min_score_constant_is_7_5(self):
        assert MIN_SCORE_TREND == 7.5

    def test_score_below_threshold_rejected(self):
        """
        Patch contrarian + execution bump to 0, then force score < MIN_SCORE_TREND.
        scan_symbol must return None.
        """
        b = _make_bot_with_sim_broker()
        df = _make_trending_df()
        b.api.get_market_data.return_value = df

        low_score = 5.0
        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(low_score, "BUY", ["EMA bullish alignment (20>50>200)"])), \
             patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0), \
             patch("execution_score.execution_threshold_bump", return_value=0.0):
            result = b.scan_symbol("AAPL", equity=50_000.0, spy_bull=True)

        assert result is None, "Score below MIN_SCORE_TREND should be rejected"

    def test_score_exactly_at_threshold_accepted(self):
        """Score == MIN_SCORE_TREND (with zero bumps) should produce a signal."""
        b = _make_bot_with_sim_broker()
        df = _make_trending_df()
        b.api.get_market_data.return_value = df

        exact_score = MIN_SCORE_TREND
        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(exact_score, "BUY", ["EMA bullish alignment"])), \
             patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0), \
             patch("execution_score.execution_threshold_bump", return_value=0.0), \
             patch.object(bot_mod.TradeCalculator, "calculate",
                          return_value={
                              "stop_loss": 95.0, "partial_tp": 106.0, "full_tp": 112.0,
                              "position_size": 5, "risk_reward": 2.5,
                              "stop_dist_pct": 2.5, "risk_pct": 0.015,
                          }):
            result = b.scan_symbol("AAPL", equity=50_000.0, spy_bull=True)

        assert result is not None, "Score == MIN_SCORE_TREND should pass threshold gate"
        assert result.confluence_score == exact_score

    def test_score_above_threshold_accepted(self):
        """Score well above threshold should produce a valid signal."""
        b = _make_bot_with_sim_broker()
        df = _make_trending_df()
        b.api.get_market_data.return_value = df

        high_score = 9.5
        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(high_score, "BUY", ["EMA bullish alignment", "MACD", "Volume"])), \
             patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0), \
             patch("execution_score.execution_threshold_bump", return_value=0.0), \
             patch.object(bot_mod.TradeCalculator, "calculate",
                          return_value={
                              "stop_loss": 94.0, "partial_tp": 106.0, "full_tp": 112.0,
                              "position_size": 12, "risk_reward": 3.0,
                              "stop_dist_pct": 3.0, "risk_pct": 0.025,
                          }):
            result = b.scan_symbol("AAPL", equity=50_000.0, spy_bull=True)

        assert result is not None
        assert result.confluence_score == high_score

    def test_threshold_bump_raises_effective_threshold(self):
        """
        When contrarian + execution bumps push effective_threshold above the raw score,
        scan_symbol must reject the signal.
        """
        b = _make_bot_with_sim_broker()
        df = _make_trending_df()
        b.api.get_market_data.return_value = df

        raw_score = 8.0  # above MIN_SCORE_TREND but will be exceeded by bumps
        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(raw_score, "BUY", ["EMA bullish alignment"])), \
             patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=1.0), \
             patch("execution_score.execution_threshold_bump", return_value=1.0):
            # effective_threshold = 7.5 + 1.0 + 1.0 = 9.5  >  raw_score 8.0
            result = b.scan_symbol("AAPL", equity=50_000.0, spy_bull=True)

        assert result is None, "Bumped threshold should block an otherwise-passing score"

    def test_ranging_regime_is_skipped(self):
        """Trending-only mode: RANGING regime should always return None."""
        b = _make_bot_with_sim_broker()
        df = _make_trending_df()
        b.api.get_market_data.return_value = df

        with patch.object(bot_mod.RegimeDetector, "detect", return_value="RANGING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False):
            result = b.scan_symbol("AAPL", equity=50_000.0, spy_bull=True)

        assert result is None, "RANGING regime must be skipped in trending-only mode"


# ===========================================================================
# 2. TRAILING STOP UPDATE — _update_stop_order called when stop is raised
# ===========================================================================

class TestTrailingStopUpdate:
    """
    Verify that monitor_positions() calls _update_stop_order exactly when
    the stop level is raised (breakeven trail at +3%, partial TP hit).
    """

    def _build_monitoring_context(self, close: float, high: float, low: float,
                                  entry_price: float = 100.0,
                                  partial_exited: bool = False,
                                  stop_loss: float = 94.0) -> tuple:
        """Build bot + position + OHLCV df for a BUY monitoring scenario."""
        b = _make_bot_with_sim_broker()
        pos = _make_position(
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit_partial=entry_price * 1.06,
            take_profit_full=entry_price * 1.12,
            partial_exited=partial_exited,
            highest_close=entry_price,
            stop_order_id="ord-1234",
        )
        b.open_positions["AAPL"] = pos

        n = 200
        df = _make_trending_df(n=n)
        # Override last bar with the specific test close/high/low
        df.iloc[-1, df.columns.get_loc("close")] = close
        df.iloc[-1, df.columns.get_loc("high")]  = high
        df.iloc[-1, df.columns.get_loc("low")]   = low
        b.api.get_market_data.return_value = df
        return b, pos

    def test_breakeven_trail_triggers_update_stop_order(self):
        """
        BUY position gains >= 3%: stop_loss is moved to entry_price and
        _update_stop_order MUST be called.
        """
        entry = 100.0
        # +4% gain triggers the breakeven trail
        close = entry * 1.04
        b, pos = self._build_monitoring_context(close=close, high=close * 1.005, low=close * 0.995,
                                                entry_price=entry, stop_loss=entry * 0.94)

        with patch.object(b, "_update_stop_order") as mock_update, \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False):
            b.monitor_positions()

        # stop should have been moved to at least entry_price
        assert pos.stop_loss >= entry, "Stop should be trailed to breakeven after +3% gain"
        mock_update.assert_called(), "_update_stop_order must be called when stop is raised"

    def test_partial_tp_hit_triggers_update_stop_order(self):
        """
        When high >= take_profit_partial the stop is moved to BE+0.5% and
        _update_stop_order MUST be called.
        """
        entry = 100.0
        # High exactly at partial TP level (6%)
        partial_tp = entry * 1.06
        b, pos = self._build_monitoring_context(
            close=entry * 1.05,
            high=partial_tp,
            low=entry * 1.03,
            entry_price=entry,
            stop_loss=entry * 0.94,
            partial_exited=False,
        )

        with patch.object(b, "_update_stop_order") as mock_update, \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False):
            b.monitor_positions()

        assert pos.partial_exited, "partial_exited flag should be set"
        expected_stop = round(entry * 1.005, 2)
        assert pos.stop_loss == expected_stop, \
            f"Stop should be BE+0.5% after partial TP; got {pos.stop_loss}"
        mock_update.assert_called(), "_update_stop_order must be called after partial TP"

    def test_no_stop_update_when_no_gain(self):
        """
        If price hasn't moved enough to trigger any stop trail, _update_stop_order
        should NOT be called.
        """
        entry = 100.0
        # Only +1% — below the 3% breakeven trail threshold
        close = entry * 1.01
        b, pos = self._build_monitoring_context(
            close=close, high=close * 1.001, low=close * 0.999,
            entry_price=entry, stop_loss=entry * 0.94
        )

        with patch.object(b, "_update_stop_order") as mock_update, \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False):
            b.monitor_positions()

        mock_update.assert_not_called(), "_update_stop_order must NOT fire without a meaningful gain"

    def test_update_stop_order_calls_broker_api(self):
        """
        _update_stop_order itself must cancel the old stop and submit a new one
        via the broker's HTTP shim methods (not just update the in-memory stop_loss).
        """
        b = _make_bot_with_sim_broker()
        b.broker.cancel_order_by_id = MagicMock()
        b.broker.submit_stop_order = MagicMock(return_value={"id": "new-stop-456"})

        pos = _make_position(stop_order_id="old-stop-123", stop_loss=97.0)
        b._update_stop_order(pos, "AAPL")

        b.broker.cancel_order_by_id.assert_called_once_with("old-stop-123")
        b.broker.submit_stop_order.assert_called_once()
        call_kwargs = b.broker.submit_stop_order.call_args
        assert call_kwargs.kwargs.get("stop_price") == 97.0 or \
               (call_kwargs.args and 97.0 in call_kwargs.args), \
               "New stop order must use updated stop_loss price"

    def test_update_stop_order_no_op_when_no_stop_order_id(self):
        """If stop_order_id is empty, _update_stop_order is a no-op (no crash)."""
        b = _make_bot_with_sim_broker()
        b.broker.cancel_order_by_id = MagicMock()
        b.broker.submit_stop_order = MagicMock()
        pos = _make_position(stop_order_id="")  # no active broker stop
        b._update_stop_order(pos, "AAPL")
        b.broker.cancel_order_by_id.assert_not_called()


# ===========================================================================
# 3. SCALE-IN — broker.place_order called for second lot
# ===========================================================================

class TestScaleIn:
    """
    Verify that when the scale-in condition is met within 3 days, broker.place_order
    is called for the additional half-shares — position_size must not grow unless
    the broker order succeeds.
    """

    def _build_scale_in_context(self, hold_days: int, close_direction: str = "above") -> tuple:
        b = _make_bot_with_sim_broker()
        entry = 100.0
        pos = _make_position(
            entry_price=entry,
            stop_loss=94.0,
            position_size=5,
            half_shares=5,
            scale_in_done=False,
            highest_close=entry,
        )
        # Fake entry_time so hold_days is as requested
        pos.entry_time = datetime.now() - timedelta(days=hold_days)
        b.open_positions["AAPL"] = pos

        n = 200
        df = _make_trending_df(n=n)
        close = entry * 1.02 if close_direction == "above" else entry * 0.98
        df.iloc[-1, df.columns.get_loc("close")] = close
        df.iloc[-1, df.columns.get_loc("high")]  = close * 1.005
        df.iloc[-1, df.columns.get_loc("low")]   = close * 0.995
        b.api.get_market_data.return_value = df
        return b, pos

    def test_scale_in_places_broker_order_within_window(self):
        """Within 3 days and price above entry: broker.place_order must be called."""
        b, pos = self._build_scale_in_context(hold_days=1)
        original_size = pos.position_size

        with patch.object(b.broker, "place_order",
                          return_value={"status": "filled"}) as mock_order:
            b.monitor_positions()

        mock_order.assert_called_once_with("AAPL", 5, "buy")
        assert pos.scale_in_done, "scale_in_done must be True after successful scale-in"
        assert pos.position_size == original_size + 5, \
            "position_size must increase by half_shares after successful scale-in"

    def test_scale_in_reverts_position_size_on_broker_failure(self):
        """
        If broker.place_order raises, position_size must be reverted and
        scale_in_done must still be True (window closed, no retry).
        """
        b, pos = self._build_scale_in_context(hold_days=2)
        original_size = pos.position_size

        with patch.object(b.broker, "place_order", side_effect=RuntimeError("API down")):
            b.monitor_positions()

        assert pos.position_size == original_size, \
            "position_size must be reverted if broker order fails"
        assert pos.scale_in_done, \
            "scale_in_done should still be set so we don't retry infinitely"

    def test_scale_in_not_called_after_window_closed(self):
        """Beyond 3 days: scale_in_done should be set True (window closed) but no order placed."""
        b, pos = self._build_scale_in_context(hold_days=4)

        with patch.object(b.broker, "place_order",
                          return_value={"status": "filled"}) as mock_order:
            b.monitor_positions()

        mock_order.assert_not_called()
        assert pos.scale_in_done, "scale_in_done should be set True once window expires"

    def test_scale_in_not_called_when_already_done(self):
        """scale_in_done=True: no additional broker order should be placed."""
        b = _make_bot_with_sim_broker()
        pos = _make_position(scale_in_done=True, position_size=10, half_shares=5)
        pos.entry_time = datetime.now() - timedelta(days=1)
        b.open_positions["AAPL"] = pos

        df = _make_trending_df(n=200)
        df.iloc[-1, df.columns.get_loc("close")] = 103.0
        df.iloc[-1, df.columns.get_loc("high")]  = 103.5
        df.iloc[-1, df.columns.get_loc("low")]   = 102.0
        b.api.get_market_data.return_value = df

        with patch.object(b.broker, "place_order",
                          return_value={"status": "filled"}) as mock_order:
            b.monitor_positions()

        mock_order.assert_not_called()

    def test_scale_in_no_order_when_price_not_confirmed(self):
        """BUY position where close < entry_price: no scale-in should fire."""
        b, pos = self._build_scale_in_context(hold_days=1, close_direction="below")

        with patch.object(b.broker, "place_order",
                          return_value={"status": "filled"}) as mock_order:
            b.monitor_positions()

        mock_order.assert_not_called()
        assert not pos.scale_in_done, \
            "scale_in_done should remain False when price confirmation absent within window"


# ===========================================================================
# 4. structural_filter — rejects candidates below 7.5 score threshold
# ===========================================================================

class TestStructuralFilter:
    """Test trade_decider.structural_filter gate logic."""

    def test_rejects_score_below_threshold(self):
        candidate = {"symbol": "AAPL", "action": "BUY", "confidence": "HIGH"}
        assert structural_filter(candidate, 7.4) is False
        assert structural_filter(candidate, 5.0) is False
        assert structural_filter(candidate, 0.0) is False

    def test_accepts_score_at_threshold(self):
        candidate = {"symbol": "AAPL", "action": "BUY", "confidence": "HIGH"}
        assert structural_filter(candidate, 7.5) is True

    def test_accepts_score_above_threshold(self):
        candidate = {"symbol": "NVDA", "action": "BUY", "confidence": "HIGH"}
        assert structural_filter(candidate, 9.0) is True
        assert structural_filter(candidate, 11.0) is True

    def test_threshold_is_7_5_exactly(self):
        """Edge: 7.499... must be rejected; 7.500 must pass."""
        candidate = {"symbol": "MSFT"}
        assert structural_filter(candidate, 7.499) is False
        assert structural_filter(candidate, 7.500) is True

    def test_filter_independent_of_candidate_contents(self):
        """Filter only cares about technical_score, not candidate dict contents."""
        assert structural_filter({}, 8.0) is True
        assert structural_filter({"anything": "here"}, 6.0) is False


# ===========================================================================
# 5. RISK SIZING — position size calculations (2% risk, notional cap)
# ===========================================================================

class TestRiskSizing:
    """
    Verify TradeCalculator.calculate() uses score-tiered risk% correctly
    and that calculated position sizes are consistent with equity * risk_pct / risk_per_share.
    """

    # Standard test params: ATR is 2% of entry (well within 4% MAX_ATR_PCT)
    ENTRY = 100.0
    ATR   = 2.0     # 2% of entry
    EQUITY = 50_000.0

    def _calc(self, score: float, equity: float = EQUITY,
              entry: float = ENTRY, atr: float = ATR) -> dict:
        return TradeCalculator.calculate(entry, "BUY", atr, equity, score=score)

    def test_score_below_7_5_uses_1pct_risk(self):
        """score < 7.5 → risk_pct = 1%"""
        result = self._calc(score=7.0)
        assert result is not None
        assert result["risk_pct"] == 0.010

    def test_score_7_5_to_8_uses_1_5pct_risk(self):
        """7.5 <= score < 8.0 → risk_pct = 1.5%"""
        result = self._calc(score=7.5)
        assert result is not None
        assert result["risk_pct"] == 0.015

    def test_score_8_to_8_5_uses_2pct_risk(self):
        """8.0 <= score < 8.5 → risk_pct = 2.0%"""
        result = self._calc(score=8.0)
        assert result is not None
        assert result["risk_pct"] == 0.020

    def test_score_8_5_plus_uses_2_5pct_risk(self):
        """score >= 8.5 → risk_pct = 2.5%"""
        result = self._calc(score=8.5)
        assert result is not None
        assert result["risk_pct"] == 0.025

    def test_position_size_formula_at_2pct(self):
        """
        At 2% risk: shares = floor(equity * 0.02 / risk_per_share).
        stop_dist = 1.5 * ATR = 3.0; risk_per_share = 3.0.
        Expected shares = floor(50_000 * 0.02 / 3.0) = 333.
        """
        result = self._calc(score=8.0)
        # stop_dist = 1.5 * 2.0 = 3.0
        expected_shares = int(self.EQUITY * 0.020 / 3.0)
        assert result["position_size"] == expected_shares

    def test_position_size_formula_at_1_5pct(self):
        """At 1.5% risk: shares = floor(50_000 * 0.015 / 3.0) = 250."""
        result = self._calc(score=7.5)
        expected_shares = int(self.EQUITY * 0.015 / 3.0)
        assert result["position_size"] == expected_shares

    def test_high_atr_rejects_trade(self):
        """ATR > 4% of entry price must return None (too volatile)."""
        high_atr = self.ENTRY * 0.045  # 4.5% — above MAX_ATR_PCT of 4%
        result = self._calc(score=9.0, atr=high_atr)
        assert result is None, "Trade with ATR > MAX_ATR_PCT must be rejected"

    def test_stop_and_targets_correct_for_buy(self):
        """BUY: stop_loss = entry - 1.5*ATR; partial_tp = +6%; full_tp = +12%."""
        result = self._calc(score=8.0)
        expected_stop = round(self.ENTRY - 1.5 * self.ATR, 2)
        expected_partial = round(self.ENTRY * 1.06, 2)
        expected_full = round(self.ENTRY * 1.12, 2)
        assert result["stop_loss"]  == expected_stop
        assert result["partial_tp"] == expected_partial
        assert result["full_tp"]    == expected_full

    def test_rr_is_at_least_min_rr(self):
        """Risk/reward ratio must be >= 2.0 (MIN_RR)."""
        result = self._calc(score=8.0)
        assert result["risk_reward"] >= TradeCalculator.MIN_RR

    def test_sell_direction_levels(self):
        """SELL: stop_loss = entry + 1.5*ATR; partial_tp = -6%; full_tp = -12%."""
        result = TradeCalculator.calculate(self.ENTRY, "SELL", self.ATR,
                                           self.EQUITY, score=8.0)
        assert result is not None
        expected_stop    = round(self.ENTRY + 1.5 * self.ATR, 2)
        expected_partial = round(self.ENTRY * (1 - 0.06), 2)
        expected_full    = round(self.ENTRY * (1 - 0.12), 2)
        assert result["stop_loss"]  == expected_stop
        assert result["partial_tp"] == expected_partial
        assert result["full_tp"]    == expected_full


# ===========================================================================
# 6. EOD SAFETY — daily loss limit halts new entries
# ===========================================================================

class TestEODSafety:
    """
    Verify the daily loss circuit-breaker:
      - daily_halt is set when realized P&L < -5% of starting equity
      - scan_market skips scanning when daily_halt is True
    """

    def _bot_with_daily_state(
        self,
        daily_realized_pnl: float,
        daily_start_equity: float = 50_000.0,
    ) -> SwingTradingBot:
        b = _make_bot_with_sim_broker()
        b.daily_start_equity = daily_start_equity
        b.daily_realized_pnl = daily_realized_pnl
        b.daily_halt = False
        b._today = date.today()
        return b

    def test_daily_halt_set_when_loss_exceeds_5pct(self):
        """
        _close_position must set daily_halt=True when cumulative realized P&L
        drops below -5% of daily_start_equity.
        """
        b = _make_bot_with_sim_broker()
        b.daily_start_equity = 50_000.0
        b.daily_realized_pnl = 0.0
        b.daily_halt = False
        b._today = date.today()

        # A position that produces a loss big enough to exceed -5% in one shot
        pos = _make_position(entry_price=100.0, stop_loss=50.0, position_size=60)
        # exit_price = 50.0 → loss = (100 - 50) * 60 * -1 = -3000 (6% of 50k)
        b.open_positions["AAPL"] = pos

        with patch("swing_trading_bot_v2.notifier") as mock_notifier:
            b._close_position("AAPL", pos, exit_price=50.0, exit_reason="stop_loss")

        assert b.daily_halt is True, "daily_halt must be True after -5% daily loss"

    def test_daily_halt_not_set_on_small_loss(self):
        """A loss below 5% must NOT trigger the halt."""
        b = _make_bot_with_sim_broker()
        b.daily_start_equity = 50_000.0
        b.daily_realized_pnl = 0.0
        b.daily_halt = False
        b._today = date.today()

        pos = _make_position(entry_price=100.0, stop_loss=98.0, position_size=5)
        # loss = (100 - 99) * 5 = $5 → tiny
        b.open_positions["AAPL"] = pos

        with patch("swing_trading_bot_v2.notifier"):
            b._close_position("AAPL", pos, exit_price=99.0, exit_reason="stop_loss")

        assert b.daily_halt is False

    def test_scan_market_skips_when_daily_halt_true(self):
        """
        With daily_halt=True, scan_market must return early without calling
        scan_symbol or placing any broker orders.
        """
        b = _make_bot_with_sim_broker()
        b.daily_halt = True
        b._today = date.today()
        b.daily_start_equity = 50_000.0

        with patch.object(b, "scan_symbol") as mock_scan, \
             patch.object(SwingTradingBot, "_is_valid_trading_time", new=lambda *_: True), \
             patch.object(b, "_check_fills"):
            b.scan_market()

        mock_scan.assert_not_called(), "scan_symbol must not be called when daily_halt is True"

    def test_daily_halt_resets_on_new_day(self):
        """
        scan_market resets daily_halt when _today != date.today() AND the trading
        window is valid.  The date-reset block runs AFTER _is_valid_trading_time(),
        so the window must be open for the reset to occur.
        """
        b = _make_bot_with_sim_broker()
        b.daily_halt = True
        b._today = date.today() - timedelta(days=1)   # yesterday
        b.daily_start_equity = 0.0

        # Simulate a valid trading window; stop early by making max_positions hit
        b.open_positions = {f"X{i}": MagicMock() for i in range(b.max_positions)}

        with patch.object(SwingTradingBot, "_is_valid_trading_time",
                          new=lambda *_: True), \
             patch.object(b, "_check_fills"):
            b.scan_market()

        assert b.daily_halt is False, \
            "daily_halt must be reset to False at the start of a new trading day"
        assert b._today == date.today()

    def test_cumulative_loss_triggers_halt(self):
        """
        Multiple small losses that cumulatively exceed -5% must trigger the halt.
        """
        b = _make_bot_with_sim_broker()
        b.daily_start_equity = 10_000.0
        b.daily_realized_pnl = -400.0   # already -4% accumulated
        b.daily_halt = False
        b._today = date.today()

        # Another -150 loss pushes total to -550 = -5.5%  > threshold
        pos = _make_position(entry_price=100.0, position_size=15)
        b.open_positions["AAPL"] = pos

        with patch("swing_trading_bot_v2.notifier"):
            b._close_position("AAPL", pos, exit_price=90.0, exit_reason="stop_loss")

        assert b.daily_halt is True, \
            "Cumulative losses exceeding -5% must set daily_halt"


# ===========================================================================
# BROKER UNIT TESTS — SimBroker sanity checks
# ===========================================================================

class TestSimBroker:
    """Verify SimBroker behaves correctly as the in-memory test double."""

    def test_place_order_returns_filled_status(self):
        b = bk.SimBroker(starting_equity=10_000.0)
        result = b.place_order("AAPL", 10, "buy")
        assert result["status"] == "filled"
        assert result["filled_qty"] == 10

    def test_place_bracket_order_returns_filled(self):
        b = bk.SimBroker(starting_equity=10_000.0)
        result = b.place_bracket_order("AAPL", 5, "buy", stop_price=95.0, take_profit_price=110.0)
        assert result["status"] == "filled"

    def test_get_account_returns_equity(self):
        b = bk.SimBroker(starting_equity=25_000.0)
        acct = b.get_account()
        assert acct["equity"] == 25_000.0

    def test_orders_recorded(self):
        b = bk.SimBroker(starting_equity=10_000.0)
        b.place_order("MSFT", 3, "buy")
        b.place_order("NVDA", 1, "sell")
        assert len(b.orders) == 2

    def test_cancel_all_clears_orders(self):
        b = bk.SimBroker()
        b.place_order("AAPL", 5, "buy")
        b.cancel_all()
        assert len(b.orders) == 0


# ===========================================================================
# DDOG STRANDED-PUT FIXES — Sweep, sidecar, completeness check, fast-close
# ===========================================================================

class TestWorthlessOptionsSweep:
    """Fix A — close_worthless_options(broker) sweeps deep-down options."""

    def _make_broker(self, positions, submit_records=None):
        broker_mock = MagicMock()
        broker_mock.get_positions = MagicMock(return_value=positions)
        broker_mock.get_open_orders = MagicMock(return_value=[])

        def _submit(occ_symbol, qty, side, order_type, time_in_force, limit_price=None):
            rec = {
                "occ_symbol":    occ_symbol,
                "qty":           qty,
                "side":          side,
                "order_type":    order_type,
                "time_in_force": time_in_force,
                "limit_price":   limit_price,
            }
            if submit_records is not None:
                submit_records.append(rec)
            return {"id": f"order-{occ_symbol}", "status": "accepted"}

        broker_mock.submit_options_order = MagicMock(side_effect=_submit)
        return broker_mock

    def test_sweeps_worthless_long_option(self):
        submits = []
        positions = [{
            "symbol":       "DDOG260918P00070000",
            "qty":          "1",
            "market_value": "0.0",
            "cost_basis":   "71.0",
            "asset_class":  "us_option",
        }]
        broker_mock = self._make_broker(positions, submit_records=submits)
        n = bot_mod.close_worthless_options(broker_mock)
        assert n == 1
        assert len(submits) == 1
        s = submits[0]
        assert s["occ_symbol"] == "DDOG260918P00070000"
        assert s["side"] == "sell"
        assert s["order_type"] == "limit"
        assert s["time_in_force"] == "gtc"
        assert s["limit_price"] == 0.01

    def test_ignores_options_with_value(self):
        # 5% of cost basis is well above the 1% sweep threshold.
        submits = []
        positions = [{
            "symbol":       "DDOG260918P00070000",
            "qty":          "1",
            "market_value": "5.0",
            "cost_basis":   "100.0",
            "asset_class":  "us_option",
        }]
        broker_mock = self._make_broker(positions, submit_records=submits)
        n = bot_mod.close_worthless_options(broker_mock)
        assert n == 0
        assert submits == []

    def test_ignores_short_options(self):
        # Short options going to zero is the WIN scenario for the short.
        submits = []
        positions = [{
            "symbol":       "DDOG260918P00070000",
            "qty":          "-1",
            "market_value": "0.0",
            "cost_basis":   "-71.0",
            "asset_class":  "us_option",
        }]
        broker_mock = self._make_broker(positions, submit_records=submits)
        n = bot_mod.close_worthless_options(broker_mock)
        assert n == 0

    def test_ignores_equities(self):
        submits = []
        positions = [{
            "symbol":       "DDOG",
            "qty":          "70",
            "market_value": "0.0",
            "cost_basis":   "16770.0",
            "asset_class":  "us_equity",
        }]
        broker_mock = self._make_broker(positions, submit_records=submits)
        n = bot_mod.close_worthless_options(broker_mock)
        assert n == 0

    def test_skips_if_live_sell_order_exists(self):
        submits = []
        positions = [{
            "symbol":       "DDOG260918P00070000",
            "qty":          "1",
            "market_value": "0.0",
            "cost_basis":   "71.0",
            "asset_class":  "us_option",
        }]
        broker_mock = self._make_broker(positions, submit_records=submits)
        broker_mock.get_open_orders = MagicMock(return_value=[{
            "symbol": "DDOG260918P00070000", "side": "sell",
        }])
        n = bot_mod.close_worthless_options(broker_mock)
        assert n == 0


class TestActiveHedgesSidecar:
    """Fix B — record_hedge / release_hedge_record manage the sidecar."""

    def test_record_then_release_round_trip(self):
        ok = bot_mod.record_hedge(
            underlying="DDOG",
            occ_symbol="DDOG260918P00070000",
            qty=2,
            reason="concentration_guard",
        )
        assert ok is True
        data = bot_mod._read_active_hedges()
        assert "DDOG" in data
        assert data["DDOG"]["symbol"] == "DDOG260918P00070000"
        assert data["DDOG"]["qty"] == 2

        ok2 = bot_mod.release_hedge_record("DDOG")
        assert ok2 is True
        assert "DDOG" not in bot_mod._read_active_hedges()

    def test_record_same_occ_sums_qty(self):
        bot_mod.record_hedge("DDOG", "DDOG260918P00070000", 1)
        bot_mod.record_hedge("DDOG", "DDOG260918P00070000", 1)
        data = bot_mod._read_active_hedges()
        assert data["DDOG"]["qty"] == 2

    def test_record_different_occ_overwrites(self):
        bot_mod.record_hedge("DDOG", "DDOG260918P00070000", 1)
        bot_mod.record_hedge("DDOG", "DDOG260918P00065000", 3)
        data = bot_mod._read_active_hedges()
        assert data["DDOG"]["symbol"] == "DDOG260918P00065000"
        assert data["DDOG"]["qty"] == 3

    def test_release_missing_underlying_is_idempotent(self):
        assert bot_mod.release_hedge_record("NOPE") is True

    def test_invalid_inputs_rejected(self):
        assert bot_mod.record_hedge("", "DDOG260918P00070000", 1) is False
        assert bot_mod.record_hedge("DDOG", "", 1) is False
        assert bot_mod.record_hedge("DDOG", "DDOG260918P00070000", 0) is False


class TestSignalExitDirectCloseFastPath:
    """Fix D — signal_exit bypasses queue for at/near-zero option positions."""

    def test_direct_closes_option_when_plpc_under_minus_95pct(self):
        submits = []

        def _submit(occ_symbol, qty, side, order_type, time_in_force, limit_price=None):
            submits.append({
                "occ_symbol":  occ_symbol,
                "side":        side,
                "order_type":  order_type,
                "limit_price": limit_price,
            })
            return {"id": "direct-1", "status": "accepted"}

        broker_mock = MagicMock()
        broker_mock.get_positions = MagicMock(return_value=[{
            "symbol":           "DDOG260918P00070000",
            "qty":              "2",
            "unrealized_plpc":  "-1.0",
            "market_value":     "0.0",
            "cost_basis":       "142.0",
        }])
        broker_mock.submit_options_order = MagicMock(side_effect=_submit)

        ok = bot_mod.signal_exit(
            symbol="DDOG260918P00070000",
            reason="HEDGE_RELEASE_DDOG",
            qty=2,
            action="EXIT",
            broker=broker_mock,
        )
        assert ok is True
        # Direct-close path → submit_options_order called, queue NOT written
        assert len(submits) == 1
        assert submits[0]["side"] == "sell"
        assert submits[0]["order_type"] == "limit"
        assert submits[0]["limit_price"] == 0.01
        # Queue file should NOT exist (or be empty) after a direct close.
        path = bot_mod._PENDING_EXITS_PATH
        if os.path.exists(path):
            with open(path) as fh:
                queue = json.load(fh)
            assert queue == [], \
                "Direct-close path must not also write to pending_exits.json"

    def test_falls_back_to_queue_when_option_still_has_value(self):
        broker_mock = MagicMock()
        broker_mock.get_positions = MagicMock(return_value=[{
            "symbol":           "DDOG260918P00070000",
            "qty":              "1",
            "unrealized_plpc":  "-0.30",     # -30%, not worthless
            "market_value":     "70.0",
            "cost_basis":       "100.0",
        }])
        broker_mock.submit_options_order = MagicMock()

        ok = bot_mod.signal_exit(
            symbol="DDOG260918P00070000",
            reason="HEDGE_RELEASE_DDOG",
            qty=1,
            action="EXIT",
            broker=broker_mock,
        )
        assert ok is True
        # Did NOT fast-close — went to queue.
        broker_mock.submit_options_order.assert_not_called()
        with open(bot_mod._PENDING_EXITS_PATH) as fh:
            queue = json.load(fh)
        assert len(queue) == 1
        assert queue[0]["symbol"] == "DDOG260918P00070000"

    def test_equity_position_unchanged_by_fix_d(self):
        # Even with a broker reference and a deeply unrealized loss,
        # equities take the queue path (Fix D is option-only).
        broker_mock = MagicMock()
        broker_mock.get_positions = MagicMock(return_value=[{
            "symbol":          "DDOG",
            "qty":             "70",
            "unrealized_plpc": "-1.0",
        }])
        broker_mock.submit_options_order = MagicMock()

        ok = bot_mod.signal_exit(
            symbol="DDOG",
            reason="SIGNAL_EXIT",
            qty=70,
            action="EXIT",
            broker=broker_mock,
        )
        assert ok is True
        broker_mock.submit_options_order.assert_not_called()
        with open(bot_mod._PENDING_EXITS_PATH) as fh:
            queue = json.load(fh)
        assert queue[0]["symbol"] == "DDOG"


class TestHedgeReleaseCompletenessCheck:
    """Fix C — _verify_hedge_release_complete catches residual sidecar entries."""

    def test_clean_release_returns_true(self):
        b = _make_bot_with_sim_broker()
        # No sidecar entry → clean.
        assert b._verify_hedge_release_complete("DDOG") is True

    def test_residual_entry_triggers_sweep_and_clear(self):
        b = _make_bot_with_sim_broker()
        # Seed an orphan in the sidecar that release somehow missed.
        bot_mod.record_hedge(
            "DDOG", "DDOG260918P00070000", 2, reason="concentration_guard"
        )
        # Broker has a worthless contract to sweep.
        b.broker.get_positions = MagicMock(return_value=[{
            "symbol":       "DDOG260918P00070000",
            "qty":          "2",
            "market_value": "0.0",
            "cost_basis":   "142.0",
            "asset_class":  "us_option",
        }])
        b.broker.get_open_orders = MagicMock(return_value=[])
        b.broker.submit_options_order = MagicMock(return_value={
            "id": "swept-1", "status": "accepted"
        })

        assert b._verify_hedge_release_complete("DDOG") is False
        # Sidecar was cleaned up regardless of sweep outcome.
        assert "DDOG" not in bot_mod._read_active_hedges()
        # Sweep was invoked.
        b.broker.submit_options_order.assert_called()
