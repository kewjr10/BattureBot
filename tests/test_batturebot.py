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
import contextlib
import logging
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
        b._high_water_marks = {}
        b._last_trail_update = {}
        b._position_snapshot = {}
        b._same_day_exits = set()
        # Stamp to today so scan_market's same-day reset branch is a no-op and
        # does not read the real trade_log.jsonl during unit tests.
        b._same_day_exits_date = date.today()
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

    def test_min_score_constant_is_7_80(self):
        assert MIN_SCORE_TREND == 7.80

    def test_macro_source_bonuses_add_up_to_2_5(self):
        """The 5 macro_sentinel sources each add a deterministic +0.5 (max +2.5)
        on top of the technical score, lifting the 11.0 ceiling to 13.5.

        Uses exactly 250 bars so ema200_full == ema200_short (the instability
        cap compares full vs tail(min(bars, 250))), guaranteeing the cap cannot
        fire and mask the bonus delta.
        """
        df = _make_trending_df(n=250)
        base_score, base_dir, base_sigs = bot_mod.SignalScorer.score_trending(df)
        assert base_dir == "BUY"
        assert not any("unstable" in s for s in base_sigs), \
            "EMA200 instability cap fired — would mask the bonus delta"

        # All 5 conditions bullish/supportive -> +2.5
        macro_on = {
            "short_interest":     {"symbols": {"AAPL": {"signal": "ELEVATED_SHORT_PRESSURE"}}},
            "analyst_ratings":    {"symbols": {"AAPL": {"signal": "POSITIVE_REVISION"}}},
            "credit_regime":      {"regime": "RISK_ON", "vix": 14.0, "signals": []},
            "iv_rank":            {"symbols": {"AAPL": {"signal": "NEUTRAL", "iv_rank": 50.0}}},
            "fed_communications": {"net_tone": "DOVISH", "hawkish_hits": 0, "dovish_hits": 4},
        }
        boosted, boosted_dir, _ = bot_mod.SignalScorer.score_trending(
            df, symbol="AAPL", macro_signals=macro_on
        )
        assert boosted_dir == "BUY"
        assert boosted - base_score == pytest.approx(2.5, abs=1e-9)

        # Unsupportive / absent conditions -> no bonus (legacy score preserved).
        macro_off = {
            "short_interest":     {"symbols": {"AAPL": {"signal": "NEUTRAL"}}},
            "analyst_ratings":    {"symbols": {"AAPL": {"signal": "NEGATIVE_REVISION"}}},
            "credit_regime":      {"regime": "RISK_OFF", "vix": 30.0, "signals": ["VIX_ELEVATED"]},
            "iv_rank":            {"symbols": {"AAPL": {"signal": "HIGH_IV", "iv_rank": 90.0}}},
            "fed_communications": {"net_tone": "HAWKISH", "hawkish_hits": 5, "dovish_hits": 0},
        }
        none_boost, _, _ = bot_mod.SignalScorer.score_trending(
            df, symbol="AAPL", macro_signals=macro_off
        )
        assert none_boost == pytest.approx(base_score, abs=1e-9)

        # Bare failure-default blocks must NOT award fail-open bonuses.
        macro_defaults = {
            "credit_regime":      {"regime": "NEUTRAL", "signals": []},          # no "vix" key
            "fed_communications": {"net_tone": "NEUTRAL", "signals": [], "recent_items": []},  # no "hawkish_hits"
        }
        default_boost, _, _ = bot_mod.SignalScorer.score_trending(
            df, symbol="AAPL", macro_signals=macro_defaults
        )
        assert default_boost == pytest.approx(base_score, abs=1e-9)

        # No macro block at all -> identical to legacy call.
        legacy, _, _ = bot_mod.SignalScorer.score_trending(df)
        assert legacy == pytest.approx(base_score, abs=1e-9)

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
            # equity sized so the synthetic ~$177 close clears the concentration
            # entry filter (100-sh lot must be <= 20% of equity) — this test
            # isolates the score-threshold gate, not concentration.
            result = b.scan_symbol("AAPL", equity=250_000.0, spy_bull=True)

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
            # equity sized so the synthetic ~$177 close clears the concentration
            # entry filter — this test isolates the score-threshold gate.
            result = b.scan_symbol("AAPL", equity=250_000.0, spy_bull=True)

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

    def test_update_trailing_stops_skips_option_positions(self):
        """
        OCC option (put/call hedge) positions must be skipped at the top of the
        per-position loop — options have no trailing stops, and fetching equity
        daily bars for an option symbol is wasteful and emits "only 200 bars"
        log noise. Equity positions must still be processed.
        Mirrors the _OCC_PREFIX_RE skip in _portfolio_compliance_scan.
        """
        b = _make_bot_with_sim_broker()
        b.api.get_market_data.return_value = _make_trending_df(n=200)

        opt = {"symbol": "AAPL260619C00250000", "qty": 5, "side": "long",
               "avg_entry_price": 3.50}
        eq = {"symbol": "AAPL", "qty": 10, "side": "long",
              "avg_entry_price": 100.0}

        b._update_trailing_stops([opt, eq], {})

        called_symbols = [c.args[0] for c in b.api.get_market_data.call_args_list]
        assert "AAPL260619C00250000" not in called_symbols, \
            "Option positions must be skipped — no market data fetch for OCC symbols"
        assert "AAPL" in called_symbols, \
            "Equity positions must still be processed by the trailing-stop monitor"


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


class TestBreakEvenArmCushion:
    """Problem-1 regression (DAL 2026-06-11 break_even_stop_fill churn).

    The Rule-1 break-even floor must NOT arm on a sub-percent blip above entry.
    DAL filled @ 77.18 with a healthy 1.5*ATR stop (~73.30); a scale-in tick to
    77.21 (+0.04%) clamped the stop up to break-even and the next tick filled it.
    The floor must only arm once the position banks a real cushion (>=2%).
    """

    def _monitor_ctx(self, *, entry, stop_loss, highest_close, close):
        b = _make_bot_with_sim_broker()
        pos = _make_position(
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_partial=entry * 1.06,
            take_profit_full=entry * 1.12,
            partial_exited=False,
            highest_close=highest_close,
            scale_in_done=True,          # isolate the stop logic from scale-in
            stop_order_id="ord-1234",
        )
        b.open_positions["AAPL"] = pos
        df = _make_trending_df(n=200)
        df.iloc[-1, df.columns.get_loc("close")] = close
        df.iloc[-1, df.columns.get_loc("high")]  = max(close, highest_close)
        df.iloc[-1, df.columns.get_loc("low")]   = close * 0.999
        b.api.get_market_data.return_value = df
        return b, pos

    def test_floor_does_not_arm_on_subpercent_blip(self):
        # DAL-shaped: hwm only +0.04% above entry → stop must stay at ATR level.
        entry = 77.18
        b, pos = self._monitor_ctx(
            entry=entry, stop_loss=73.30, highest_close=77.21, close=77.18,
        )
        with patch.object(b, "_update_stop_order"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False):
            b.monitor_positions()
        # Position must remain open with its wide ATR stop intact — NOT clamped
        # up to ~break-even (which would be ~77.18).
        assert "AAPL" in b.open_positions, "sub-cushion position must not be stopped"
        assert pos.stop_loss < entry * 1.005, \
            f"stop must NOT clamp to break-even on a +0.04% blip; got {pos.stop_loss}"
        assert abs(pos.stop_loss - 73.30) < 0.01, \
            f"stop should remain at the ATR level 73.30; got {pos.stop_loss}"

    def test_floor_arms_after_real_two_percent_cushion(self):
        # Genuine +3% high-water mark → Rule-1 floor still protects (>= entry).
        entry = 100.0
        b, pos = self._monitor_ctx(
            entry=entry, stop_loss=94.0, highest_close=103.0, close=102.5,
        )
        with patch.object(b, "_update_stop_order"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False):
            b.monitor_positions()
        assert pos.stop_loss >= entry, \
            f"after a real >=2% cushion the stop must lock at/above break-even; got {pos.stop_loss}"

    def test_break_even_arm_threshold_is_two_percent(self):
        # All four clamp sites (monitor pre-clamp, monitor trail, compliance OCO,
        # and _apply_trailing_stops) gate the break-even floor on a >= 2% cushion
        # via this shared constant. Lock the threshold so a regression that drops
        # it back to a bare "> entry" (the DAL/LUV churn) fails here.
        assert bot_mod.BREAKEVEN_ARM_PCT == 0.02

    def test_trail_cushion_boolean_matches_constant(self):
        # Mirrors the long-side cushion gate used by _apply_trailing_stops
        # (hwm_price >= entry*(1+ARM)) and monitor_positions: a +0.04% high-water
        # mark must NOT arm; a +2% one must. Guards every site's boolean form.
        entry = 77.18
        arm = bot_mod.BREAKEVEN_ARM_PCT
        blip_hwm = 77.21          # DAL/LUV: +0.04%
        real_hwm = entry * 1.02   # genuine +2%
        assert not (blip_hwm >= entry * (1 + arm)), "sub-percent blip must not arm break-even"
        assert (real_hwm >= entry * (1 + arm)), "a real +2% cushion must arm break-even"

    def test_floor_at_break_even_no_clamp_when_not_armed(self):
        # The shared funnel all four sites call: when was_profitable is False
        # (cushion not met) the proposed ATR stop passes through UNCHANGED.
        atr_stop = 73.30
        out = bot_mod.SwingTradingBot._floor_at_break_even(
            77.18, 120, False, "BUY", atr_stop,
        )
        assert out == atr_stop, f"unarmed floor must not move the stop; got {out}"
        # When armed, it clamps up to break-even (>= entry).
        armed = bot_mod.SwingTradingBot._floor_at_break_even(
            77.18, 120, True, "BUY", atr_stop,
        )
        assert armed >= 77.18, f"armed floor must clamp to >= break-even; got {armed}"


