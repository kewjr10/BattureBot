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

from datetime import datetime, time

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
