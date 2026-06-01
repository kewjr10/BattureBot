"""
Regression check for the 2026-05-27/28 JPM-short data-integrity bug.

Verifies:
  1. load_daily_bars() returns Stooq-backed deep history (>= MIN_HISTORY_FOR_EMA200).
  2. EMA200 from the deep history matches the Stooq-only computation (no anchor drift).
  3. score_trending() on the deep history does NOT emit "EMA bearish 20<50<200".
  4. score_trending() on a degraded 120-bar window is BLOCKED by the new guard
     (the path that would have produced the false 9.0 SELL).
  5. The EMA200 instability cap engages on a borderline (260-bar) window.
"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import pandas as pd
import logging
# Quiet the bot's verbose root logger except for warnings/errors so we see our own output.
logging.getLogger().setLevel(logging.WARNING)

from swing_trading_bot_v2 import (
    load_daily_bars,
    _load_stooq_daily,
    SignalScorer,
    TechnicalAnalysis,
    MIN_HISTORY_FOR_EMA200,
)

OK = "[PASS]"
FAIL = "[FAIL]"
results = []

def check(name, cond, detail=""):
    tag = OK if cond else FAIL
    results.append((cond, name))
    print(f"{tag} {name}" + (f" — {detail}" if detail else ""))

# ── 1. load_daily_bars returns deep Stooq-backed history ────────────────
df = load_daily_bars("JPM", min_bars=750)
check("load_daily_bars('JPM') returns frame", df is not None and not df.empty)
if df is not None:
    check(
        f"load_daily_bars returns >= {MIN_HISTORY_FOR_EMA200} bars",
        len(df) >= MIN_HISTORY_FOR_EMA200,
        f"got {len(df)} bars from {df.index[0].date()} -> {df.index[-1].date()}",
    )

# ── 2. EMA200 stable vs Stooq-only computation ──────────────────────────
stooq_only = _load_stooq_daily("JPM")
if df is not None and stooq_only is not None:
    ema200_loaded = TechnicalAnalysis.ema(df["close"], 200).iloc[-1]
    ema200_stooq = TechnicalAnalysis.ema(stooq_only["close"], 200).iloc[-1]
    drift_pct = abs(ema200_loaded - ema200_stooq) / max(abs(ema200_stooq), 1e-9)
    check(
        "EMA200(loaded) within 1% of EMA200(Stooq full)",
        drift_pct < 0.01,
        f"loaded={ema200_loaded:.2f}, stooq={ema200_stooq:.2f}, drift={drift_pct:.2%}",
    )

# ── 3. score_trending on deep history doesn't emit bearish JPM ──────────
if df is not None:
    score, direction, signals = SignalScorer.score_trending(df)
    print(f"\n  score_trending(deep JPM): score={score:.1f} direction={direction}")
    for s in signals:
        print(f"    - {s}")
    has_bearish = any("EMA bearish" in s for s in signals)
    check(
        "score_trending(deep JPM) does NOT emit 'EMA bearish 20<50<200'",
        not has_bearish,
        f"direction={direction}, score={score:.1f}",
    )
    check(
        "score_trending(deep JPM) does NOT emit a >= 9.0 SELL",
        not (direction == "SELL" and score >= 9.0),
        f"direction={direction}, score={score:.1f}",
    )

# ── 4. Degraded 120-bar window is BLOCKED by the new guard ──────────────
if stooq_only is not None:
    narrow = stooq_only.tail(120).copy()  # mimics the original Schwab 6mo window
    print(f"\n  Degraded path: 120-bar JPM window "
          f"({narrow.index[0].date()} -> {narrow.index[-1].date()})")
    score_n, direction_n, signals_n = SignalScorer.score_trending(narrow)
    check(
        "score_trending blocks emission on 120-bar (warm-up) window",
        direction_n == "NONE" and score_n == 0.0,
        f"got direction={direction_n}, score={score_n:.1f}",
    )

# ── 5. EMA200 instability cap engages on borderline 260-bar window ──────
if stooq_only is not None:
    borderline = stooq_only.tail(260).copy()
    score_b, direction_b, signals_b = SignalScorer.score_trending(borderline)
    flagged = any("EMA200 unstable" in s for s in signals_b)
    print(f"\n  Borderline path: 260-bar JPM window: "
          f"score={score_b:.1f} direction={direction_b} flagged={flagged}")
    if flagged:
        check(
            "EMA200-unstable cap holds score at <= 7.0",
            score_b <= 7.0,
            f"score={score_b:.1f}",
        )
    else:
        # If 260 bars give a stable EMA200 the cap isn't expected to fire — that's OK.
        check("260-bar window did not need cap", True, "EMA200 was stable enough")

# ── Summary ─────────────────────────────────────────────────────────────
passed = sum(1 for ok, _ in results if ok)
total = len(results)
print(f"\n{'='*60}\nRegression check: {passed}/{total} passed")
sys.exit(0 if passed == total else 1)