class TestSameDayReentryBlock:
    """Problem-2 regression: a symbol that exited today must not re-enter the
    same calendar day (stop-out → immediate re-entry cycling)."""

    def test_close_position_records_same_day_exit(self):
        b = _make_bot_with_sim_broker()
        b._today = date.today()
        pos = _make_position(entry_price=100.0, stop_loss=98.0, position_size=5)
        b.open_positions["AAPL"] = pos
        with patch("swing_trading_bot_v2.notifier"):
            b._close_position("AAPL", pos, exit_price=99.0, exit_reason="stop_loss")
        assert "AAPL" in b._same_day_exits, \
            "an exited symbol must be added to the same-day re-entry block"

    def test_load_today_exits_prepopulates_block(self, tmp_path):
        log = tmp_path / "trade_log.jsonl"
        today = date.today().isoformat()
        rows = [
            # exit today → blocked
            {"symbol": "DAL", "layer": "SWING", "exit_date": today,
             "exit_reason": "break_even_stop_fill"},
            # entry row today (no exit_reason) → ignored
            {"symbol": "MSFT", "layer": "SWING", "action": "entry",
             "entry_date": today},
            # exit but on a prior day → ignored
            {"symbol": "AAPL", "layer": "SWING", "exit_date": "2026-06-01",
             "exit_reason": "stop_loss"},
            # non-SWING layer → ignored
            {"symbol": "SPXS", "layer": "FUTURES", "exit_date": today,
             "exit_reason": "stop_loss"},
        ]
        log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

        b = _make_bot_with_sim_broker()
        b._same_day_exits = set()
        with patch.object(bot_mod, "_TRADE_LOG_PATH", str(log)):
            b._load_today_exits()
        assert b._same_day_exits == {"DAL"}, \
            f"only today's SWING exits should be blocked; got {b._same_day_exits}"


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


# ===========================================================================
# Break-even stop fill reconciliation (2026-06-04 SPY put orphan root cause)
# ===========================================================================

class TestStopFillReconciliation:
    """``_reconcile_stop_fills``: a broker-side stop fill — especially the
    tight break-even stop that an intrabar wick fills while the daily close
    recovers above it — must settle the internal book via ``_close_position``
    so the hedge-release path fires and no protective option leg is stranded.
    """

    def _bot_with_filled_stop(self, *, stop_loss, position_size,
                              fill_id="stop-leg", stop_order_id="stop-leg",
                              fill_price="100.00", broker_positions=None):
        b = _make_bot_with_sim_broker()
        b.broker = MagicMock()
        pos = _make_position(entry_price=100.0, stop_loss=stop_loss,
                             position_size=position_size,
                             stop_order_id=stop_order_id)
        b.open_positions["AAPL"] = pos
        b.broker.get_filled_orders.return_value = [
            {"id": fill_id, "filled_avg_price": fill_price, "status": "filled"},
        ]
        b.broker.get_positions.return_value = (
            [] if broker_positions is None else broker_positions
        )
        return b

    def test_filled_break_even_stop_closes_book(self):
        # Stop clamped at/above break-even (~100.003 after fees) and broker flat.
        b = self._bot_with_filled_stop(stop_loss=100.02, position_size=10)
        with patch.object(b, "_close_position") as mock_close:
            b._reconcile_stop_fills()
        mock_close.assert_called_once()
        assert mock_close.call_args.args[0] == "AAPL"
        assert mock_close.call_args.args[3] == "break_even_stop_fill"

    def test_ordinary_stop_fill_labeled_distinctly(self):
        # Protective stop well below entry → not a break-even fill.
        b = self._bot_with_filled_stop(stop_loss=95.0, position_size=10,
                                       fill_price="95.00")
        with patch.object(b, "_close_position") as mock_close:
            b._reconcile_stop_fills()
        mock_close.assert_called_once()
        assert mock_close.call_args.args[3] == "stop_fill_reconciled"

    def test_residual_broker_qty_blocks_reconcile(self):
        # Scale-in residual: stop disposed part of the position; broker still
        # holds shares → do NOT flatten the book.
        b = self._bot_with_filled_stop(
            stop_loss=100.02, position_size=20,
            broker_positions=[{"symbol": "AAPL", "qty": "10"}],
        )
        with patch.object(b, "_close_position") as mock_close:
            b._reconcile_stop_fills()
        mock_close.assert_not_called()
        assert "AAPL" in b.open_positions

    def test_unmatched_fill_is_ignored(self):
        b = self._bot_with_filled_stop(stop_loss=100.02, position_size=10,
                                       fill_id="some-other-order",
                                       stop_order_id="stop-leg")
        with patch.object(b, "_close_position") as mock_close:
            b._reconcile_stop_fills()
        mock_close.assert_not_called()
        assert "AAPL" in b.open_positions

    def test_pending_fill_position_not_reconciled(self):
        # A position still awaiting entry confirmation has no real stop to fill.
        b = self._bot_with_filled_stop(stop_loss=100.02, position_size=10)
        b.open_positions["AAPL"].fill_status = "pending_fill"
        with patch.object(b, "_close_position") as mock_close:
            b._reconcile_stop_fills()
        mock_close.assert_not_called()
        assert "AAPL" in b.open_positions


# ===========================================================================
# Concentration entry filter (2026-06-04) — unpriceable index ETFs rejected
# ===========================================================================

class TestConcentrationEntryFilter:
    """Concentration filter tests (C-P-060 / C-030).

    The ENTRY_SKIP now uses a single-share check: only block entries where
    *even one share* costs more than CONCENTRATION_CAP_PCT of equity.  High-
    priced names like EQIX ($1,104/sh) or SPY ($752/sh) on a $100K account
    are now allowed through at appropriately small sizes (sized by the
    downstream notional_cap_shares at line ~2210).  Only truly unpriceable
    entries — where even 1 share exceeds the cap — are rejected up front."""

    # ── Shared unpriceable-at-any-lot decision ──────────────────────────────
    def test_helper_rejects_index_priced_name(self):
        # SPY @ $750, $100K equity: 100 sh = $75,000 > 20% cap ($20,000).
        assert SwingTradingBot._min_lot_exceeds_cap(750.0, 100_000.0) is True

    def test_helper_passes_cheap_stock(self):
        # $15 stock, $100K equity: 100 sh = $1,500 << 20% cap ($20,000).
        assert SwingTradingBot._min_lot_exceeds_cap(15.0, 100_000.0) is False

    def test_helper_boundary_exactly_at_cap_passes(self):
        # 100 sh costing exactly the cap is NOT over it (strict >). At $100K
        # the cap is $20,000 → break-even price is $200/sh.
        assert SwingTradingBot._min_lot_exceeds_cap(200.0, 100_000.0) is False
        assert SwingTradingBot._min_lot_exceeds_cap(200.01, 100_000.0) is True

    def test_helper_nonpositive_inputs_never_block(self):
        assert SwingTradingBot._min_lot_exceeds_cap(0.0, 100_000.0) is False
        assert SwingTradingBot._min_lot_exceeds_cap(750.0, 0.0) is False

    # ── Integration: scan_symbol pre-sizing ENTRY_SKIP ──────────────────────
    @staticmethod
    def _priced_df(last_close: float):
        """A trending df rescaled so its final close == last_close."""
        df = _make_trending_df()
        scale = last_close / float(df["close"].iloc[-1])
        for col in ("open", "high", "low", "close"):
            df[col] = df[col] * scale
        return df

    def _scan(self, symbol, last_close, equity, calc_return=None):
        b = _make_bot_with_sim_broker()
        b.api.get_market_data.return_value = self._priced_df(last_close)
        cm = patch.object(bot_mod.TradeCalculator, "calculate",
                          return_value=calc_return) if calc_return else \
            patch.object(bot_mod.TradeCalculator, "calculate")
        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(9.5, "BUY", ["EMA bullish alignment"])), \
             patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0), \
             patch("execution_score.execution_threshold_bump", return_value=0.0), \
             cm as mock_calc:
            result = b.scan_symbol(symbol, equity=equity, spy_bull=True)
        return result, mock_calc

    def test_scan_symbol_rejects_truly_unpriceable_entry(self):
        # Stock at $25,000/sh on $100K — even 1 share ($25K) exceeds the 20%
        # cap ($20K), so ENTRY_SKIP fires before sizing (calculate never runs).
        result, mock_calc = self._scan("PRICEY", last_close=25_000.0, equity=100_000.0)
        assert result is None
        mock_calc.assert_not_called()

    def test_scan_symbol_allows_spy_priced_entry(self):
        # SPY @ $752 on $100K — 26 shares fits within 20% cap ($19,552).
        # C-P-060: ENTRY_SKIP now uses single-share check, so SPY passes
        # and TradeCalculator.calculate IS called.
        _result, mock_calc = self._scan(
            "SPY", last_close=752.0, equity=100_000.0,
            calc_return={
                "stop_loss": 714.0, "partial_tp": 796.0, "full_tp": 865.0,
                "position_size": 26, "risk_reward": 2.1,
                "stop_dist_pct": 5.0, "risk_pct": 0.02,
            },
        )
        mock_calc.assert_called_once()

    def test_scan_symbol_allows_cheap_stock_past_filter(self):
        # $15 stock on $100K — passes the concentration filter and produces a
        # valid signal.
        result, _ = self._scan(
            "CHEAP", last_close=15.0, equity=100_000.0,
            calc_return={
                "stop_loss": 14.2, "partial_tp": 15.9, "full_tp": 16.8,
                "position_size": 50, "risk_reward": 2.5,
                "stop_dist_pct": 2.5, "risk_pct": 0.015,
            },
        )
        assert result is not None
        assert result.symbol == "CHEAP"


