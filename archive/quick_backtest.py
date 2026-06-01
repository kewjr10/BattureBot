"""Run backtester against watchlist-only universe for speed."""
import json, sys, os
sys.path.insert(0, '/sessions/vigilant-magical-bell/mnt/BattureBot')

# Monkey-patch glob to only return watchlist CSVs
import glob as _glob_mod
_orig_glob = _glob_mod.glob

with open('/sessions/vigilant-magical-bell/mnt/BattureBot/watchlist.json') as f:
    _wl = json.load(f)['symbols']
_wl_set = set(s.upper() for s in _wl) | {'SPY'}  # SPY needed for regime

def _patched_glob(pattern, **kw):
    results = _orig_glob(pattern, **kw)
    if 'data' in pattern and '.csv' in pattern:
        results = [r for r in results if any(
            os.path.basename(r).upper().startswith(s + '.') or
            os.path.basename(r).upper().startswith(s + '_')
            for s in _wl_set
        )]
    return results

_glob_mod.glob = _patched_glob

import backtester
