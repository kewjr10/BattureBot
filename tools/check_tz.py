"""
tools/check_tz.py — Detect host timezone offset and warn if wrong for US Eastern DST.

Windows hosts running at fixed UTC-0500 (no DST) cause all schedule.py jobs
to fire ~1h early in summer (EDT is UTC-0400).  This script detects the
mismatch and prints clear remediation steps.

Can be run standalone or imported by premarket_check.py.

    python tools/check_tz.py          # prints diagnostic + exit code 0/1
    from tools.check_tz import check_tz  # returns (ok: bool, message: str)
"""

import datetime
import sys


def check_tz() -> tuple:
    """Return (ok, message) for the host timezone vs Eastern DST expectation.

    ok=True  if the offset matches what Eastern (with DST) should be right now.
    ok=False if the offset is fixed -0500 year-round (no DST configured).
    """
    now = datetime.datetime.now()
    utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    offset_seconds = (now - utc).total_seconds()
    offset_hours = offset_seconds / 3600

    # Determine what Eastern SHOULD be right now
    # US Eastern: EST = UTC-5, EDT = UTC-4
    # DST runs from second Sunday of March to first Sunday of November
    year = now.year
    # Second Sunday of March
    march1 = datetime.date(year, 3, 1)
    dst_start = march1 + datetime.timedelta(days=(6 - march1.weekday()) % 7 + 7)
    # First Sunday of November
    nov1 = datetime.date(year, 11, 1)
    dst_end = nov1 + datetime.timedelta(days=(6 - nov1.weekday()) % 7)

    today = now.date()
    is_dst_period = dst_start <= today < dst_end
    expected_offset = -4.0 if is_dst_period else -5.0
    period_name = "EDT (UTC-4)" if is_dst_period else "EST (UTC-5)"

    actual_offset_str = f"UTC{offset_hours:+.1f}"

    if abs(offset_hours - expected_offset) < 0.25:
        return True, (
            f"TZ OK: host offset {actual_offset_str} matches {period_name}"
        )

    # Common failure: fixed -0500 during DST
    if is_dst_period and abs(offset_hours - (-5.0)) < 0.25:
        return False, (
            f"TZ MISMATCH: host offset is UTC-5 (EST) but today is DST period — "
            f"should be {period_name}. "
            f"schedule.py jobs will fire ~1h early.\n"
            f"FIX: Set Windows timezone to 'Eastern Time (US & Canada)' which "
            f"auto-adjusts for DST.\n"
            f"  1. Settings > Time & Language > Date & Time\n"
            f"  2. Set timezone to '(UTC-05:00) Eastern Time (US & Canada)'\n"
            f"  3. Enable 'Adjust for daylight saving time automatically'\n"
            f"  4. Restart BattureBot after changing"
        )

    return False, (
        f"TZ MISMATCH: host offset {actual_offset_str}, expected {period_name}. "
        f"Set Windows timezone to 'Eastern Time (US & Canada)' with DST enabled."
    )


def main():
    ok, message = check_tz()
    print(message)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