# ===========================================================================
# DOLLAR-BASED MINIMUM LOT (2026-06-10 JPM CONCENTRATION_REJECT autopsy)
# ===========================================================================

class TestDollarMinLot:
    """Fix 1 — un-hedged entries size off a dollar floor, not a 100-share lot.

    JPM (~$310) scored 10.0 yet sat blocked for two days: the fresh-entry
    half-position used the *uncapped* risk size (full_shares // 2 = ~166 sh),
    whose ~$51K notional tripped the >20%-cap hedge path, which then rounded to
    a 100-share lot ($31K) and rejected it as exceeding the cap. The fix sizes
    the un-hedged half off the cap-respecting target and floors it at a dollar
    minimum lot = max(1% equity, $2,000), so JPM enters a small, cap-respecting
    lot and never reaches the hedge/round-lot path.
    """

    # ── _dollar_min_lot_shares helper ───────────────────────────────────────
    def test_dollar_floor_uses_2000_when_one_pct_is_smaller(self):
        # 1% of $93,162 = $932 < $2,000 → floor is $2,000 → 6 sh @ $310.43.
        assert SwingTradingBot._dollar_min_lot_shares(310.43, 93_162.53) == 6

    def test_dollar_floor_uses_one_pct_when_larger(self):
        # 1% of $300,000 = $3,000 > $2,000 → floor is $3,000 → 30 sh @ $100.
        assert SwingTradingBot._dollar_min_lot_shares(100.0, 300_000.0) == 30

    def test_dollar_floor_at_least_one_share(self):
        # A name pricier than the whole floor still gets 1 share, never 0.
        assert SwingTradingBot._dollar_min_lot_shares(5_000.0, 93_162.0) == 1

    def test_dollar_floor_nonpositive_inputs_return_zero(self):
        assert SwingTradingBot._dollar_min_lot_shares(0.0, 93_162.0) == 0
        assert SwingTradingBot._dollar_min_lot_shares(310.0, 0.0) == 0
        assert SwingTradingBot._dollar_min_lot_shares(-1.0, 93_162.0) == 0

    # ── scan_symbol sizing integration ──────────────────────────────────────
    @staticmethod
    def _priced_df(last_close: float):
        df = _make_trending_df()
        scale = last_close / float(df["close"].iloc[-1])
        for col in ("open", "high", "low", "close"):
            df[col] = df[col] * scale
        return df

    def _scan_sized(self, symbol, last_close, equity, full_shares, high_iv):
        """Drive scan_symbol with a fixed risk-size (full_shares) and a known
        high-IV verdict, returning the produced TradeSignal."""
        b = _make_bot_with_sim_broker()
        b.api.get_market_data.return_value = self._priced_df(last_close)
        calc_return = {
            "stop_loss": round(last_close * 0.95, 2),
            "partial_tp": round(last_close * 1.06, 2),
            "full_tp": round(last_close * 1.12, 2),
            "position_size": full_shares,
            "risk_reward": 2.4,
            "stop_dist_pct": 5.0,
            "risk_pct": 0.025,
        }
        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(10.0, "BUY", ["EMA bullish alignment"])), \
             patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"), \
             patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False), \
             patch.object(bot_mod.TradeCalculator, "calculate", return_value=calc_return), \
             patch.object(SwingTradingBot, "_is_high_iv", return_value=high_iv), \
             patch.object(SwingTradingBot, "_get_existing_position_qty",
                          return_value=(0, None)), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0), \
             patch("execution_score.execution_threshold_bump", return_value=0.0):
            return b.scan_symbol(symbol, equity=equity, spy_bull=True)

    def test_jpm_enters_capped_unhedged_lot(self):
        # JPM $310.43 on $93,162.53: uncapped risk size 332 sh, NOT high-IV.
        #   notional_cap_shares = int(0.20*93162.53/310.43) = 60
        #   target_total        = min(332, 60) = 60
        #   initial             = min(60, max(60//2=30, dollar_floor=6)) = 30
        sig = self._scan_sized("JPM", 310.43, 93_162.53, full_shares=332, high_iv=False)
        assert sig is not None, "JPM must no longer be rejected"
        assert sig.position_size == 30
        # Scale-in tops up to the cap-respecting target (60), never past it.
        assert sig.half_shares == 30
        # The initial leg stays under the 20% cap, so it never trips the hedge
        # path that produced the old CONCENTRATION_REJECT.
        assert sig.position_size * sig.entry_price <= 0.20 * 93_162.53

    def test_high_iv_name_keeps_uncapped_half_for_round_lot_path(self):
        # A high-IV name is unchanged: initial = full_shares // 2, so the
        # entry-loop round-lot guard still does the 100-share quantization.
        sig = self._scan_sized("NVDA", 140.0, 93_162.53, full_shares=200, high_iv=True)
        assert sig is not None
        assert sig.position_size == 100
        assert sig.half_shares == 100

    def test_dollar_floor_binds_on_small_account(self):
        # equity $16,000, $300 name (values chosen off integer boundaries so the
        # _priced_df sub-cent drift can't flip an int()):
        #   notional_cap_shares = int(0.20*16000/300) = int(10.67) = 10
        #   target_total        = min(50, 10) = 10, half_of_target = 5
        #   dollar_floor        = max(160, 2000)/300 = int(6.67) = 6  → floor wins
        #   initial             = min(10, max(5, 6)) = 6
        sig = self._scan_sized("PRICEY", 300.0, 16_000.0, full_shares=50, high_iv=False)
        assert sig is not None
        assert sig.position_size == 6      # dollar floor (6) lifted it above the half (5)
        assert sig.half_shares == 4        # tops up to the cap target (10)


# ===========================================================================
# SURFACE CONCENTRATION_REJECT ALERTS (2026-06-10)
# ===========================================================================

class TestEntryBlockedConcentrationAlert:
    """Fix 2 — a CONCENTRATION_REJECT on a signal scored >= the entry threshold
    is broadcast to alerts.log (tag ENTRY_BLOCKED_CONCENTRATION) so Dispatch
    sees it immediately rather than discovering it days later."""

    def setup_method(self):
        bot_mod.notifier.send_alert.reset_mock()

    def test_alert_fires_for_high_score_block(self):
        bot_mod._alert_entry_blocked_concentration(
            "HIIV", 9.4, "CONCENTRATION_REJECT: HIIV minimum lot exceeds cap.",
            MIN_SCORE_TREND,
        )
        bot_mod.notifier.send_alert.assert_called_once()
        args, _kwargs = bot_mod.notifier.send_alert.call_args
        msg, level = args[0], args[1]
        assert "ENTRY_BLOCKED_CONCENTRATION" in msg
        assert "HIIV" in msg
        assert "score=9.4" in msg
        assert "CONCENTRATION_REJECT" in msg  # reason carried through
        assert level == "WARNING"

    def test_no_alert_below_threshold(self):
        bot_mod._alert_entry_blocked_concentration(
            "LOWS", 6.0, "CONCENTRATION_REJECT: LOWS minimum lot exceeds cap.",
            MIN_SCORE_TREND,
        )
        bot_mod.notifier.send_alert.assert_not_called()

    def test_alert_at_exact_threshold_fires(self):
        bot_mod._alert_entry_blocked_concentration(
            "EDGE", MIN_SCORE_TREND, "reason", MIN_SCORE_TREND,
        )
        bot_mod.notifier.send_alert.assert_called_once()

    def test_alert_never_raises(self):
        # A notifier blow-up must never propagate into the trade loop.
        with patch.object(bot_mod.notifier, "send_alert",
                          side_effect=RuntimeError("slack down")):
            bot_mod._alert_entry_blocked_concentration(
                "BOOM", 10.0, "reason", MIN_SCORE_TREND,
            )  # must not raise


# ===========================================================================
# CONCENTRATION_EXEMPT — one-time position-instance bypass (2026-06-10)
# ===========================================================================

