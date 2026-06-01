"""
Read-only watchlist signal scorer (research only — places NO orders, modifies NO live files).

For each symbol in watchlist.json, loads its Stooq CSV, runs the canonical
backtester.precompute() to get the 6-signal confluence score (0-10) on the most
recent completed bar, and reports SWING / HOLD trigger status + the key gate values.

This is the same confluence score morning_scan.py uses as its live-equivalent
score. NOTE: the live bot (swing_trading_bot_v2.py) adds a 63-day ROC component
(0-11 scale) and applies contrarian/execution threshold bumps, so live scores may
differ by ~+/-1 pt. Threshold reference = 7.80 (CLAUDE.md effective entry gate).
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import backtester as bt
from morning_scan import _check_swing_row, _check_hold_latest

THRESHOLD = 7.80
WATCH_BAND = 6.0  # report anything >= this as "on the radar"

wl = json.loads((ROOT / "watchlist.json").read_text())
symbols = wl["symbols"]

rows = []
for sym in symbols:
    csv = ROOT / "data" / f"{sym}.csv"
    if not csv.exists():
        rows.append({"sym": sym, "err": "no CSV"})
        continue
    df = pd.read_csv(csv, parse_dates=["Date"]).set_index("Date").sort_index()
    if len(df) < bt.MIN_BARS:
        rows.append({"sym": sym, "err": f"only {len(df)} bars"})
        continue
    try:
        dfp = bt.precompute(df)
    except Exception as e:
        rows.append({"sym": sym, "err": f"precompute: {e}"})
        continue

    last = dfp.iloc[-1]
    asof = dfp.index[-1].date()
    conf = float(last.get("confluence", 0.0))

    swing = _check_swing_row(dfp)
    hold = _check_hold_latest(dfp)

    rows.append({
        "sym": sym,
        "asof": asof,
        "conf": conf,
        "close": float(last["Close"]),
        "adx": float(last.get("ADX", np.nan)),
        "rsi": float(last.get("RSI", np.nan)),
        "bbw": float(last.get("bb_width", np.nan)),
        "pct52": float(last.get("pct52_range", np.nan)),
        "volr": float(last.get("VolRatio", np.nan)),
        "swing": (swing["direction"] if swing else ""),
        "swing_score": (swing["score"] if swing else None),
        "hold": (hold["pattern"] if hold else ""),
        "hold_score": (hold["score"] if hold else None),
    })

ok = [r for r in rows if "err" not in r]
errs = [r for r in rows if "err" in r]
ok.sort(key=lambda r: r["conf"], reverse=True)

print("=" * 96)
print(f"  WATCHLIST SIGNAL SCORER  |  threshold = {THRESHOLD}  |  confluence scale 0-10 (backtester canonical)")
print(f"  Symbols scored: {len(ok)}  |  errors: {len(errs)}")
if ok:
    print(f"  Data as-of (latest CSV bar): {max(r['asof'] for r in ok)}")
print("=" * 96)
print(f"  {'SYM':<6} {'CONF':>5} {'CLOSE':>9} {'ADX':>6} {'RSI':>6} {'BBW':>6} "
      f"{'PCT52':>6} {'VOLR':>6}  {'SWING':<6} {'HOLD':<14}")
print("  " + "-" * 92)
for r in ok:
    flag = ">=THR" if r["conf"] >= THRESHOLD else ("watch" if r["conf"] >= WATCH_BAND else "")
    trig = []
    if r["swing"]:
        trig.append(f"SWING-{r['swing']}({r['swing_score']})")
    if r["hold"]:
        trig.append(f"HOLD-{r['hold']}({r['hold_score']})")
    trig_s = " ".join(trig)
    print(f"  {r['sym']:<6} {r['conf']:>5.2f} {r['close']:>9.2f} {r['adx']:>6.1f} "
          f"{r['rsi']:>6.1f} {r['bbw']:>6.3f} {r['pct52']:>6.2f} {r['volr']:>6.2f}  "
          f"{r['swing']:<6} {(r['hold'] or ''):<14} {flag} {trig_s}")

print("  " + "-" * 92)
above = [r for r in ok if r["conf"] >= THRESHOLD]
watch = [r for r in ok if WATCH_BAND <= r["conf"] < THRESHOLD]
swing_trig = [r for r in ok if r["swing"]]
hold_trig = [r for r in ok if r["hold"]]
print(f"  >= {THRESHOLD} threshold : {', '.join(r['sym'] for r in above) or '(none)'}")
print(f"  watch {WATCH_BAND}-{THRESHOLD}  : {', '.join(r['sym'] for r in watch) or '(none)'}")
print(f"  SWING triggers   : {', '.join(r['sym']+'/'+r['swing'] for r in swing_trig) or '(none)'}")
print(f"  HOLD triggers    : {', '.join(r['sym'] for r in hold_trig) or '(none)'}")
if errs:
    print(f"  errors           : {', '.join(r['sym']+': '+r['err'] for r in errs)}")
print("=" * 96)
