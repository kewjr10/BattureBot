"""
batture_time.py - Shared time-of-day mode detection.

Two modes for BattureBot agents:
- Market hours: 9:30am-4:00pm ET, Mon-Fri. Live trading window.
- Off-peak: 22:00-06:00 ET (any day). Overnight research / API off-peak.

Between 16:00 and 22:00 ET on weekdays the system is in "after-hours" mode
(neither market hours nor off-peak). Weekend daytime is also "after-hours".
Agents fall back to their default queue in that window.

All checks are ASCII-only, stdlib-only, and safe to import from any module.
"""

from datetime import datetime, time, timedelta

try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:
    _ET = None


# Market session boundaries (US equities regular session)
MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(16, 0)

# Off-peak research window
OFF_PEAK_START = time(22, 0)
OFF_PEAK_END = time(6, 0)


def now_et() -> datetime:
    """Return current time in America/New_York. Falls back to naive local
    time if zoneinfo is unavailable (Windows without tzdata)."""
    if _ET is not None:
        return datetime.now(_ET)
    return datetime.now()


def is_weekend(dt: datetime = None) -> bool:
    dt = dt or now_et()
    return dt.weekday() >= 5


def is_market_hours(dt: datetime = None) -> bool:
    """True during US equities regular session: 9:30-16:00 ET, Mon-Fri."""
    dt = dt or now_et()
    if is_weekend(dt):
        return False
    t = dt.time()
    return MARKET_OPEN <= t < MARKET_CLOSE


def is_off_peak(dt: datetime = None) -> bool:
    """True during overnight research window: 22:00-06:00 ET, any day.

    The window wraps midnight, so we check 'after 22:00 OR before 06:00'.
    """
    dt = dt or now_et()
    t = dt.time()
    return t >= OFF_PEAK_START or t < OFF_PEAK_END


# ─────────────────────────────────────────────────────────────────────────────
# Extended market sessions (FX + global equities) — signal-refresh availability
# ─────────────────────────────────────────────────────────────────────────────
# The macro/geo signal stack (ADS-B, Bluesky, EIA, AIS, Polymarket, Kpler,
# Reddit, macro-research) feeds the 24/5 forex bot as well as the US equity
# bots. Those signals must stay fresh whenever ANY market the system trades is
# open, plus a 30-minute pre-open lead — NOT only during the US 9:30-16:00
# regular session. A geo-signal going stale at 16:00 ET because US equities
# closed is unacceptable while FX and Asian markets are still live.
#
# Session map (all ET; DST handled by now_et's ZoneInfo anchor):
#   FX             : Sun 17:00 -> Fri 17:00, continuous (mirrors forex_bot.forex_market_open)
#   US extended    : 04:00-20:00 ET, Mon-Fri (pre-market 04:00 through after-hours 20:00)
#   Asian equities : Tokyo 09:00-15:00 JST  == ~Sun/wk 19:00-02:00 ET  -> inside FX window
#   Euro equities  : London 08:00-16:30 LON == wk 03:00-11:30 ET       -> inside FX window
# Asian + European sessions fall entirely within the FX window on weekdays, so
# the FX + US-extended union already covers them; we deliberately do NOT model
# their separate holiday calendars (extra failure surface, zero added coverage).
#
# NOTE: forex_bot.forex_market_open is the canonical FX-session source and is a
# live order path (coordinator sign-off to edit). is_fx_open below mirrors it
# exactly; if FX hours ever change, update both — or consolidate via sign-off.

FX_WEEK_OPEN      = time(17, 0)   # Sunday 17:00 ET — FX week opens
FX_WEEK_CLOSE     = time(17, 0)   # Friday 17:00 ET — FX week closes
US_EXT_OPEN       = time(4, 0)    # US pre-market start
US_EXT_CLOSE      = time(20, 0)   # US after-hours end
PRE_OPEN_LEAD_MIN = 30            # refresh this many minutes before a session opens


def is_fx_open(dt: datetime = None) -> bool:
    """True when the FX market is open: Sun 17:00 ET -> Fri 17:00 ET.

    Mirrors forex_bot.forex_market_open exactly so the two never diverge.
    Closed all day Saturday, Friday after 17:00, and Sunday before 17:00.
    """
    dt = dt or now_et()
    wd = dt.weekday()                 # Mon=0 … Sun=6
    t = dt.time()
    if wd == 5:                       # Saturday — closed
        return False
    if wd == 6:                       # Sunday — opens 17:00 ET
        return t >= FX_WEEK_OPEN
    if wd == 4:                       # Friday — closes 17:00 ET
        return t < FX_WEEK_CLOSE
    return True                       # Mon–Thu — open 24h


def is_us_extended_open(dt: datetime = None) -> bool:
    """True during the US extended equity session: 04:00-20:00 ET, Mon-Fri.

    Spans pre-market (from 04:00), the regular 9:30-16:00 session, and
    after-hours (to 20:00). Notably covers Fri 17:00-20:00 after FX closes.
    """
    dt = dt or now_et()
    if dt.weekday() >= 5:             # weekend — US equities closed
        return False
    return US_EXT_OPEN <= dt.time() < US_EXT_CLOSE


def is_any_market_open(dt: datetime = None) -> bool:
    """True when any market the system trades (FX or US equities) is open."""
    dt = dt or now_et()
    return is_fx_open(dt) or is_us_extended_open(dt)


def signals_should_refresh(dt: datetime = None) -> bool:
    """True when macro/geo signals should be refreshed.

    Gate: ANY market open, OR opening within PRE_OPEN_LEAD_MIN minutes. This is
    the availability window the 24/5 forex bot and the US equity bots share, so
    signal sources never go stale while a market they feed is live.

    Net window: Sunday 16:30 ET -> Friday 20:00 ET, continuous. Dark from
    Friday 20:00 to Sunday 16:30 (no market open, none opening within 30 min).
    """
    dt = dt or now_et()
    if is_any_market_open(dt):
        return True
    # Pre-open lead: closed now, but a session opens within the lead window.
    return is_any_market_open(dt + timedelta(minutes=PRE_OPEN_LEAD_MIN))


def current_mode(dt: datetime = None) -> str:
    """Return one of: 'market_hours', 'off_peak', 'after_hours'.

    Useful for agent prompt routing and for logging.
    """
    dt = dt or now_et()
    if is_market_hours(dt):
        return "market_hours"
    if is_off_peak(dt):
        return "off_peak"
    return "after_hours"


if __name__ == "__main__":
    n = now_et()
    print(f"now_et:         {n.isoformat()}")
    print(f"is_weekend:     {is_weekend(n)}")
    print(f"is_market_hours:{is_market_hours(n)}")
    print(f"is_off_peak:    {is_off_peak(n)}")
    print(f"current_mode:   {current_mode(n)}")
    print(f"is_fx_open:     {is_fx_open(n)}")
    print(f"is_us_ext_open: {is_us_extended_open(n)}")
    print(f"any_market_open:{is_any_market_open(n)}")
    print(f"should_refresh: {signals_should_refresh(n)}")
