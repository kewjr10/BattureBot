"""
test_scalp_layer.py — ScalpLayer critical-path test suite
==========================================================
Covers:
  1. EOD force-close fires at or after 3:50 PM ET
  2. Capital cap respected (total scalp notional ≤ 20% of equity)
  3. No overnight holds — stale positions from prior day force-closed immediately
  4. Entry signal generation (ORB strategy produces correct entry/stop/target)
  5. PDT day-trade counter increments on every close
  6. scan_entries no-ops outside the 9:45–11:00 AM entry window
  7. get_position_size respects 20% cap across max 3 positions

Run with:  pytest tests/test_scalp_layer.py -v
"""

import sys
import os
import json
import types
import tempfile
from datetime import datetime, date, timedelta
from unittest.mock import MagicMock, patch, call
import pandas as pd
import numpy as np
import pytest

# ── PATH setup ────────────────────────────────────────────────────────────────
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ── Import the module under test ──────────────────────────────────────────────
import scalp_layer
from scalp_layer import (
    ScalpLayer,
    _compute_orb,
    _check_orb_signal,
    ORB_BARS,
    EOD_CUTOFF_H, EOD_CUTOFF_M,
    ENTRY_OPEN_H, ENTRY_OPEN_M,
    ENTRY_CLOSE_H, ENTRY_CLOSE_M,
    SCALP_ALLOC, SCALP_MAX,
)

# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_broker(positions=None):
    """Return a MagicMock broker with configurable position response."""
    b = MagicMock()
    b.place_order.return_value = {"id": "order-1", "filled_avg_price": 105.0}
    b.place_bracket_order.return_value = {"id": "bracket-1", "status": "accepted"}
    b.get_positions.return_value = positions or []
    return b


def _make_5min_df(
    n_bars: int = 20,
    base_price: float = 100.0,
    or_high: float = 102.0,
    or_low: float = 98.0,
    breakout_bar: int = 5,  # bar index (0-based) where close breaks above or_high
    breakout_vol_mult: float = 2.0,
    use_tz: bool = True,
) -> pd.DataFrame:
    """
    Synthetic 5-min DataFrame.
    Bars 0-2: opening range (closes within or_low..or_high).
    Bar `breakout_bar`: close = or_high + 0.10, high volume.
    """
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York") if use_tz else None

    base_dt = datetime(2025, 6, 5, 9, 30)
    if tz:
        base_dt = datetime(2025, 6, 5, 9, 30, tzinfo=tz)

    idx = [base_dt + timedelta(minutes=5 * i) for i in range(n_bars)]
    opens  = [base_price] * n_bars
    highs  = [or_high] * n_bars
    lows   = [or_low] * n_bars
    closes = [(or_high + or_low) / 2] * n_bars
    vols   = [1_000_000.0] * n_bars

    # Bars 0-2: opening range
    for i in range(min(ORB_BARS, n_bars)):
        highs[i]  = or_high
        lows[i]   = or_low
        closes[i] = (or_high + or_low) / 2

    # Breakout bar
    if breakout_bar < n_bars:
        closes[breakout_bar] = or_high + 0.10
        highs[breakout_bar]  = or_high + 0.20
        vols[breakout_bar]   = 1_000_000 * breakout_vol_mult

    df = pd.DataFrame({
        "Open": opens, "High": highs, "Low": lows,
        "Close": closes, "Volume": vols,
    }, index=pd.DatetimeIndex(idx))
    return df


def _make_layer(tmp_path, broker=None, equity=100_000.0, positions=None):
    """Build a ScalpLayer with temp data directory to avoid touching real files."""
    if broker is None:
        broker = _make_broker()

    layer = ScalpLayer.__new__(ScalpLayer)
    layer.broker      = broker
    layer.equity_fn   = lambda: equity
    layer.watchlist   = ["AAPL", "MSFT"]
    layer.positions   = positions or []
    layer._pdt_log    = []
    layer.max_capital_pct = SCALP_ALLOC
    layer.max_positions   = SCALP_MAX
    layer.eod_cutoff      = f"{EOD_CUTOFF_H:02d}:{EOD_CUTOFF_M:02d}"

    # Redirect file I/O to tmp_path
    scalp_layer._POS_FILE = str(tmp_path / "scalp_positions.json")
    scalp_layer._PDT_FILE = str(tmp_path / "scalp_pdt_log.json")

    return layer


# ══════════════════════════════════════════════════════════════════════════════
# 1. EOD FORCE CLOSE
# ══════════════════════════════════════════════════════════════════════════════

