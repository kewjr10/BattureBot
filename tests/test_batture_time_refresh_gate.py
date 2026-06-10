"""
tests/test_batture_time_refresh_gate.py — market-session + signal-refresh gate.

Covers the extended-market session logic that governs when the macro/geo
signal stack (ADS-B, Bluesky, EIA, AIS, Polymarket, Kpler, Reddit,
macro-research) is allowed to refresh. The gate must be open whenever ANY
market the system trades is open, or opening within 30 minutes — driven by the
24/5 forex session, not the US 9:30-16:00 equity session.

All datetimes are ET-anchored (America/New_York) so DST is handled by zoneinfo.
Weekday(): Mon=0 … Sun=6.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import batture_time as bt

_ET = ZoneInfo("America/New_York")


def _et(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=_ET)


# Anchor dates with known weekdays (verified): 2026-06-08 is a Monday.
#   Mon 2026-06-08, Tue 06-09, Wed 06-10, Thu 06-11, Fri 06-12, Sat 06-13, Sun 06-14
MON = (2026, 6, 8)
WED = (2026, 6, 10)
FRI = (2026, 6, 12)
SAT = (2026, 6, 13)
SUN = (2026, 6, 14)


# ── is_fx_open: mirrors forex_bot.forex_market_open ──────────────────────────
def test_fx_open_midweek():
    assert bt.is_fx_open(_et(*WED, 3, 0)) is True      # Wed 03:00 — FX 24h
    assert bt.is_fx_open(_et(*WED, 12, 0)) is True
    assert bt.is_fx_open(_et(*WED, 23, 0)) is True


def test_fx_sunday_open_boundary():
    assert bt.is_fx_open(_et(*SUN, 16, 59)) is False   # before 17:00 -> closed
    assert bt.is_fx_open(_et(*SUN, 17, 0)) is True     # opens exactly 17:00
    assert bt.is_fx_open(_et(*SUN, 23, 0)) is True


def test_fx_friday_close_boundary():
    assert bt.is_fx_open(_et(*FRI, 16, 59)) is True
    assert bt.is_fx_open(_et(*FRI, 17, 0)) is False    # closes exactly 17:00
    assert bt.is_fx_open(_et(*FRI, 18, 0)) is False


def test_fx_saturday_closed_all_day():
    assert bt.is_fx_open(_et(*SAT, 0, 0)) is False
    assert bt.is_fx_open(_et(*SAT, 12, 0)) is False
    assert bt.is_fx_open(_et(*SAT, 23, 59)) is False


# ── is_us_extended_open: 04:00-20:00 ET, Mon-Fri ─────────────────────────────
def test_us_extended_boundaries():
    assert bt.is_us_extended_open(_et(*WED, 3, 59)) is False
    assert bt.is_us_extended_open(_et(*WED, 4, 0)) is True    # pre-market opens
    assert bt.is_us_extended_open(_et(*WED, 9, 30)) is True
    assert bt.is_us_extended_open(_et(*WED, 19, 59)) is True
    assert bt.is_us_extended_open(_et(*WED, 20, 0)) is False  # after-hours closes
    assert bt.is_us_extended_open(_et(*WED, 21, 0)) is False


def test_us_extended_closed_weekend():
    assert bt.is_us_extended_open(_et(*SAT, 10, 0)) is False
    assert bt.is_us_extended_open(_et(*SUN, 10, 0)) is False


# ── signals_should_refresh: the union gate + 30-min pre-open lead ────────────
def test_refresh_open_during_fx_week():
    # Mid-week, even outside US hours (e.g. 02:00 ET) FX is open -> refresh.
    assert bt.signals_should_refresh(_et(*WED, 2, 0)) is True


def test_refresh_us_after_hours_when_fx_open():
    # The motivating case: 16:00 ET, US regular closed but FX still live.
    assert bt.signals_should_refresh(_et(*WED, 16, 0)) is True


def test_refresh_friday_after_fx_close_us_afterhours_covers():
    # Fri 18:00 ET: FX closed at 17:00, but US after-hours open until 20:00.
    assert bt.is_fx_open(_et(*FRI, 18, 0)) is False
    assert bt.signals_should_refresh(_et(*FRI, 18, 0)) is True


def test_refresh_friday_dark_after_2000():
    # Fri 20:00 ET onward: FX closed, US extended closed -> no refresh.
    assert bt.signals_should_refresh(_et(*FRI, 20, 0)) is False
    assert bt.signals_should_refresh(_et(*FRI, 22, 0)) is False


def test_refresh_saturday_dark():
    assert bt.signals_should_refresh(_et(*SAT, 12, 0)) is False


def test_refresh_sunday_pre_open_lead():
    # 30-min lead before Sunday 17:00 FX open.
    assert bt.signals_should_refresh(_et(*SUN, 16, 29)) is False  # 31 min out
    assert bt.signals_should_refresh(_et(*SUN, 16, 30)) is True   # exactly 30 min
    assert bt.signals_should_refresh(_et(*SUN, 16, 45)) is True
    assert bt.signals_should_refresh(_et(*SUN, 17, 0)) is True    # open


def test_refresh_sunday_dark_before_lead():
    assert bt.signals_should_refresh(_et(*SUN, 10, 0)) is False


def test_continuous_window_sun_lead_through_fri_close():
    # Spot-check the continuous Sun 16:30 -> Fri 20:00 window at several points.
    for dt in [
        _et(*SUN, 16, 30), _et(*SUN, 20, 0),
        _et(*MON, 0, 0), _et(*MON, 6, 0),
        _et(*WED, 3, 0), _et(*WED, 16, 0),
        _et(*FRI, 16, 59), _et(*FRI, 17, 0), _et(*FRI, 19, 59),
    ]:
        assert bt.signals_should_refresh(dt) is True, f"expected open at {dt}"
    for dt in [
        _et(*FRI, 20, 0), _et(*SAT, 0, 0), _et(*SAT, 23, 0),
        _et(*SUN, 0, 0), _et(*SUN, 16, 0),
    ]:
        assert bt.signals_should_refresh(dt) is False, f"expected dark at {dt}"
