"""Read-only ad-hoc scorer for the Hormuz cascade brief. Places no orders, modifies no live files."""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import backtester as bt
from morning_scan import _check_swing_row, _check_hold_latest

THRESHOLD = 7.80
TARGETS = ["XOM","CVX","VLO","PSX","MPC","EQT","LYB","DOW","CF","MOS",
           "CAG","GIS","CPB","MCD","YUM","CCL","FSLR","ALB","NEE"]

rows = []
for sym in TARGETS:
    csv = ROOT / "data" / f"{sym}.csv"
    if not csv.exists():
        rows.append({"sym": sym, "err": "no CSV"}); continue
    df = pd.read_csv(csv, parse_dates=["Date"]).set_index("Date").sort_index()
    if len(df) < bt.MIN_BARS:
        rows.append({"sym": sym, "err": f"only {len(df)} bars"}); continue
    try:
        dfp = bt.precompute(df)
    except Exception as e:
        rows.append({"sym": sym, "err": f"precompute: {e}"}); continue
    last = dfp.iloc[-1]
    swing = _check_swing_row(dfp)
    hold = _check_hold_latest(dfp)
    rows.append({
        "sym": sym, "asof": dfp.index[-1].date(),
        "conf": float(last.get("confluence", 0.0)),
        "close": float(last["Close"]),
        "adx": float(last.get("ADX", np.nan)),
        "rsi": float(last.get("RSI", np.nan)),
        "volr": float(last.get("VolRatio", np.nan)),
        "pct52": float(last.get("pct52_range", np.nan)),
        "swing": (swing["direction"] if swing else ""),
        "swing_score": (swing["score"] if swing else None),
        "hold": (hold["pattern"] if hold else ""),
        "hold_score": (hold["score"] if hold else None),
    })

ok = [r for r in rows if "err" not in r]
errs = [r for r in rows if "err" in r]
ok.sort(key=lambda r: r["conf"], reverse=True)
print(f"{'SYM':<6}{'CONF':>6}{'CLOSE':>10}{'ADX':>7}{'RSI':>7}{'VOLR':>7}{'PCT52':>7}  SWING / HOLD")
print("-"*78)
for r in ok:
    flag = ">=THR" if r["conf"] >= THRESHOLD else ("watch" if r["conf"] >= 6.0 else "")
    trig = []
    if r["swing"]: trig.append(f"SWING-{r['swing']}({r['swing_score']})")
    if r["hold"]: trig.append(f"HOLD-{r['hold']}({r['hold_score']})")
    print(f"{r['sym']:<6}{r['conf']:>6.2f}{r['close']:>10.2f}{r['adx']:>7.1f}{r['rsi']:>7.1f}"
          f"{r['volr']:>7.2f}{r['pct52']:>7.2f}  {flag} {' '.join(trig)}")
print("-"*78)
if ok: print("data as-of:", max(r['asof'] for r in ok))
if errs: print("errors:", ", ".join(f"{r['sym']}:{r['err']}" for r in errs))