class TestConcentrationExempt:
    """A held position whose symbol is in data/concentration_exempt_positions.json
    bypasses the CONCENTRATION_REJECT guard for the life of that instance, then
    the flag is cleared when the position exits. No config/ticker-level rule."""

    def _set_store(self, tmp_path, mapping):
        f = str(tmp_path / "concentration_exempt_positions.json")
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(mapping, fh)
        return f

    def test_present_symbol_is_exempt(self, tmp_path):
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": True}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            assert bot_mod._position_concentration_exempt("XOVR") is True

    def test_membership_is_case_insensitive(self, tmp_path):
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": True}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            assert bot_mod._position_concentration_exempt("xovr") is True

    def test_absent_symbol_not_exempt(self, tmp_path):
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": True}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            assert bot_mod._position_concentration_exempt("AAPL") is False

    def test_explicit_false_is_not_exempt(self, tmp_path):
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": False}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            assert bot_mod._position_concentration_exempt("XOVR") is False

    def test_missing_file_exempts_nobody(self, tmp_path):
        missing = str(tmp_path / "does_not_exist.json")
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", missing):
            assert bot_mod._position_concentration_exempt("XOVR") is False

    def test_empty_symbol_is_safe(self, tmp_path):
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": True}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            assert bot_mod._position_concentration_exempt("") is False

    def test_revoke_removes_flag_so_future_entries_are_normal(self, tmp_path):
        # The flag exits with the position: after revoke, the symbol is no longer
        # exempt, so a future entry follows normal concentration rules.
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": True},
                                       "KEEP": {"concentration_exempt": True}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            assert bot_mod._position_concentration_exempt("XOVR") is True
            bot_mod._revoke_concentration_exempt("XOVR")
            assert bot_mod._position_concentration_exempt("XOVR") is False
            # other instances are untouched
            assert bot_mod._position_concentration_exempt("KEEP") is True

    def test_revoke_missing_symbol_is_noop(self, tmp_path):
        f = self._set_store(tmp_path, {"XOVR": {"concentration_exempt": True}})
        with patch.object(bot_mod, "_CONCENTRATION_EXEMPT_FILE", f):
            bot_mod._revoke_concentration_exempt("NOPE")  # must not raise
            assert bot_mod._position_concentration_exempt("XOVR") is True

    def test_position_dataclass_carries_the_flag(self):
        # The in-memory open_positions entry carries the flag per the design.
        pos = bot_mod.Position(
            symbol="XOVR", action="BUY", entry_price=20.0, stop_loss=18.75,
            take_profit_partial=21.2, take_profit_full=22.4, position_size=100,
            concentration_exempt=True,
        )
        assert pos.concentration_exempt is True
        # default is False (un-exempt) when not set
        assert bot_mod.Position(
            symbol="AAPL", action="BUY", entry_price=200.0, stop_loss=190.0,
            take_profit_partial=212.0, take_profit_full=224.0, position_size=10,
        ).concentration_exempt is False


# ===========================================================================
# BUG 1 — Conviction / threshold_tie exit fully removed
# ===========================================================================

class TestNoConvictionExit:
    """Bug 1 — the live bot must exit ONLY on STOP/TARGET/DEADMONEY/TIME,
    matching the backtester (Sharpe 2.99). The threshold_tie and
    signal-below-threshold conviction-state band exits are fully removed."""

    def test_conviction_band_helper_removed(self):
        # The conviction-state band function and its signal-exit consumer are gone.
        assert not hasattr(bot_mod, "_live_conviction_state")
        assert not hasattr(bot_mod.SwingTradingBot, "_market_close_for_signal_exit")

    def test_no_conviction_exit_artifacts_in_trail_loop(self):
        import inspect
        src = inspect.getsource(bot_mod.SwingTradingBot._update_trailing_stops)
        assert "threshold_tie" not in src
        assert "signal_below_threshold" not in src
        assert "EXITING" not in src

    def test_subthreshold_live_score_does_not_exit(self):
        """A live re-score far below the entry threshold must NOT flatten the
        position. Pre-fix this fired a market exit; post-fix only the four
        backtester exits (handled in monitor_positions) can close a trade."""
        b = _make_bot_with_sim_broker()
        b.broker = MagicMock()
        b.api = MagicMock()
        b.api.get_market_data.return_value = _make_trending_df()
        b._high_water_marks = {}
        b._last_trail_update = {}
        b._position_snapshot = {}
        b._cycle_macro_biases = {}

        pos = _make_position(symbol="AAPL", action="BUY", entry_price=100.0,
                             stop_loss=95.0, position_size=100, stop_order_id="")
        b.open_positions = {"AAPL": pos}
        positions = [{"symbol": "AAPL", "qty": "100", "side": "long",
                      "avg_entry_price": "100.0"}]

        with patch.object(bot_mod.SignalScorer, "score_trending",
                          return_value=(2.0, "BUY", [])), \
             patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0), \
             patch("execution_score.execution_threshold_bump", return_value=0.0):
            b._update_trailing_stops(positions, {})

        # No market exit order placed; position still held.
        b.broker.place_order.assert_not_called()
        assert "AAPL" in b.open_positions


# ===========================================================================
# CHURN BREAKER — cap rapid re-entries so any spurious-exit source (stale
# in-memory code, a duplicate process, or a future regression) cannot
# generate unbounded enter/flatten round-trips on one symbol.
# ===========================================================================

class TestChurnBreaker:
    """A per-symbol entry-rate circuit-breaker. After CHURN_MAX_ENTRIES
    entries within CHURN_WINDOW_SEC, further entries on that symbol are
    suppressed. The breaker is read-only on the order side: it only blocks
    NEW entries; it never places or cancels broker orders."""

    def test_breaker_trips_after_max_entries_in_window(self):
        b = _make_bot_with_sim_broker()
        b._entry_history = {}
        t0 = 1_000_000.0
        # Up to the cap, the breaker stays clear and we keep recording.
        for i in range(bot_mod.CHURN_MAX_ENTRIES):
            assert b._churn_breaker_tripped("AAPL", now=t0 + i) is False
            b._record_entry("AAPL", now=t0 + i)
        # Cap reached within the window → the next entry attempt is blocked.
        assert b._churn_breaker_tripped(
            "AAPL", now=t0 + bot_mod.CHURN_MAX_ENTRIES
        ) is True

    def test_breaker_self_heals_after_window(self):
        b = _make_bot_with_sim_broker()
        b._entry_history = {}
        t0 = 1_000_000.0
        for i in range(bot_mod.CHURN_MAX_ENTRIES):
            b._record_entry("AAPL", now=t0 + i)
        assert b._churn_breaker_tripped(
            "AAPL", now=t0 + bot_mod.CHURN_MAX_ENTRIES
        ) is True
        # All prior entries age out of the rolling window → breaker clears.
        later = t0 + bot_mod.CHURN_WINDOW_SEC + 10
        assert b._churn_breaker_tripped("AAPL", now=later) is False

    def test_breaker_is_per_symbol(self):
        b = _make_bot_with_sim_broker()
        b._entry_history = {}
        t0 = 1_000_000.0
        for i in range(bot_mod.CHURN_MAX_ENTRIES + 2):
            b._record_entry("AAPL", now=t0 + i)
        assert b._churn_breaker_tripped("AAPL", now=t0 + 10) is True
        # A different symbol with no entry history is unaffected.
        assert b._churn_breaker_tripped("MSFT", now=t0 + 10) is False

    def test_methods_safe_without_explicit_init(self):
        # Built via __new__ without _entry_history — must not raise.
        b = _make_bot_with_sim_broker()
        if hasattr(b, "_entry_history"):
            del b._entry_history
        assert b._churn_breaker_tripped("AAPL", now=1.0) is False
        b._record_entry("AAPL", now=1.0)
        assert b._entry_history.get("AAPL") == [1.0]


# ===========================================================================
# COMPLIANCE SCAN — must not try to place equity-style stop/TP OCO orders on
# option (OCC-symbol) positions. Alpaca rejects those with a 422
# ("complex orders not supported for options trading") every cycle.
# ===========================================================================

class TestComplianceSkipsOptions:
    def test_compliance_scan_does_not_oco_option_position(self):
        b = _make_bot_with_sim_broker()
        b.broker = MagicMock()
        b.api = MagicMock()
        b.api.get_market_data.return_value = _make_trending_df()
        b.open_positions = {}
        b._high_water_marks = {}
        b._last_trail_update = {}
        {}
        b._cycle_macro_biases = {}

        occ = 'AAPL260717P00295000'
        b.broker.get_positions.return_value = [
            {'symbol': occ, 'qty': '1', 'side': 'long', 'avg_entry_price': '3.20'}
        ]
        b.broker.get_open_orders.return_value = []
        b.broker.get_account.return_value = {'equity': 100000.0}

        with patch.object(SwingTradingBot, '_update_trailing_stops', new=lambda *args, **kw: None):
            b._portfolio_compliance_scan()

        for c in b.broker.submit_oco_order.call_args_list:
            sym = c.kwargs.get('symbol') or (c.args[0] if c.args else None)
            assert sym != occ, f'compliance scan placed OCO on option {occ}'

        for c in b.api.get_market_data.call_args_list:
            sym = c.args[0] if c.args else c.kwargs.get('symbol')
            assert sym != occ, f'compliance scan fetched market data for option {occ}'


