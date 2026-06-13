"""Regression tests for the 2026-06-08 kaizen self-apply sweep.

Each test pins a specific bug fixed in that pass so it cannot silently
regress. See agents/agent_kaizen_log.md (KAIZEN-2026-06-08) for the
narrative and rollback notes.

Note: the SPR/MacroEvent field-contract fix (detect_spr_sour_runway) is not
unit-tested here because the suite globally stubs ``macro_sentinel`` in
``sys.modules`` (tests/test_batturebot.py), which makes a top-level import of
the real module unreliable. That fix was verified end-to-end against the live
SPR signal during the pass (function returns valid MacroEvents, no crash).
"""

from __future__ import annotations

import importlib.util
import os
import types

# tests/test_batturebot.py bulk-replaces options_broker / forex_layer in
# sys.modules with MagicMock stubs (module-level, never restored), so a plain
# ``from options_broker import ...`` would pick up the stub during a full-suite
# run. Load the REAL modules fresh from disk under private names instead. Their
# only non-stdlib module-level dependency is ``config`` (options_broker), whose
# stub already supplies the ALPACA_* attrs — so this is safe either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_real(modname):
    path = os.path.join(_ROOT, modname + ".py")
    spec = importlib.util.spec_from_file_location("_kz_real_" + modname, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# A test module imported earlier in a full-suite run may have installed a
# ``config`` stub in sys.modules that omits the ALPACA_* / BROKER_MODE attrs
# (several sentinel/macro test stubs do). Fresh-loading the real options_broker
# below executes ``from config import ALPACA_API_KEY, ALPACA_SECRET_KEY,
# BROKER_MODE``, which resolves to that incomplete stub and raises ImportError.
# Real config.py exports all three; backfill any missing attrs on the existing
# stub so this test is order-independent. Standalone (no stub) is unaffected —
# the import then resolves to the real config.py.
import sys as _sys  # noqa: E402

_cfg_stub = _sys.modules.get("config")
if _cfg_stub is not None and not hasattr(_cfg_stub, "__file__"):
    for _k, _v in (("ALPACA_API_KEY", ""), ("ALPACA_SECRET_KEY", ""),
                   ("BROKER_MODE", "BACKTEST")):
        if not hasattr(_cfg_stub, _k):
            setattr(_cfg_stub, _k, _v)

AlpacaOptionsBroker = _load_real("options_broker").AlpacaOptionsBroker
ForexLayer = _load_real("forex_layer").ForexLayer


# ---------------------------------------------------------------------------
# Fix — get_options_positions did int(p.qty) and crashed on a fractional
# Alpaca qty string ("1.0"), swallowing ALL option positions via the broad
# except. Now int(float(p.qty)).
# ---------------------------------------------------------------------------
class TestOptionsPositionsFractionalQty:
    def _broker(self, monkeypatch, positions):
        b = AlpacaOptionsBroker.__new__(AlpacaOptionsBroker)
        fake_client = types.SimpleNamespace(get_all_positions=lambda: positions)
        monkeypatch.setattr(b, "_client_or_warn", lambda: fake_client, raising=False)
        return b

    def test_fractional_qty_string_parses(self, monkeypatch):
        pos = types.SimpleNamespace(
            symbol="AAPL260717P00300000",  # >10 chars = OCC option symbol
            qty="1.0",
            side="long",
            avg_entry_price="3.25",
            market_value="325.0",
        )
        b = self._broker(monkeypatch, [pos])
        out = b.get_options_positions()
        assert len(out) == 1
        assert out[0]["qty"] == 1  # would have raised ValueError pre-fix

    def test_equity_symbols_filtered_out(self, monkeypatch):
        pos = types.SimpleNamespace(
            symbol="AAPL", qty="10", side="long",
            avg_entry_price="190.0", market_value="1900.0",
        )
        b = self._broker(monkeypatch, [pos])
        assert b.get_options_positions() == []


# ---------------------------------------------------------------------------
# Fix — forex get_forex_signals did macro_data.get("dxy_trend", "").lower()
# and crashed (AttributeError) when dxy_trend was None or numeric, dropping
# the entire FX signal block. Now str(... or "").lower().
# ---------------------------------------------------------------------------
class TestForexDxyTrendCoercion:
    def _layer(self):
        return ForexLayer(broker=types.SimpleNamespace(), equity_fn=lambda: 100_000.0)

    def test_none_dxy_trend_does_not_raise(self):
        out = self._layer().get_forex_signals({"dxy_trend": None})
        assert isinstance(out, list)  # no UUP/UDN signal, but no crash

    def test_numeric_dxy_trend_does_not_raise(self):
        out = self._layer().get_forex_signals({"dxy_trend": 1.5})
        assert isinstance(out, list)

    def test_bullish_string_still_emits_uup(self):
        out = self._layer().get_forex_signals({"dxy_trend": "USD strengthening"})
        assert any(s.get("etf") == "UUP" for s in out)
