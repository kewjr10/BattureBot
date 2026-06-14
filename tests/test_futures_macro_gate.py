"""
N-034 — macro_risk calibration / leveraged-long blind-spot gate.

Root cause being guarded against: when the narrow event-source set feeding
`all_events` in `macro_sentinel.get_signal_block` (GDELT/FIRMS/Reddit/EDGAR)
returns empty, `_compute_risk_score([])` is 0 — a *fail-open* that reads as
"all clear" even when the sentinel is simply blind (sources dead/timed out).
`futures_layer` then sees macro_risk=0, passes its `<30`/`<20` gates, and
enters leveraged longs (SSO/TQQQ) during an active geo shock.

Covers:
  * _compute_risk_score: a single high-confidence event (score>=5) already
    produces macro_risk >= 50  ->  the weighting is NOT the bug (objective #1).
  * _apply_blindspot_floor: empty event set + corroborated geo tension
    (gold spike / VIX risk-off / Kpler) floors macro_risk to 50 (fail-safe),
    but stays 0 on genuinely calm days (no over-blocking of bull regimes).
  * FuturesLayer.check_entries: leveraged-long ETFs (SSO/TQQQ/UPRO...) are
    blocked from NEW entries when macro_risk > 40; safe-haven proxies (GLD/TLT)
    are NOT blocked; existing positions are never touched (no forced exits).
"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Load the real modules from disk — in the full suite test_batturebot.py parks
# MagicMock stubs at sys.modules['macro_sentinel'] and ['futures_layer'], which
# would otherwise make ms._compute_risk_score / fl.FuturesLayer the stubs.
from _real_modules import load_real  # noqa: E402

ms = load_real("macro_sentinel")
fl = load_real("futures_layer")


# ──────────────────────────────────────────────────────────────────
# _compute_risk_score — objective #1: weighting already correct
# ──────────────────────────────────────────────────────────────────
def test_single_high_event_scores_50():
    """A single score-5 geopolitical event must NOT be diluted to ~0."""
    assert ms._compute_risk_score([{"score": 5.0}]) == 50


def test_two_high_events_score_high():
    assert ms._compute_risk_score([{"score": 5.0}, {"score": 5.0}]) >= 80


def test_empty_events_score_zero():
    assert ms._compute_risk_score([]) == 0


# ──────────────────────────────────────────────────────────────────
# _apply_blindspot_floor — fail-safe when blind but corroborated
# ──────────────────────────────────────────────────────────────────
def test_floor_applied_on_gold_spike():
    assert ms._apply_blindspot_floor(0, [], {}, 2.0) == ms.MACRO_RISK_BLIND_FLOOR


def test_no_floor_when_calm():
    # empty events + no corroboration (small gold move) -> genuinely calm, stay 0
    assert ms._apply_blindspot_floor(0, [], {}, 0.2) == 0


def test_no_floor_when_gold_unavailable_and_calm():
    assert ms._apply_blindspot_floor(0, [], {}, None) == 0


def test_floor_applied_on_vix_riskoff():
    results = {"credit_regime": {"signals": ["VIX_ELEVATED"], "vix": 31}}
    assert ms._apply_blindspot_floor(0, [], results, None) == ms.MACRO_RISK_BLIND_FLOOR


def test_floor_applied_on_kpler_signal():
    results = {"kpler_blog": [{"sig": 1}]}
    assert ms._apply_blindspot_floor(0, [], results, None) == ms.MACRO_RISK_BLIND_FLOOR


def test_real_events_bypass_floor():
    # when real scored events exist, the raw score is returned untouched
    assert ms._apply_blindspot_floor(20, [{"score": 2.0}], {"kpler_blog": [1]}, 5.0) == 20


def test_floor_never_lowers_raw():
    assert ms._apply_blindspot_floor(70, [], {"kpler_blog": [1]}, 5.0) == 70


# ──────────────────────────────────────────────────────────────────
# FuturesLayer.check_entries — leveraged-long entry gate
# ──────────────────────────────────────────────────────────────────
class _MockBroker:
    def __init__(self):
        self.orders = []

    def place_order(self, symbol, qty, side):
        self.orders.append((symbol, qty, side))
        return {"status": "accepted", "id": "TEST"}


def _make_layer(tmp_path, monkeypatch, signals):
    monkeypatch.setattr(fl, "_get_price", lambda etf: 100.0)
    monkeypatch.setattr(fl, "_POS_FILE", str(tmp_path / "fp.json"))
    broker = _MockBroker()
    layer = fl.FuturesLayer(broker, lambda: 100000.0)
    layer.positions = []
    monkeypatch.setattr(layer, "get_futures_signals", lambda md, st: list(signals))
    return layer, broker


def test_blocks_leveraged_long_when_high_risk(tmp_path, monkeypatch):
    sig = [{"etf": "SSO", "signal_key": "spy_bull", "direction": "buy",
            "confidence": 0.70, "rationale": "test"}]
    layer, broker = _make_layer(tmp_path, monkeypatch, sig)
    opened = layer.check_entries({"risk_score": 50.0}, "bull")
    assert opened == []
    assert broker.orders == []


def test_blocks_tqqq_when_high_risk(tmp_path, monkeypatch):
    sig = [{"etf": "TQQQ", "signal_key": "qqq_bull", "direction": "buy",
            "confidence": 0.68, "rationale": "test"}]
    layer, broker = _make_layer(tmp_path, monkeypatch, sig)
    opened = layer.check_entries({"risk_score": 41.0}, "bull")
    assert opened == []
    assert broker.orders == []


def test_allows_leveraged_long_when_low_risk(tmp_path, monkeypatch):
    sig = [{"etf": "SSO", "signal_key": "spy_bull", "direction": "buy",
            "confidence": 0.70, "rationale": "test"}]
    layer, broker = _make_layer(tmp_path, monkeypatch, sig)
    opened = layer.check_entries({"risk_score": 10.0}, "bull")
    assert len(opened) == 1
    assert broker.orders and broker.orders[0][0] == "SSO"


def test_safe_haven_long_not_blocked_when_high_risk(tmp_path, monkeypatch):
    # GLD (safe haven) must NOT be blocked by the leveraged-long gate
    sig = [{"etf": "GLD", "signal_key": "gold_bull", "direction": "buy",
            "confidence": 0.67, "rationale": "test"}]
    layer, broker = _make_layer(tmp_path, monkeypatch, sig)
    opened = layer.check_entries({"risk_score": 50.0}, "bull")
    assert len(opened) == 1
    assert broker.orders[0][0] == "GLD"


def test_existing_positions_untouched_by_gate(tmp_path, monkeypatch):
    # gate only affects NEW entries; an already-open SSO stays in positions
    layer, broker = _make_layer(tmp_path, monkeypatch, [])
    layer.positions = [{"etf": "SSO", "signal_key": "spy_bull", "qty": 70,
                        "entry_price": 50.0, "entry_date": date.today().isoformat()}]
    opened = layer.check_entries({"risk_score": 50.0}, "bull")
    assert opened == []
    assert any(p["etf"] == "SSO" for p in layer.positions)