class TestEODForceClose:

    def test_eod_closes_all_open_positions(self, tmp_path):
        """check_exits() at 3:50 PM closes every open scalp position."""
        broker = _make_broker(positions=[])  # broker says position is gone after close
        open_pos = [
            {"symbol": "AAPL", "qty": 10, "entry_price": 180.0,
             "stop_price": 179.0, "target_price": 182.0,
             "entry_date": date.today().isoformat(), "entry_time": "09:52",
             "or_high": 181.0, "or_low": 179.0, "vol_ratio": 2.1,
             "order_id": "x1", "layer": "SCALP"},
            {"symbol": "MSFT", "qty": 5, "entry_price": 420.0,
             "stop_price": 418.0, "target_price": 424.0,
             "entry_date": date.today().isoformat(), "entry_time": "09:58",
             "or_high": 422.0, "or_low": 418.0, "vol_ratio": 1.8,
             "order_id": "x2", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(open_pos))

        eod_time = datetime(2025, 6, 5, 15, 51)
        with patch.object(scalp_layer, "_now_et", return_value=eod_time):
            closed = layer.check_exits()

        # Both positions must be closed
        assert len(closed) == 2
        symbols_closed = {c["symbol"] for c in closed}
        assert symbols_closed == {"AAPL", "MSFT"}
        # Exit reason must indicate EOD
        for c in closed:
            assert c["exit_reason"] == "eod_hard_close"
        # Positions list must now be empty
        assert layer.positions == []

    def test_eod_places_market_order_for_each_position(self, tmp_path):
        """Each EOD close must call broker.place_order with side='sell'."""
        broker = _make_broker(positions=[])
        open_pos = [
            {"symbol": "AAPL", "qty": 7, "entry_price": 180.0,
             "stop_price": 179.0, "target_price": 182.0,
             "entry_date": date.today().isoformat(), "entry_time": "10:05",
             "or_high": 181.0, "or_low": 179.0, "vol_ratio": 1.9,
             "order_id": "y1", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(open_pos))

        eod_time = datetime(2025, 6, 5, 15, 50)
        with patch.object(scalp_layer, "_now_et", return_value=eod_time):
            layer.check_exits()

        broker.place_order.assert_called_once_with(
            "AAPL", 7, side="sell", order_type="market"
        )

    def test_check_exits_no_op_before_eod_when_broker_still_holds(self, tmp_path):
        """Before EOD, check_exits must NOT close positions still held by broker."""
        broker = _make_broker(
            positions=[{"symbol": "AAPL", "qty": 10, "side": "long"}]
        )
        open_pos = [
            {"symbol": "AAPL", "qty": 10, "entry_price": 180.0,
             "stop_price": 178.0, "target_price": 184.0,
             "entry_date": date.today().isoformat(), "entry_time": "09:50",
             "or_high": 181.0, "or_low": 178.0, "vol_ratio": 2.0,
             "order_id": "z1", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(open_pos))

        morning_time = datetime(2025, 6, 5, 10, 30)
        with patch.object(scalp_layer, "_now_et", return_value=morning_time):
            closed = layer.check_exits()

        assert closed == []
        assert len(layer.positions) == 1


# ══════════════════════════════════════════════════════════════════════════════
# 2. CAPITAL CAP (20%)
# ══════════════════════════════════════════════════════════════════════════════

class TestCapitalCap:

    def test_get_position_size_respects_20pct_cap(self, tmp_path):
        """Each position slice must be ≤ 20% equity / max_positions."""
        layer = _make_layer(tmp_path, equity=100_000.0)
        # With 20% of 100K across 3 slots = $6,666/slot
        dollar_alloc = layer.get_position_size(100_000.0, signal_strength=1.0)
        max_slice = 100_000.0 * SCALP_ALLOC / SCALP_MAX
        assert dollar_alloc <= max_slice + 1  # +1 for floor rounding

    def test_capital_in_use_blocks_entry_when_cap_reached(self, tmp_path):
        """scan_entries must not enter when total scalp notional ≥ 20% of equity."""
        equity = 100_000.0
        # Fill up 20%: 2 positions totalling $20K
        existing_pos = [
            {"symbol": "X1", "qty": 50, "entry_price": 200.0,
             "stop_price": 198.0, "target_price": 204.0,
             "entry_date": date.today().isoformat(), "entry_time": "09:50",
             "or_high": 201.0, "or_low": 198.0, "vol_ratio": 2.0,
             "order_id": "a1", "layer": "SCALP"},
            {"symbol": "X2", "qty": 50, "entry_price": 200.0,
             "stop_price": 198.0, "target_price": 204.0,
             "entry_date": date.today().isoformat(), "entry_time": "09:55",
             "or_high": 201.0, "or_low": 198.0, "vol_ratio": 2.0,
             "order_id": "a2", "layer": "SCALP"},
        ]
        # 2 × (50 × 200) = $20,000 = exactly 20% of $100K
        layer = _make_layer(tmp_path, equity=equity, positions=list(existing_pos))

        entry_time = datetime(2025, 6, 5, 9, 50)
        with patch.object(scalp_layer, "_now_et", return_value=entry_time):
            # Provide a perfect ORB signal so only capital check blocks it
            df = _make_5min_df(n_bars=20, breakout_bar=5)
            entered = layer.scan_entries({"AAPL": df, "MSFT": df})

        # Capital is maxed out — no new entries allowed
        assert entered == []

    def test_position_size_scales_with_signal_strength(self, tmp_path):
        """get_position_size returns smaller allocation for weaker signals."""
        layer = _make_layer(tmp_path, equity=100_000.0)
        full_alloc = layer.get_position_size(100_000.0, signal_strength=1.0)
        half_alloc = layer.get_position_size(100_000.0, signal_strength=0.5)
        assert half_alloc <= full_alloc // 2 + 1  # allow for floor


# ══════════════════════════════════════════════════════════════════════════════
# 3. NO OVERNIGHT HOLDS
# ══════════════════════════════════════════════════════════════════════════════

class TestNoOvernightHolds:

    def test_stale_position_forced_closed_immediately(self, tmp_path):
        """A position with entry_date = yesterday must be force-closed at next check_exits."""
        broker = _make_broker(positions=[])
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        stale_pos = [
            {"symbol": "NVDA", "qty": 3, "entry_price": 900.0,
             "stop_price": 895.0, "target_price": 910.0,
             "entry_date": yesterday, "entry_time": "10:30",
             "or_high": 902.0, "or_low": 895.0, "vol_ratio": 2.5,
             "order_id": "stale-1", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(stale_pos))

        # Time of day doesn't matter — overnight guard should fire regardless
        morning_time = datetime(2025, 6, 5, 9, 40)
        with patch.object(scalp_layer, "_now_et", return_value=morning_time):
            closed = layer.check_exits()

        assert len(closed) == 1
        assert closed[0]["symbol"] == "NVDA"
        assert closed[0]["exit_reason"] == "overnight_forced"
        # Layer must no longer track this position
        assert layer.positions == []

    def test_stale_position_calls_market_sell(self, tmp_path):
        """Overnight-forced close must call broker.place_order with market sell."""
        broker = _make_broker(positions=[])
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        stale_pos = [
            {"symbol": "TSLA", "qty": 2, "entry_price": 250.0,
             "stop_price": 247.0, "target_price": 256.0,
             "entry_date": yesterday, "entry_time": "10:00",
             "or_high": 252.0, "or_low": 247.0, "vol_ratio": 1.8,
             "order_id": "stale-2", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(stale_pos))

        any_time = datetime(2025, 6, 5, 8, 0)
        with patch.object(scalp_layer, "_now_et", return_value=any_time):
            layer.check_exits()

        broker.place_order.assert_called_with("TSLA", 2, side="sell", order_type="market")


# ══════════════════════════════════════════════════════════════════════════════
# 4. ENTRY SIGNAL GENERATION (ORB logic)
# ══════════════════════════════════════════════════════════════════════════════

class TestEntrySignalGeneration:

    def test_compute_orb_returns_valid_range(self):
        """_compute_orb correctly extracts OR high, low, mid from first 3 bars."""
        df = _make_5min_df(or_high=105.0, or_low=100.0)
        orb = _compute_orb(df)
        assert orb["or_valid"] is True
        assert orb["or_high"] == pytest.approx(105.0, abs=0.01)
        assert orb["or_low"]  == pytest.approx(100.0, abs=0.01)
        assert orb["or_mid"]  == pytest.approx(102.5, abs=0.01)

    def test_check_orb_signal_triggers_on_volume_breakout(self):
        """_check_orb_signal returns a signal when price breaks OR high with volume."""
        df = _make_5min_df(
            or_high=102.0, or_low=98.0,
            breakout_bar=4,
            breakout_vol_mult=2.5,
        )
        orb = _compute_orb(df)
        entry_time = datetime(2025, 6, 5, 9, 47)  # inside entry window
        with patch.object(scalp_layer, "_now_et", return_value=entry_time):
            signal = _check_orb_signal(df, orb)

        assert signal is not None
        assert signal["entry_price"] > orb["or_high"]
        assert signal["stop_price"]  == pytest.approx(orb["or_mid"], abs=0.01)
        # Target must be entry + 2 × risk
        expected_target = signal["entry_price"] + 2.0 * (signal["entry_price"] - signal["stop_price"])
        assert signal["target_price"] == pytest.approx(expected_target, abs=0.01)

    def test_no_signal_without_volume_confirmation(self):
        """ORB must NOT trigger if volume is below 1.5× threshold."""
        df = _make_5min_df(
            or_high=102.0, or_low=98.0,
            breakout_bar=4,
            breakout_vol_mult=1.0,  # exactly average — below 1.5× threshold
        )
        orb = _compute_orb(df)
        entry_time = datetime(2025, 6, 5, 9, 47)
        with patch.object(scalp_layer, "_now_et", return_value=entry_time):
            signal = _check_orb_signal(df, orb)
        assert signal is None

    def test_scan_entries_executes_bracket_order(self, tmp_path):
        """scan_entries during entry window places a bracket order and returns the position."""
        broker = _make_broker(positions=[])
        layer = _make_layer(tmp_path, broker=broker, equity=100_000.0)

        df = _make_5min_df(n_bars=20, breakout_bar=4, breakout_vol_mult=2.5)
        market_data = {"AAPL": df, "MSFT": pd.DataFrame()}

        entry_time = datetime(2025, 6, 5, 9, 50)
        with patch.object(scalp_layer, "_now_et", return_value=entry_time):
            entered = layer.scan_entries(market_data)

        assert len(entered) == 1
        assert entered[0]["symbol"] == "AAPL"
        broker.place_bracket_order.assert_called_once()
        call_args = broker.place_bracket_order.call_args
        assert call_args[0][0] == "AAPL"          # symbol
        assert call_args[1]["side"] == "buy"       # side
        assert call_args[1]["stop_price"] > 0
        assert call_args[1]["take_profit_price"] > call_args[1]["stop_price"]

    def test_scan_entries_noop_outside_window(self, tmp_path):
        """scan_entries must return [] when outside the 9:45–11:00 AM entry window."""
        broker = _make_broker(positions=[])
        layer = _make_layer(tmp_path, broker=broker)

        df = _make_5min_df(n_bars=20, breakout_bar=4, breakout_vol_mult=2.5)
        market_data = {"AAPL": df}

        for fake_time in [
            datetime(2025, 6, 5, 9, 30),   # too early (before entry window)
            datetime(2025, 6, 5, 11, 5),   # too late (after entry window)
            datetime(2025, 6, 5, 14, 0),   # afternoon
        ]:
            with patch.object(scalp_layer, "_now_et", return_value=fake_time):
                entered = layer.scan_entries(market_data)
            assert entered == [], f"Expected [] at {fake_time}, got {entered}"

    def test_scan_entries_max_positions_gate(self, tmp_path):
        """scan_entries must not open a 4th position when SCALP_MAX=3 is reached."""
        broker = _make_broker(positions=[])
        existing = [
            {"symbol": "X1", "qty": 1, "entry_price": 100.0, "stop_price": 99.0,
             "target_price": 102.0, "entry_date": date.today().isoformat(),
             "entry_time": "09:50", "or_high": 101.0, "or_low": 99.0,
             "vol_ratio": 2.0, "order_id": "e1", "layer": "SCALP"},
            {"symbol": "X2", "qty": 1, "entry_price": 200.0, "stop_price": 198.0,
             "target_price": 204.0, "entry_date": date.today().isoformat(),
             "entry_time": "09:52", "or_high": 201.0, "or_low": 198.0,
             "vol_ratio": 2.0, "order_id": "e2", "layer": "SCALP"},
            {"symbol": "X3", "qty": 1, "entry_price": 50.0,  "stop_price": 49.0,
             "target_price": 52.0,  "entry_date": date.today().isoformat(),
             "entry_time": "09:55", "or_high": 51.0,  "or_low": 49.0,
             "vol_ratio": 2.0, "order_id": "e3", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(existing))

        df = _make_5min_df(n_bars=20, breakout_bar=4, breakout_vol_mult=2.5)
        entry_time = datetime(2025, 6, 5, 9, 55)
        with patch.object(scalp_layer, "_now_et", return_value=entry_time):
            entered = layer.scan_entries({"AAPL": df, "MSFT": df})

        assert entered == []
        assert broker.place_bracket_order.call_count == 0


# ══════════════════════════════════════════════════════════════════════════════
# 5. PDT COUNTER
# ══════════════════════════════════════════════════════════════════════════════

class TestPDTCounter:

    def test_pdt_counter_increments_on_close(self, tmp_path):
        """_record_day_trade increments the PDT count."""
        layer = _make_layer(tmp_path)
        assert layer._day_trade_count() == 0
        layer._record_day_trade("AAPL")
        assert layer._day_trade_count() == 1
        layer._record_day_trade("MSFT")
        assert layer._day_trade_count() == 2

    def test_pdt_old_entries_pruned_outside_window(self, tmp_path):
        """Entries older than 5 business days must be pruned from the counter."""
        layer = _make_layer(tmp_path)
        # Inject a stale entry (10 business days ago = at least 14 calendar days)
        old_date = (date.today() - timedelta(days=14)).isoformat()
        layer._pdt_log = [{"date": old_date, "symbol": "OLD"}]
        # Count should be 0 (old entry outside rolling window)
        assert layer._day_trade_count() == 0

    def test_eod_close_increments_pdt(self, tmp_path):
        """EOD force-close must record a day trade for each symbol closed."""
        broker = _make_broker(positions=[])
        open_pos = [
            {"symbol": "AAPL", "qty": 5, "entry_price": 180.0,
             "stop_price": 179.0, "target_price": 182.0,
             "entry_date": date.today().isoformat(), "entry_time": "09:52",
             "or_high": 181.0, "or_low": 179.0, "vol_ratio": 2.0,
             "order_id": "p1", "layer": "SCALP"},
        ]
        layer = _make_layer(tmp_path, broker=broker, positions=list(open_pos))

        eod_time = datetime(2025, 6, 5, 15, 52)
        with patch.object(scalp_layer, "_now_et", return_value=eod_time):
            layer.check_exits()

        assert layer._day_trade_count() == 1


# ══════════════════════════════════════════════════════════════════════════════
# 6. get_position_size
# ══════════════════════════════════════════════════════════════════════════════

class TestPositionSize:

    def test_returns_zero_for_zero_equity(self, tmp_path):
        layer = _make_layer(tmp_path, equity=0.0)
        assert layer.get_position_size(0.0) == 0

    def test_20pct_cap_across_3_slots(self, tmp_path):
        """Total scalp dollar allocation must not exceed 20% of equity."""
        equity = 100_000.0
        layer  = _make_layer(tmp_path, equity=equity)
        # Three equal slots
        total = sum(layer.get_position_size(equity) for _ in range(SCALP_MAX))
        assert total <= equity * SCALP_ALLOC + 3  # +3 for floor rounding artefacts

    def test_signal_strength_zero_returns_zero(self, tmp_path):
        layer = _make_layer(tmp_path, equity=100_000.0)
        assert layer.get_position_size(100_000.0, signal_strength=0.0) == 0


# ══════════════════════════════════════════════════════════════════════════════
# 7. ORB helpers (unit-level)
# ══════════════════════════════════════════════════════════════════════════════

class TestORBHelpers:

    def test_orb_invalid_when_too_few_bars(self):
        df = _make_5min_df(n_bars=2)
        orb = _compute_orb(df)
        assert not orb["or_valid"]

    def test_orb_invalid_when_range_zero(self):
        """If or_high == or_low, range is degenerate — must be flagged invalid."""
        df = _make_5min_df(or_high=100.0, or_low=100.0)
        orb = _compute_orb(df)
        assert not orb["or_valid"]

    def test_orb_range_pct_positive(self):
        df = _make_5min_df(or_high=110.0, or_low=100.0)
        orb = _compute_orb(df)
        assert orb["or_valid"]
        assert orb["or_range_pct"] == pytest.approx(10.0, abs=0.01)

    def test_no_orb_signal_when_orb_invalid(self):
        df = _make_5min_df(n_bars=2)
        orb = {"or_valid": False}
        entry_time = datetime(2025, 6, 5, 9, 50)
        with patch.object(scalp_layer, "_now_et", return_value=entry_time):
            signal = _check_orb_signal(df, orb)
        assert signal is None