# ===========================================================================
# BLEED_STOP 2026-06-15 — compliance re-OCO take-profit must use the FULL_TARGET
# (12%) target, NOT a 2R target off the (often tight) stop distance. The prior
# `entry + 2.0*stop_dist` compressed every re-OCO'd winner: GS @1081.50 w/ stop
# 1031.11 → tp 1182.28 instead of the correct 1211.28 (= entry × 1.12).
# ===========================================================================

class TestComplianceTakeProfitTarget:
    def test_compliance_oco_tp_uses_full_target_not_2r(self):
        b = _make_bot_with_sim_broker()
        b.broker = MagicMock()
        b.api = MagicMock()
        b.api.get_market_data.return_value = _make_trending_df()
        b.open_positions = {}            # no tracked pos → Rule-1 clamp skipped
        b._high_water_marks = {}
        b._last_trail_update = {}
        b._cycle_macro_biases = {}

        entry = 100.0
        b.broker.get_positions.return_value = [
            {'symbol': 'AAPL', 'qty': '10', 'side': 'long', 'avg_entry_price': str(entry)}
        ]
        b.broker.get_open_orders.return_value = []          # no resting stop/TP → recompute
        b.broker.get_account.return_value = {'equity': 100000.0}
        b.broker.submit_oco_order.return_value = {
            'limit_id': 'L1', 'stop_leg_id': 'S1',
        }

        with patch.object(SwingTradingBot, '_update_trailing_stops', new=lambda *a, **k: None):
            b._portfolio_compliance_scan()

        calls = [c for c in b.broker.submit_oco_order.call_args_list
                 if (c.kwargs.get('symbol') or (c.args[0] if c.args else None)) == 'AAPL']
        assert calls, 'compliance scan did not place an OCO for the unprotected long'
        tp = calls[0].kwargs.get('limit_price')
        stop = calls[0].kwargs.get('stop_price')
        expected_tp = round(entry * (1 + bot_mod.FULL_TARGET), 2)
        assert tp == expected_tp, f'TP {tp} != FULL_TARGET tp {expected_tp}'
        # Guard against regression to the 2R formula (entry + 2*stop_dist).
        two_r_tp = round(entry + 2.0 * abs(entry - stop), 2)
        assert tp != two_r_tp or abs(entry - stop) == entry * bot_mod.FULL_TARGET / 2.0, (
            f'TP looks like the buggy 2R target ({two_r_tp})'
        )


# ===========================================================================
# BLEED_STOP 2026-06-15 — FUTURES layer entry kill-switch must stay OFF until
# the layer is re-validated (live: 0% win rate / -$127 expectancy). This guard
# fails loudly if someone flips it back on without updating the test.
# ===========================================================================

class TestFuturesLayerDisabled:
    def test_futures_entries_disabled_flag(self):
        assert bot_mod.FUTURES_LAYER_ENABLED is False, (
            'FUTURES_LAYER_ENABLED was re-enabled — re-validate the layer '
            '(backtest OOS Sharpe contribution) before flipping this on.'
        )


# ===========================================================================
# KAIZEN-016 -- Opus combined escalation (trade_decider._escalate_combined)
# ===========================================================================

class TestEscalateCandidatesBatch:
    """Tests for the single-combined-call escalation path in ClaudeDecider.

    2+ eligible high-conviction candidates are reviewed in ONE Opus call
    (_escalate_combined -> _call_claude), not N per-candidate requests. Strategy:
    patch _call_claude (or mock messages.create) and verify routing, per-symbol
    merge, missing-verdict preservation, and sync fallback on error.
    All tests bypass real API calls (no ANTHROPIC_API_KEY required).
    """

    _SIGNAL_BLOCK = {
        "watchlist": ["NVDA", "AMAT"],
        "aviation_anomalies": [],
        "maritime_anomalies": [],
        "news_sentiment": {},
    }

    _C_LOW = {
        "symbol": "SPY", "action": "BUY", "confidence": "MEDIUM",
        "macro_conviction": 7.0, "confluence_score": 7.0,
    }
    _C_HIGH_A = {
        "symbol": "NVDA", "action": "BUY", "confidence": "HIGH",
        "macro_conviction": 9.5, "confluence_score": 9.5,
    }
    _C_HIGH_B = {
        "symbol": "AMAT", "action": "BUY", "confidence": "HIGH",
        "macro_conviction": 9.3, "confluence_score": 9.3,
    }

    @pytest.fixture(autouse=True)
    def _force_full_mode(self):
        """Escalation is a no-op under the default "disabled" CLAUDE_INVOCATION_MODE.
        These tests exercise the escalation path itself, so force "full" (which
        arms escalation at the 9.2 threshold the 9.3-9.5 fixtures below rely on)
        and restore the prior mode afterwards.
        """
        _prev = td.CLAUDE_INVOCATION_MODE
        td.CLAUDE_INVOCATION_MODE = "full"
        try:
            yield
        finally:
            td.CLAUDE_INVOCATION_MODE = _prev

    def _make_decider(self):
        decider = td.ClaudeDecider.__new__(td.ClaudeDecider)
        decider.halt_trading = False
        decider._client = MagicMock()
        return decider

    # -----------------------------------------------------------------------
    # Routing: 0 / 1 / 2+ eligible
    # -----------------------------------------------------------------------

    def test_no_eligible_candidates_returns_unchanged(self):
        """Zero candidates above threshold -- list returned as-is, no API touch."""
        decider = self._make_decider()
        candidates = [dict(self._C_LOW)]
        result = decider.escalate_candidates(self._SIGNAL_BLOCK, candidates)
        assert result == candidates
        decider._client.messages.batches.create.assert_not_called()

    def test_single_eligible_uses_sync_not_batch(self):
        """Exactly one eligible candidate -- sync path, batch API not called."""
        decider = self._make_decider()
        revised = dict(self._C_HIGH_A, opus_reviewed=True)
        with patch.object(decider, 'decide_high_conviction', return_value=revised) as mock_dhc:
            result = decider.escalate_candidates(
                self._SIGNAL_BLOCK, [dict(self._C_LOW), dict(self._C_HIGH_A)]
            )
        mock_dhc.assert_called_once()
        decider._client.messages.batches.create.assert_not_called()
        assert result[1].get('opus_reviewed') is True

    def test_two_eligible_uses_one_combined_call(self):
        """Two eligible candidates are reviewed in ONE _call_claude call, not N."""
        decider = self._make_decider()
        combined = (
            '{"reviews":['
            '{"symbol":"NVDA","action":"BUY","confidence":"HIGH","macro_conviction":9.6,"rationale":"r","primary_risk":"r"},'
            '{"symbol":"AMAT","action":"BUY","confidence":"MEDIUM","macro_conviction":9.1,"rationale":"r","primary_risk":"r"}'
            ']}'
        )
        with patch.object(decider, '_call_claude', return_value=combined) as mock_call:
            candidates = [dict(self._C_HIGH_A), dict(self._C_HIGH_B)]
            result = decider.escalate_candidates(self._SIGNAL_BLOCK, candidates)

        # ONE Claude call for both candidates -- not one per candidate.
        mock_call.assert_called_once()
        user_msg = mock_call.call_args.args[0]
        assert 'NVDA' in user_msg and 'AMAT' in user_msg
        # No Message Batch API used.
        decider._client.messages.batches.create.assert_not_called()

        assert result[0].get('macro_conviction') == 9.6
        assert result[1].get('confidence') == 'MEDIUM'
        assert result[0].get('opus_reviewed') is True
        assert result[1].get('opus_reviewed') is True

    def test_empty_combined_response_falls_back_to_sync(self):
        """An empty combined response falls back to per-candidate sync escalation."""
        decider = self._make_decider()
        revised_a = dict(self._C_HIGH_A, opus_reviewed=True, macro_conviction=9.7)
        revised_b = dict(self._C_HIGH_B, opus_reviewed=True, macro_conviction=9.4)
        with patch.object(decider, '_call_claude', return_value=''), \
             patch.object(decider, 'decide_high_conviction',
                          side_effect=[revised_a, revised_b]) as mock_dhc:
            result = decider.escalate_candidates(
                self._SIGNAL_BLOCK, [dict(self._C_HIGH_A), dict(self._C_HIGH_B)]
            )

        assert mock_dhc.call_count == 2
        assert result[0].get('macro_conviction') == 9.7
        assert result[1].get('macro_conviction') == 9.4

    def test_combined_api_error_falls_back_to_sync(self):
        """API error on the combined call falls back to sync without crashing."""
        decider = self._make_decider()
        revised_a = dict(self._C_HIGH_A, opus_reviewed=True)
        revised_b = dict(self._C_HIGH_B, opus_reviewed=True)
        with patch.object(decider, '_call_claude', side_effect=RuntimeError('API down')), \
             patch.object(decider, 'decide_high_conviction',
                          side_effect=[revised_a, revised_b]) as mock_dhc:
            result = decider.escalate_candidates(
                self._SIGNAL_BLOCK, [dict(self._C_HIGH_A), dict(self._C_HIGH_B)]
            )

        assert mock_dhc.call_count == 2
        assert all(r.get('opus_reviewed') for r in result)

    def test_missing_verdict_keeps_first_pass(self):
        """A candidate absent from the combined 'reviews' array is left untouched."""
        decider = self._make_decider()
        # Combined response returns a verdict for AMAT only (NVDA missing).
        combined = (
            '{"reviews":['
            '{"symbol":"AMAT","action":"BUY","confidence":"HIGH","macro_conviction":9.4,"rationale":"r","primary_risk":"r"}'
            ']}'
        )
        orig_nvda = dict(self._C_HIGH_A)
        with patch.object(decider, '_call_claude', return_value=combined):
            result = decider.escalate_candidates(
                self._SIGNAL_BLOCK, [orig_nvda, dict(self._C_HIGH_B)]
            )

        # NVDA: no verdict in response -- first-pass preserved exactly
        assert result[0].get('opus_reviewed') is None
        assert result[0]['macro_conviction'] == orig_nvda['macro_conviction']
        # AMAT: present -- merged
        assert result[1].get('opus_reviewed') is True
        assert result[1]['macro_conviction'] == 9.4

    def test_pass_through_candidates_unaffected(self):
        """Low-score candidates are never touched by the escalation path."""
        decider = self._make_decider()
        combined = (
            '{"reviews":['
            '{"symbol":"NVDA","action":"BUY","confidence":"HIGH","macro_conviction":9.6,"rationale":"r","primary_risk":"r"},'
            '{"symbol":"AMAT","action":"BUY","confidence":"MEDIUM","macro_conviction":9.1,"rationale":"r","primary_risk":"r"}'
            ']}'
        )
        # candidates: [NVDA(eligible), SPY(pass-through), AMAT(eligible)]
        candidates = [dict(self._C_HIGH_A), dict(self._C_LOW), dict(self._C_HIGH_B)]
        with patch.object(decider, '_call_claude', return_value=combined):
            result = decider.escalate_candidates(self._SIGNAL_BLOCK, candidates)

        # Pass-through candidate (index 1) must be completely unchanged
        assert result[1] == self._C_LOW
        assert 'opus_reviewed' not in result[1]
        # Eligible candidates (0, 2) merged
        assert result[0].get('opus_reviewed') is True
        assert result[2].get('opus_reviewed') is True

    def test_combined_request_uses_cached_system_and_prefill(self):
        """The single combined call carries the cached system prompt + '{' prefill."""
        decider = self._make_decider()
        resp = MagicMock()
        resp.content = [MagicMock(text='"reviews":[]}')]
        usage = MagicMock()
        usage.cache_read_input_tokens = 0
        usage.cache_creation_input_tokens = 10
        usage.input_tokens = 5
        usage.output_tokens = 3
        resp.usage = usage
        decider._client.messages.create.return_value = resp

        decider.escalate_candidates(
            self._SIGNAL_BLOCK, [dict(self._C_HIGH_A), dict(self._C_HIGH_B)]
        )

        # Exactly ONE underlying API call for both candidates.
        decider._client.messages.create.assert_called_once()
        kw = decider._client.messages.create.call_args.kwargs
        # System prompt present with cache_control
        assert kw['system'][0]['type'] == 'text'
        assert kw['system'][0]['cache_control']['type'] == 'ephemeral'
        # Opus path includes the assistant prefill '{'
        assert kw['messages'][-1]['role'] == 'assistant'
        assert kw['messages'][-1]['content'] == '{'
        # Routed to the high-conviction (Opus) model
        assert kw['model'] == td.ClaudeDecider.MODEL_HIGH_CONVICTION


