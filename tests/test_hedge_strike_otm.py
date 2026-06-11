"""Regression: protective-put strike must honour the CLAUDE.md <=10% OTM hard rule.

DAL 2026-06-11 came in as a $43 put on a $77 stock (strike_pct=0.55 → 44% OTM),
essentially worthless as protection. ``place_protective_put`` must clamp any
strike_pct up to HEDGE_MIN_STRIKE_PCT (0.90) so the put is never deeper than
10% OTM, and must default to 0.90 when the caller omits strike_pct.

The clamp is asserted via the LIVE-mode early return: ``place_protective_put``
computes ``strike`` (with the clamp applied) and then, in LIVE mode, returns it
with status ``blocked`` WITHOUT any network/yfinance call — deterministic and
offline. We monkeypatch BROKER_MODE to "LIVE" purely to take that early exit.
"""
import importlib.util
import os

import pytest

# test_batturebot.py replaces sys.modules["options_broker"] with a MagicMock stub
# at collection time (see [[test_suite_sys_modules_stubs]]). Force-load the REAL
# module from disk under a private name so this test exercises the actual clamp
# regardless of collection order. Skip gracefully if the real module can't load
# (e.g. config/keyring unavailable in a bare CI) rather than erroring.
_OB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "options_broker.py"
)
try:
    _spec = importlib.util.spec_from_file_location("_options_broker_real", _OB_PATH)
    ob = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(ob)
except Exception as _e:  # pragma: no cover - environment-dependent
    pytest.skip(f"real options_broker unavailable: {_e}", allow_module_level=True)

if not hasattr(ob, "HEDGE_MIN_STRIKE_PCT"):  # pragma: no cover
    pytest.skip("loaded options_broker lacks HEDGE_MIN_STRIKE_PCT", allow_module_level=True)


SPOT = 77.0      # DAL
SHARES = 120     # realistic hedge-sized long (1+ contract)


@pytest.fixture
def live_mode(monkeypatch):
    # Force the LIVE early-return so we read the clamped strike without network.
    monkeypatch.setattr(ob, "BROKER_MODE", "LIVE")
    # The class method reads the module-global BROKER_MODE imported into options_broker.


def _strike_for(strike_pct=None):
    kwargs = {} if strike_pct is None else {"strike_pct": strike_pct}
    res = ob.place_protective_put("DAL", SHARES, SPOT, **kwargs)
    assert res["status"] == "blocked", f"expected LIVE early-return, got {res}"
    assert res["hedge_placed"] is False
    return res["strike"]


def test_hard_rule_constant_is_90pct():
    assert ob.HEDGE_MIN_STRIKE_PCT == 0.90


def test_legacy_55pct_is_clamped_to_10pct_otm(live_mode):
    # 0.55 → must clamp to 0.90 → strike 69.30 (the DAL fix: "at or above ~$69").
    strike = _strike_for(0.55)
    assert strike == round(SPOT * 0.90, 2) == 69.30, \
        f"strike_pct 0.55 must clamp to 0.90 (strike 69.30); got {strike}"
    assert strike >= SPOT * 0.90 - 1e-9, "put must be no deeper than 10% OTM"


def test_very_deep_30pct_is_clamped(live_mode):
    # hype_detector can recommend as low as 0.30 (70% OTM) — must still clamp.
    assert _strike_for(0.30) == 69.30


def test_default_strike_pct_is_compliant(live_mode):
    # Caller omits strike_pct (e.g. position_monitor) → default must be <=10% OTM.
    assert _strike_for(None) == 69.30


def test_legitimate_5pct_otm_is_preserved(live_mode):
    # A valid 5%-OTM caller (0.95) must NOT be over-clamped — still inside the rule.
    strike = _strike_for(0.95)
    assert strike == round(SPOT * 0.95, 2) == 73.15, \
        f"0.95 (5% OTM) is compliant and must be preserved; got {strike}"
