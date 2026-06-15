"""
Regression test: contrarian_monitor rolling-3-year cutoff must not crash on a
leap-day as_of.

Bug (kaizen cycle 2): analyst_accuracy / _outlier_stats computed the window
start as ``date(as_of.year - 3, as_of.month, as_of.day)``. When as_of is
Feb 29 (e.g. 2028-02-29), ``as_of.year - 3`` is not a leap year and
``date(2025, 2, 29)`` raises ValueError — crashing the live
contrarian_threshold_bump scoring path once every four years.
"""
import os
import sys
from datetime import date

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from _real_modules import load_real  # noqa: E402

cm = load_real("contrarian_monitor")

LEAP_DAY = date(2028, 2, 29)


def test_analyst_accuracy_no_crash_on_leap_day():
    # Must return the neutral 0.5 (no data) rather than raising ValueError.
    assert cm.analyst_accuracy("nonexistent-analyst", LEAP_DAY) == 0.5


def test_outlier_stats_no_crash_on_leap_day():
    correct, total = cm._outlier_stats("nonexistent-analyst", LEAP_DAY)
    assert (correct, total) == (0, 0)