# ---------------------------------------------------------------------------
# HEDGE TENOR SELECTION (HIGH IV -> 60-90 DTE protective put)
# ---------------------------------------------------------------------------
class TestHedgeTenorSelection:
    """Hedge-tenor selection (XOVR/AAPL lesson, 2026-06-09).

    NORMAL-IV positions keep the nearest-monthly (~30 DTE) protective put.
    HIGH-IV positions (30-day realized vol > 60% annualized OR IV rank > 75)
    must use a 60-90 DTE put so theta on a high-IV name does not burn out
    when the stock trends away from the strike.

    The expiry-window math is a pure (static) helper so it can be tested
    without a broker, mirroring TestConcentrationEntryFilter."""

    _TODAY = date(2026, 6, 9)  # a Tuesday; deterministic anchor

    # ── third-Friday helper ─────────────────────────────────────────────────
    def test_third_friday_on_or_after_returns_a_friday(self):
        tf = SwingTradingBot._third_friday_on_or_after(date(2026, 6, 9))
        assert tf.weekday() == 4                      # Friday
        assert tf == date(2026, 6, 19)                # June 2026 third Friday

    def test_third_friday_rolls_to_next_month_when_past(self):
        # June third Friday is the 19th; asking on the 20th rolls to July.
        tf = SwingTradingBot._third_friday_on_or_after(date(2026, 6, 20))
        assert tf == date(2026, 7, 17)

    # ── NORMAL-IV window (unchanged behavior) ────────────────────────────────
    def test_normal_iv_window_is_near_month(self):
        target, lo, hi = SwingTradingBot._hedge_expiry_window(self._TODAY, False)
        # ~30 DTE third Friday (July 17, 2026 == 38 DTE) with the historical
        # [-14d, +21d] search window.
        assert target == "2026-07-17"
        assert lo == "2026-07-03"
        assert hi == "2026-08-07"

    # ── HIGH-IV window (60-90 DTE) ───────────────────────────────────────────
    def test_high_iv_window_is_60_to_90_dte(self):
        target, lo, hi = SwingTradingBot._hedge_expiry_window(self._TODAY, True)
        # Search window clamped to [today+60, today+90].
        assert lo == "2026-08-08"
        assert hi == "2026-09-07"
        # Target expiry is the monthly third Friday inside [60, 90] DTE,
        # closest to 75 DTE: Aug 21, 2026 == 73 DTE.
        assert target == "2026-08-21"
        target_dte = (date.fromisoformat(target) - self._TODAY).days
        assert 60 <= target_dte <= 90

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "REAL SOURCE BUG in swing_trading_bot_v2.py _hedge_expiry_window "
            "(~lines 3312-3329). When the [anchor+60, anchor+90] DTE window "
            "straddles two months but contains NEITHER month's standard "
            "third-Friday expiry, _third_friday_on_or_after(lo) returns the "
            "NEXT month's third Friday, which is past `hi`; the while-loop "
            "(`candidate <= hi`) never executes and that out-of-band date is "
            "returned. The docstring's invariant ('The 30-day window always "
            "contains at least one standard monthly expiry') is false. "
            "16 anchor dates/yr overshoot to 91-94 DTE (e.g. 2026-03-17 -> "
            "94 DTE). Needs coordinator sign-off (order-path/strategy file) "
            "to fix in source; do not edit source here. Remove this xfail "
            "once the source clamps to the nearest in-window expiry."
        ),
    )
    def test_high_iv_target_always_within_60_90_across_anchors(self):
        # Property check across a year of anchor dates: the high-IV target
        # expiry never lands outside [60, 90] DTE.
        d = date(2026, 1, 1)
        for _ in range(366):
            target, lo, hi = SwingTradingBot._hedge_expiry_window(d, True)
            dte = (date.fromisoformat(target) - d).days
            assert 60 <= dte <= 90, f"anchor {d} -> target {target} ({dte} DTE)"
            d += timedelta(days=1)

    # ── high-IV classifier ───────────────────────────────────────────────────
    def test_is_high_iv_true_on_high_realized_vol(self):
        b = SwingTradingBot.__new__(SwingTradingBot)
        with patch.object(SwingTradingBot, "_realized_vol_30d", return_value=0.72):
            assert b._is_high_iv("XOVR") is True

    def test_is_high_iv_true_on_high_iv_rank(self):
        b = SwingTradingBot.__new__(SwingTradingBot)
        fake_broker = MagicMock()
        fake_broker.get_iv_rank.return_value = 88.0
        b._iv_broker = fake_broker
        with patch.object(SwingTradingBot, "_realized_vol_30d", return_value=0.30):
            assert b._is_high_iv("AAPL") is True

    def test_is_high_iv_false_on_normal_inputs(self):
        b = SwingTradingBot.__new__(SwingTradingBot)
        fake_broker = MagicMock()
        fake_broker.get_iv_rank.return_value = 50.0
        b._iv_broker = fake_broker
        with patch.object(SwingTradingBot, "_realized_vol_30d", return_value=0.30):
            assert b._is_high_iv("KO") is False

    def test_is_high_iv_defaults_high_on_data_failure(self):
        # Realized-vol None + IV-rank lookup raising -> treat as HIGH IV
        # (conservative: data unavailable means assume hedge required,
        # not assume safe.  A network failure must never silently skip a hedge.)
        b = SwingTradingBot.__new__(SwingTradingBot)
        fake_broker = MagicMock()
        fake_broker.get_iv_rank.side_effect = RuntimeError("yf down")
        b._iv_broker = fake_broker
        with patch.object(SwingTradingBot, "_realized_vol_30d", return_value=None):
            assert b._is_high_iv("ZZZZ") is True


