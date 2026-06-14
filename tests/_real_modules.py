"""Load production modules fresh from disk, bypassing the MagicMock stubs that
``test_batturebot.py`` installs into ``sys.modules`` at collection time.

``test_batturebot.py`` (at module level, executed during pytest *collection*)
does ``sys.modules['macro_sentinel'] = <stub>``, ``sys.modules['futures_layer']
= <stub>`` and similar for a dozen modules, and never restores them. Because
collection imports every test module before any test runs, those stubs are
present for the entire session regardless of test execution order. Any sibling
test that does a plain ``import macro_sentinel`` then receives the stub and
fails — ``AttributeError`` on real attributes (the stub only carries a couple
of MagicMock'd names) or MagicMock'd classes where real ones are expected.

This module re-execs the genuine ``.py`` under a private module name so the
caller gets the real implementation no matter what is parked in
``sys.modules`` under the public name. It mirrors the inline loader already
used by ``test_firms_strategic_xref.py`` and ``test_macro_sentinel_bluesky.py``,
centralised so the six remaining victim files don't each duplicate it.
"""

import importlib.util
import os
import sys
import types
from unittest.mock import MagicMock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Names production modules read from ``config`` at import time. In the full
# suite ``test_batturebot.py`` swaps ``sys.modules['config']`` for a thin stub
# that lacks most of these, so a fresh disk-load would explode at import. We
# enrich whatever config object is present (real or stub) with benign defaults
# for any missing names — never overwriting real values.
_CONFIG_NAMES = {
    "FINNHUB_API_KEY": "",
    "REDDIT_CLIENT_ID": "",
    "REDDIT_CLIENT_SECRET": "",
    "REDDIT_USER_AGENT": "BattureBot-test",
    "REDDIT_SUBREDDITS": [],
    "MACRO_RISK_HALT": 80,
    "MACRO_RISK_CLOSE": 95,
    "AIS_API_KEY": "",
    "ADSB_API_KEY": "",
    "ACLED_EMAIL": "",
    "ACLED_PASSWORD": "",
    "EIA_API_KEY": "",
    "FRED_API_KEY": "",
    "CLOUDFLARE_API_TOKEN": "",
    "UNUSUAL_WHALES_API_KEY": "",
}


def ensure_config():
    """Make ``sys.modules['config']`` carry every name production code reads."""
    cfg = sys.modules.get("config")
    if cfg is None:
        cfg = types.ModuleType("config")
        sys.modules["config"] = cfg
    for name, default in _CONFIG_NAMES.items():
        if not hasattr(cfg, name):
            setattr(cfg, name, default)
    if "notifier" not in sys.modules:
        notif = types.ModuleType("notifier")
        notif.SlackAlerter = MagicMock()
        notif.send_alert = MagicMock()
        sys.modules["notifier"] = notif


_cache: dict[str, types.ModuleType] = {}


def load_real(modname: str) -> types.ModuleType:
    """Exec ``<modname>.py`` from the repo root under a private alias.

    Cached so repeated calls (and multiple test files) share one instance,
    keeping ``patch.object`` targets consistent. Does NOT touch the public
    ``sys.modules[modname]`` entry, so it never re-pollutes other tests.
    """
    if modname in _cache:
        return _cache[modname]
    ensure_config()
    path = os.path.join(_REPO_ROOT, modname + ".py")
    spec = importlib.util.spec_from_file_location(f"{modname}_real_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _cache[modname] = mod
    return mod
