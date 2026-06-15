"""Reproduce the official walk-forward baseline (mission verification).
Calls backtester.run_walkforward_comparison() which writes edge_expansion_results.txt.
Times the run so we know the cost of one full WF cycle."""
import time, sys
t0 = time.time()
import backtester as bt
print(f"[import done {time.time()-t0:.1f}s]", flush=True)
bt.run_walkforward_comparison()
print(f"[WF complete {time.time()-t0:.1f}s total]", flush=True)