class TestMacroGateDecision:
    """The macro entry gate (_macro_gate_decision) must be SYMMETRIC and must
    NOT silently block symbols the macro layer has never evaluated.

    Regression context: JPM was shorted into a bullish tape. The gate already
    blocks both directions for *tagged* symbols; the real gap was that an
    *untagged* symbol entered against the tape with no record and no warning.
    """

    # --- Symmetric veto: contradiction blocks the entry, BOTH directions ----
    def test_bearish_bias_vetoes_long(self):
        assert bot_mod._macro_gate_decision("BUY", "bearish") == "veto"

    def test_bullish_bias_vetoes_short(self):
        # The JPM case: a SHORT (SELL) into a BULLISH tape must be vetoed.
        assert bot_mod._macro_gate_decision("SELL", "bullish") == "veto"

    # --- Confirmation: agreement awards the +0.5 bonus, BOTH directions -----
    def test_bearish_bias_confirms_short(self):
        assert bot_mod._macro_gate_decision("SELL", "bearish") == "confirm"

    def test_bullish_bias_confirms_long(self):
        assert bot_mod._macro_gate_decision("BUY", "bullish") == "confirm"

    # --- Untagged: NEUTRAL (allow), never a veto ----------------------------
    def test_untagged_long_is_neutral(self):
        assert bot_mod._macro_gate_decision("BUY", None) == "untagged"

    def test_untagged_short_is_neutral(self):
        assert bot_mod._macro_gate_decision("SELL", None) == "untagged"

    def test_empty_string_bias_is_neutral(self):
        assert bot_mod._macro_gate_decision("BUY", "") == "untagged"

    def test_unrecognised_bias_fails_safe_to_neutral(self):
        # A garbage bias literal must not silently veto or confirm.
        assert bot_mod._macro_gate_decision("BUY", "sideways") == "untagged"


class TestScanSymbolMacroGate:
    """End-to-end check that scan_symbol honours the gate: untagged symbols are
    allowed through with a WARNING (not vetoed); bullish-tape shorts are vetoed.

    We assert on the gate's log + early-return behaviour rather than on a fully
    materialised TradeSignal: a non-vetoed candidate can still return None for
    unrelated downstream reasons (sizing, hedge, price floor), so 'not vetoed'
    is proven by the WARNING firing and no veto log, not by sig is not None.
    """

    def _prep_bot(self, macro_biases):
        b = _make_bot_with_sim_broker()
        b.api = MagicMock()
        b.api.get_market_data.return_value = _make_trending_df()
        b._cycle_macro_biases = dict(macro_biases)
        b._cycle_signal_block = None
        return b

    def _common_patches(self, direction):
        df = _make_trending_df()
        return [
            patch.object(bot_mod.EarningsChecker, "is_near_earnings", return_value=False),
            patch.object(bot_mod.TechnicalAnalysis, "fetch_data", return_value=df),
            patch.object(bot_mod.RegimeDetector, "detect", return_value="TRENDING"),
            patch.object(bot_mod.SignalScorer, "score_trending",
                         return_value=(9.0, direction, ["x"])),
            patch("contrarian_monitor.contrarian_threshold_bump", return_value=0.0),
            patch("execution_score.execution_threshold_bump", return_value=0.0),
        ]

    def test_untagged_symbol_warns_and_is_not_vetoed(self, caplog):
        b = self._prep_bot({})  # no tags at all
        with contextlib.ExitStack() as stack:
            for p in self._common_patches("BUY"):
                stack.enter_context(p)
            caplog.set_level(logging.INFO, logger="swing_trading_bot_v2")
            b.scan_symbol("NEWTKR", 100_000.0, spy_bull=True)
        msgs = [r.getMessage() for r in caplog.records]
        assert any("macro_untagged" in m for m in msgs), msgs
        # NEUTRAL means the macro gate did not block it.
        assert not any("macro_veto" in m for m in msgs), msgs

    def test_bullish_tape_short_is_vetoed(self, caplog):
        b = self._prep_bot({"JPM": "bullish"})
        with contextlib.ExitStack() as stack:
            for p in self._common_patches("SELL"):
                stack.enter_context(p)
            caplog.set_level(logging.INFO, logger="swing_trading_bot_v2")
            sig = b.scan_symbol("JPM", 100_000.0, spy_bull=True)
        msgs = [r.getMessage() for r in caplog.records]
        assert sig is None                                   # short vetoed
        assert any("macro_veto" in m for m in msgs), msgs    # for the right reason


# ===========================================================================
# EXIT_REMEDIATION_2026-06-15 — New exit scaffolding tests
# Tests for BREAKEVEN_STOP_TRIGGER alias, SAME_DAY_EXIT_IF_BELOW gate,
# and INTRADAY_TRAIL config flag semantics (all default-OFF).
# ===========================================================================

