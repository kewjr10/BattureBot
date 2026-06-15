"""
Regression test for the SWING bot auto-exit clock (kaizen 2026-06-15).

Bug: the main-loop auto-exit computed the time with
ZoneInfo("America/New_York") while the `schedule` library fires jobs on naive
datetime.now() (host-local). On a host whose clock is not NY wall time (a fixed
-0500 offset that ignores DST), ZoneInfo ran ~1h ahead, so the "17:00" hard stop
fired at host-local 16:00 — before the scheduled 16:15 daily_status (equity_log)
and 17:00 daily_review jobs. Result: equity_log.csv stopped updating.

_auto_exit_decision now takes a naive datetime (the scheduler's clock) and must
NOT signal exit before 16:30 (soft, flat only) / 17:05 (hard), so the 16:15 and
17:00 jobs always run first.
"""
import os
import sys
import types
from datetime import datetime
from unittest.mock import MagicMock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def _make_stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


# config may already be stubbed by an earlier-collected test (without all the
# attrs swing_trading_bot_v2 reads). Ensure the names exist on whatever config
# object is present, creating one if absent — don't skip-if-present.
_cfg = sys.modules.get("config") or types.ModuleType("config")
for _k, _v in dict(
    SCHWAB_CLIENT_ID="x", SCHWAB_CLIENT_SECRET="x", SCHWAB_ACCOUNT_ID="x",
    BROKER_MODE="BACKTEST", TRADING_MODE="PAPER", EXPECTED_ACCOUNT_SUFFIX="",
    ANTHROPIC_API_KEY="", ALPACA_API_KEY="", ALPACA_SECRET_KEY="",
).items():
    if not hasattr(_cfg, _k):
        setattr(_cfg, _k, _v)
sys.modules["config"] = _cfg


for _n, _a in [
    ("schwab_auth", {}), ("anthropic", {}),
    ("notifier", dict(send_alert=MagicMock())),
    ("macro_sentinel", dict(get_signal_block=MagicMock(return_value={}))),
    ("morning_scan", dict(run_morning_scan=MagicMock())),
    ("daily_status", dict(main=MagicMock())),
    ("daily_review", dict(run_daily_review=MagicMock())),
]:
    if _n not in sys.modules:
        _m = _make_stub(_n, **_a)
        if _n == "schwab_auth":
            _m.SchwabTokenManager = MagicMock()
        if _n == "anthropic":
            _m.Anthropic = MagicMock()
        if _n == "notifier":
            _m.SlackAlerter = MagicMock()
        sys.modules[_n] = _m

if "schedule" not in sys.modules:
    _sch = _make_stub("schedule")
    _sch.every = MagicMock(return_value=MagicMock())
    sys.modules["schedule"] = _sch

import pandas as pd  # noqa: E402

for _mod in ("options_broker", "moonshot_layer", "wheel_layer", "forex_layer", "futures_layer"):
    if _mod not in sys.modules:
        _m = _make_stub(_mod)
        _cls = MagicMock(); _cls.return_value = MagicMock()
        for _attr in ("AlpacaOptionsBroker", "MoonshotLayer", "WheelLayer", "ForexLayer", "FuturesLayer"):
            setattr(_m, _attr, _cls)
        sys.modules[_mod] = _m

for _n, _attr, _val in [
    ("contrarian_monitor", "contrarian_threshold_bump", MagicMock(return_value=0.0)),
    ("execution_score", "execution_threshold_bump", MagicMock(return_value=0.0)),
]:
    if _n not in sys.modules:
        _m = _make_stub(_n); setattr(_m, _attr, _val); sys.modules[_n] = _m

if "hold_classifier" not in sys.modules:
    _hc = _make_stub("hold_classifier", is_hold_candidate=MagicMock(return_value=None))
    _hc.HoldSignal = MagicMock()
    sys.modules["hold_classifier"] = _hc

if "yfinance" not in sys.modules:
    _yf = _make_stub("yfinance")
    _yf.download = MagicMock(return_value=pd.DataFrame())
    _yf.Ticker = MagicMock(return_value=MagicMock(calendar=None))
    sys.modules["yfinance"] = _yf

import swing_trading_bot_v2 as bot_mod  # noqa: E402

_d = lambda h, m: datetime(2026, 6, 15, h, m)  # noqa: E731


def test_no_exit_before_soft_stop_even_when_flat():
    # 16:00 — the 16:15 daily_status job has NOT run yet; must stay alive.
    assert bot_mod._auto_exit_decision(_d(16, 0), has_open_positions=False)[0] is False


def test_no_exit_at_1614_flat():
    assert bot_mod._auto_exit_decision(_d(16, 14), has_open_positions=False)[0] is False


def test_daily_status_window_survives_when_holding_positions():
    # With positions, must not exit until the 17:05 hard stop — so 16:15 AND 17:00
    # scheduled jobs both run.
    for h, m in [(16, 15), (16, 30), (16, 59), (17, 0), (17, 4)]:
        ok, _ = bot_mod._auto_exit_decision(_d(h, m), has_open_positions=True)
        assert ok is False, f"should not exit at {h}:{m:02d} with open positions"


def test_soft_stop_exits_when_flat_after_1630():
    ok, reason = bot_mod._auto_exit_decision(_d(16, 30), has_open_positions=False)
    assert ok is True and "soft" in reason


def test_hard_stop_exits_after_1705():
    ok, reason = bot_mod._auto_exit_decision(_d(17, 5), has_open_positions=True)
    assert ok is True and "hard" in reason


def test_hard_stop_is_after_last_scheduled_job():
    # The last scheduled job is 17:00; hard stop must be strictly later so it runs.
    assert bot_mod._auto_exit_decision(_d(17, 0), has_open_positions=True)[0] is False
    assert bot_mod._auto_exit_decision(_d(17, 5), has_open_positions=True)[0] is True
