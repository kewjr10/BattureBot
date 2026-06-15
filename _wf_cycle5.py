"""Cycle 5 — SWING_MAX concurrency sweep on the C1 base (noVF + staged).
C1 is slot-constrained at SWING_MAX=3 and takes only 154 of its 90%-WR signals.
Raising the cap adds SAME-quality trades -> lifts sqrt(trades/yr) without diluting
mu/RMS. Also probes SWING_MIN_SCORE relaxation. Sets module globals per config."""
import _wf_sweep as H
import backtester as bt

NOVF = dict(vol_filter=False, rsi_buy=bt.SWING_RSI_BUY, rsi_sell=bt.SWING_RSI_SELL)
FLAGS = {"staged_exits": True}

def run(shared, label, swing_max, min_score=None):
    sm_saved, ms_saved = bt.SWING_MAX, bt.SWING_MIN_SCORE
    bt.SWING_MAX = swing_max
    if min_score is not None:
        bt.SWING_MIN_SCORE = min_score
    try:
        m_is, m_oos = H.run_config(shared, NOVF, FLAGS)
    finally:
        bt.SWING_MAX, bt.SWING_MIN_SCORE = sm_saved, ms_saved
    return label, m_is, m_oos

CONFIGS = [
    ("G0 SWING_MAX=3 (C1 ref)",   3,  None),
    ("G1 SWING_MAX=5",            5,  None),
    ("G2 SWING_MAX=8",            8,  None),
    ("G3 SWING_MAX=12",          12,  None),
    ("G4 SWING_MAX=20",          20,  None),
    ("G5 MAX=8 minscore=7.0",     8,  7.0),
    ("G6 MAX=12 minscore=7.0",   12,  7.0),
    ("G7 MAX=20 minscore=6.5",   20,  6.5),
]

if __name__ == "__main__":
    shared = H.build_shared_prep()
    results = []
    print("\n" + "=" * 100)
    print("CYCLE 5 — SWING_MAX concurrency sweep on C1 base")
    print("=" * 100)
    for label, sm, ms in CONFIGS:
        lab, m_is, m_oos = run(shared, label, sm, ms)
        results.append((lab, m_is, m_oos))
        H.log(f"DONE {lab}")
        print(f"\n### {lab}")
        print(f"  IS  : {H.fmt(m_is)}")
        print(f"  OOS : {H.fmt(m_oos)}")
    print("\n" + "=" * 100)
    print(f"{'CONFIG':<32} {'OOS Sharpe':>11} {'OOS MDD':>9} {'OOS WR':>8} {'OOS n':>7} {'IS Sh':>7}")
    print("-" * 100)
    for lab, m_is, m_oos in sorted(results, key=lambda x: -x[2]['sharpe']):
        print(f"{lab:<32} {m_oos['sharpe']:>11.2f} {m_oos['max_drawdown_pct']:>8.1f}% "
              f"{m_oos['win_rate']:>7.1f}% {m_oos['n']:>7} {m_is['sharpe']:>7.2f}")
    print("=" * 100)