class TestExitRemediationFlags:
    """
    Verify the EXIT_REMEDIATION_2026-06-15 scaffolding:
    1. BREAKEVEN_STOP_TRIGGER is an alias for BREAKEVEN_ARM_PCT (no separate mechanism).
    2. SAME_DAY_EXIT_IF_BELOW defaults to False (gate is OFF by default).
    3. SAME_DAY_EXIT gate respects the time cutoff and pct threshold.
    4. INTRADAY_TRAIL_ENABLED defaults to False.
    5. Ratchet: SAME_DAY_EXIT_IF_BELOW never fires when position is profitable.
    """

    def test_breakeven_stop_trigger_is_alias_for_arm_pct(self):
        """BREAKEVEN_STOP_TRIGGER must equal BREAKEVEN_ARM_PCT — no duplicate mechanism."""
        assert bot_mod.BREAKEVEN_STOP_TRIGGER == bot_mod.BREAKEVEN_ARM_PCT, (
            "BREAKEVEN_STOP_TRIGGER must be an alias for BREAKEVEN_ARM_PCT, "
            "not a competing value — the same 2% cushion gate must govern both."
        )

    def test_same_day_exit_defaults_off(self):
        """SAME_DAY_EXIT_IF_BELOW must default to False — aggressive exit needs backtest."""
        assert bot_mod.SAME_DAY_EXIT_IF_BELOW is False, (
            "SAME_DAY_EXIT_IF_BELOW must be False by default. "
            "Enable only after walk-forward on intraday bars passes OOS gate."
        )

    def test_intraday_trail_enabled_and_pct(self):
        """INTRADAY_TRAIL_ENABLED=True and TRAILING_STOP_PCT=0.01 per operator authorization
        (TRAILING_STOP_IMPL_2026-06-15). Flag remains revertible by setting to False."""
        assert bot_mod.INTRADAY_TRAIL_ENABLED is True, (
            "INTRADAY_TRAIL_ENABLED must be True per operator authorization "
            "(TRAILING_STOP_IMPL_2026-06-15 dispatch directive). "
            "Revert by setting INTRADAY_TRAIL_ENABLED=False to disable."
        )
        assert bot_mod.TRAILING_STOP_PCT == 0.01, (
            f"TRAILING_STOP_PCT={bot_mod.TRAILING_STOP_PCT} must be 0.01 (1%) "
            "per operator authorization (TRAILING_STOP_IMPL_2026-06-15)."
        )

    def test_same_day_exit_pct_is_positive(self):
        """SAME_DAY_EXIT_IF_BELOW_PCT must be positive and < 1.0."""
        assert 0 < bot_mod.SAME_DAY_EXIT_IF_BELOW_PCT < 1.0, (
            f"SAME_DAY_EXIT_IF_BELOW_PCT={bot_mod.SAME_DAY_EXIT_IF_BELOW_PCT} "
            "must be a positive fraction < 1.0."
        )

    def test_same_day_exit_gate_off_when_flag_false(self, caplog):
        """
        When SAME_DAY_EXIT_IF_BELOW=False, monitor_positions must NOT close a
        same-day position that is below threshold, even if time cutoff is passed.
        """
        import swing_trading_bot_v2 as bmod
        original = bmod.SAME_DAY_EXIT_IF_BELOW
        try:
            bmod.SAME_DAY_EXIT_IF_BELOW = False
            b = _make_bot_with_sim_broker()
            # Position: BUY, entered today, currently -5% (well below 3% threshold)
            pos = _make_position(
                entry_price=100.0, stop_loss=85.0, position_size=10,
                action="BUY",
            )
            pos.partial_exited = False
            # entry_time = today (same-day)
            pos.entry_time = datetime.now()
            b.open_positions["AAPL"] = pos

            # Mock get_market_data to return a bar with close=95 (5% below entry)
            df_mock = _make_trending_df()
            df_mock["close"] = 95.0
            df_mock["high"] = 96.0
            df_mock["low"] = 94.0
            b.api.get_market_data = MagicMock(return_value=df_mock)

            from unittest.mock import patch as upatch
            with upatch.object(bot_mod.TechnicalAnalysis, "fetch_data", return_value=df_mock):
                with upatch.object(bot_mod.TechnicalAnalysis, "atr", return_value=pd.Series([2.0] * len(df_mock))):
                    with upatch.object(b, "_reconcile_stop_fills"):
                        with upatch.object(b, "_close_position") as mock_close:
                            # Run monitor — the same_day_below_threshold_exit must NOT fire
                            caplog.set_level(logging.DEBUG, logger="swing_trading_bot_v2")
                            b.monitor_positions()

            close_calls = [str(c) for c in mock_close.call_args_list]
            same_day_calls = [c for c in close_calls if "same_day_below_threshold_exit" in c]
            assert not same_day_calls, (
                "monitor_positions must not fire same_day_below_threshold_exit "
                "when SAME_DAY_EXIT_IF_BELOW=False"
            )
        finally:
            bmod.SAME_DAY_EXIT_IF_BELOW = original

    def test_same_day_exit_one_way_ratchet_profitable(self, caplog):
        """
        When SAME_DAY_EXIT_IF_BELOW=True, a same-day BUY position that is profitable
        (+2% above entry) must NOT be closed by the same-day-below gate.
        Gate only fires when position is below entry by >= PCT.
        """
        import swing_trading_bot_v2 as bmod
        original = bmod.SAME_DAY_EXIT_IF_BELOW
        try:
            bmod.SAME_DAY_EXIT_IF_BELOW = True
            b = _make_bot_with_sim_broker()
            pos = _make_position(
                entry_price=100.0, stop_loss=90.0, position_size=10,
                action="BUY",
            )
            pos.partial_exited = False
            pos.entry_time = datetime.now()
            b.open_positions["AAPL"] = pos

            # Close is 102 (2% above entry — profitable, should NOT trigger gate)
            df_mock = _make_trending_df()
            df_mock["close"] = 102.0
            df_mock["high"] = 103.0
            df_mock["low"] = 101.0
            b.api.get_market_data = MagicMock(return_value=df_mock)

            from unittest.mock import patch as upatch
            with upatch.object(bot_mod.TechnicalAnalysis, "fetch_data", return_value=df_mock):
                with upatch.object(bot_mod.TechnicalAnalysis, "atr", return_value=pd.Series([2.0] * len(df_mock))):
                    with upatch.object(b, "_reconcile_stop_fills"):
                        with upatch.object(b, "_close_position") as mock_close:
                            b.monitor_positions()

            close_calls = [str(c) for c in mock_close.call_args_list]
            same_day_calls = [c for c in close_calls if "same_day_below_threshold_exit" in c]
            assert not same_day_calls, (
                "same_day_below_threshold_exit must NOT fire when position is profitable"
            )
        finally:
            bmod.SAME_DAY_EXIT_IF_BELOW = original

    def test_trailing_stop_pct_constants(self):
        """TRAILING_STOP_IMPL_2026-06-15: verify all new constants are present and valid."""
        import swing_trading_bot_v2 as bmod
        # TRAILING_STOP_PCT and INTRADAY_TRAIL_PCT must be the same (alias)
        assert bmod.TRAILING_STOP_PCT == bmod.INTRADAY_TRAIL_PCT, (
            "TRAILING_STOP_PCT must equal INTRADAY_TRAIL_PCT (alias)"
        )
        assert 0 < bmod.TRAILING_STOP_PCT <= 0.05, (
            f"TRAILING_STOP_PCT={bmod.TRAILING_STOP_PCT} must be in (0, 0.05]"
        )
        # Profit lock constants
        assert bmod.SAME_DAY_PROFIT_LOCK_ENABLED is True
        assert 0 < bmod.SAME_DAY_PROFIT_LOCK_MIN_GAIN < 0.05
        assert bmod.SAME_DAY_PROFIT_LOCK_HOUR == 15
        assert bmod.SAME_DAY_PROFIT_LOCK_MIN == 30
        # Overnight hold constants
        assert bmod.OVERNIGHT_HOLD_ENABLED is True
        assert 0 < bmod.OVERNIGHT_HOLD_MIN_GAIN_PCT < 0.10

    def test_intraday_trail_one_way_ratchet(self):
        """INTRADAY_TRAIL: peak_price must only ratchet upward for longs (never loosen)."""
        import swing_trading_bot_v2 as bmod
        original_enabled = bmod.INTRADAY_TRAIL_ENABLED
        try:
            bmod.INTRADAY_TRAIL_ENABLED = True
            b = _make_bot_with_sim_broker()
            # Initialize peaks dict
            b._intraday_peaks = {}
            b._trail_reentry_eligible = set()
            pos = _make_position(
                entry_price=100.0, stop_loss=95.0, position_size=10,
                action="BUY",
            )
            pos.fill_status = "open"
            pos.partial_exited = False
            pos.entry_time = datetime.now()
            b.open_positions["AAPL"] = pos

            # First pass: price 101 (peak initializes to 101)
            df1 = _make_trending_df()
            df1["close"] = 101.0
            df1["high"] = 102.0
            df1["low"] = 100.5

            from unittest.mock import patch as upatch
            with upatch.object(bot_mod.TechnicalAnalysis, "fetch_data", return_value=df1):
                with upatch.object(bot_mod.TechnicalAnalysis, "atr", return_value=pd.Series([1.5] * len(df1))):
                    with upatch.object(b, "_reconcile_stop_fills"):
                        with upatch.object(b, "_close_position"):
                            b.monitor_positions()
            peak_after_rise = b._intraday_peaks.get("AAPL", 0)
            assert peak_after_rise >= 101.0, "Peak must update on new high"

            # Second pass: price falls back to 100.5 (peak must NOT decrease)
            pos2 = b.open_positions.get("AAPL")
            if pos2 is None:  # position closed by trail (trail_fire < close if peak set high)
                return  # acceptable -- trail fired on pullback
            df2 = _make_trending_df()
            df2["close"] = 100.5
            df2["high"] = 101.5
            df2["low"] = 100.0
            with upatch.object(bot_mod.TechnicalAnalysis, "fetch_data", return_value=df2):
                with upatch.object(bot_mod.TechnicalAnalysis, "atr", return_value=pd.Series([1.5] * len(df2))):
                    with upatch.object(b, "_reconcile_stop_fills"):
                        with upatch.object(b, "_close_position"):
                            b.monitor_positions()
            peak_after_fall = b._intraday_peaks.get("AAPL", peak_after_rise)
            assert peak_after_fall >= peak_after_rise, (
                "One-way ratchet violated: peak must never decrease on a price pullback"
            )
        finally:
            bmod.INTRADAY_TRAIL_ENABLED = original_enabled

    def test_trailing_stop_fires_on_reversal(self):
        """INTRADAY_TRAIL: trail must fire when price drops trail_pct from established peak."""
        import swing_trading_bot_v2 as bmod
        original_enabled = bmod.INTRADAY_TRAIL_ENABLED
        original_pct = bmod.TRAILING_STOP_PCT
        try:
            bmod.INTRADAY_TRAIL_ENABLED = True
            bmod.TRAILING_STOP_PCT = 0.01   # 1%
            bmod.INTRADAY_TRAIL_PCT = 0.01
            b = _make_bot_with_sim_broker()
            b._intraday_peaks = {"AAPL": 105.0}  # simulate prior peak at 105
            b._trail_reentry_eligible = set()
            pos = _make_position(
                entry_price=100.0, stop_loss=95.0, position_size=10,
                action="BUY",
            )
            pos.fill_status = "open"
            pos.partial_exited = False
            pos.entry_time = datetime.now()
            b.open_positions["AAPL"] = pos

            # Price at 103.9 -- trail fire at 105 * 0.99 = 103.95 -- below that = trail fires
            df_mock = _make_trending_df()
            df_mock["close"] = 103.9  # below 103.95 = fire
            df_mock["high"] = 104.0
            df_mock["low"] = 103.5

            from unittest.mock import patch as upatch
            with upatch.object(bot_mod.TechnicalAnalysis, "fetch_data", return_value=df_mock):
                with upatch.object(bot_mod.TechnicalAnalysis, "atr", return_value=pd.Series([1.5] * len(df_mock))):
                    with upatch.object(b, "_reconcile_stop_fills"):
                        with upatch.object(b, "_close_position") as mock_close:
                            b.monitor_positions()

            assert mock_close.called, "trailing_stop must fire when price drops trail_pct from peak"
            call_args = mock_close.call_args
            assert call_args[0][3] == "trailing_stop" or call_args[1].get("exit_reason") == "trailing_stop", (
                f"exit_reason must be 'trailing_stop', got: {call_args}"
            )
            # Symbol should be in trail_reentry_eligible
            assert "AAPL" in b._trail_reentry_eligible, (
                "Symbol must be added to _trail_reentry_eligible on trailing_stop exit"
            )
            # Symbol should NOT be in _same_day_exits (re-entry allowed)
            assert "AAPL" not in b._same_day_exits, (
                "trailing_stop exit must not add symbol to _same_day_exits (re-entry allowed)"
            )
        finally:
            bmod.INTRADAY_TRAIL_ENABLED = original_enabled
            bmod.TRAILING_STOP_PCT = original_pct
            bmod.INTRADAY_TRAIL_PCT = original_pct
