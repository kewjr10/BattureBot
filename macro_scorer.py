"""
macro_scorer.py -- Macro thesis confidence scoring layer.

Produces a macro_score for each registered thesis using objective,
verifiable inputs (EIA, FRED, GDELT, yfinance, user-controlled overrides).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
THESES_PATH = os.path.join(_REPO_ROOT, "data", "macro_theses.json")
OVERRIDES_PATH = os.path.join(_REPO_ROOT, "data", "macro_overrides.json")
SCORE_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "macro_score_cache.json")
PRICE_HISTORY_PATH = os.path.join(_REPO_ROOT, "data", "macro_price_history.json")
CEASEFIRE_SOURCES_PATH = os.path.join(_REPO_ROOT, "data", "ceasefire_sources.json")
CEASEFIRE_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "ceasefire_cache.json")
FIRMS_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "firms_cache.json")
AIS_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "ais_cache.json")

SCORE_CACHE_TTL_SECONDS = 4 * 3600
CEASEFIRE_TTL_SECONDS = 3600
FIRMS_TTL_SECONDS = 12 * 3600
AIS_TTL_SECONDS = 6 * 3600
NOISE_DIP_PRICE_DROP_PCT = 5.0
NOISE_DIP_SCORE_STABILITY = 1.5

OPERATIONAL_CRITERIA = frozenset({
    "ais_tanker_transit",
    "firms_refinery_activity",
    "maritime_insurance_drop",
})


def size_modifier_for_score(score: Optional[float], entry_threshold: Optional[float] = None) -> float:
    if score is None:
        return 1.0
    if entry_threshold is not None and entry_threshold > 0:
        if score >= 1.6 * entry_threshold:
            return 1.0
        if score >= 1.2 * entry_threshold:
            return 0.75
        if score >= entry_threshold:
            return 0.5
        return 0.0
    if score >= 8.0:
        return 1.0
    if score >= 6.0:
        return 0.75
    if score >= 5.0:
        return 0.5
    return 0.0


def load_theses() -> Dict[str, dict]:
    try:
        with open(THESES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        logger.error(f"macro_theses.json malformed: {e}")
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_")}


_DEFAULT_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "hormuz_structural": {
        "no_verified_ceasefire": 0,
        "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "note": "Set to 1 only when both US and Iran publicly confirm a deal.",
    }
}


def load_user_overrides() -> Dict[str, Dict[str, Any]]:
    if not os.path.exists(OVERRIDES_PATH):
        os.makedirs(os.path.dirname(OVERRIDES_PATH), exist_ok=True)
        with open(OVERRIDES_PATH, "w", encoding="utf-8") as f:
            json.dump(_DEFAULT_OVERRIDES, f, indent=2)
        return dict(_DEFAULT_OVERRIDES)
    try:
        with open(OVERRIDES_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        logger.error(f"macro_overrides.json malformed ({e}); falling back to safe defaults")
        return dict(_DEFAULT_OVERRIDES)


def _load_score_cache() -> Dict[str, dict]:
    if not os.path.exists(SCORE_CACHE_PATH):
        return {}
    try:
        with open(SCORE_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_score_cache(cache: Dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(SCORE_CACHE_PATH), exist_ok=True)
    try:
        with open(SCORE_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, default=str)
    except OSError as e:
        logger.warning(f"Could not write score cache: {e}")


def cache_score(thesis_key: str, result: dict) -> None:
    cache = _load_score_cache()
    entry = dict(result)
    entry["cached_at"] = time.time()
    cache[thesis_key] = entry
    _save_score_cache(cache)


def _get_cached_score(thesis_key: str) -> Optional[dict]:
    cache = _load_score_cache()
    entry = cache.get(thesis_key)
    if entry is None:
        return None
    if (time.time() - entry.get("cached_at", 0)) <= SCORE_CACHE_TTL_SECONDS:
        return entry
    return None


def _get_last_known_good(thesis_key: str) -> Optional[dict]:
    return _load_score_cache().get(thesis_key)


def _load_price_history() -> Dict[str, List[Dict[str, Any]]]:
    if not os.path.exists(PRICE_HISTORY_PATH):
        return {}
    try:
        with open(PRICE_HISTORY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_price_history(history: Dict[str, List[Dict[str, Any]]]) -> None:
    os.makedirs(os.path.dirname(PRICE_HISTORY_PATH), exist_ok=True)
    try:
        with open(PRICE_HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=2, default=str)
    except OSError:
        pass


def _record_price(ticker: str, close: float) -> None:
    history = _load_price_history()
    entries = history.get(ticker, [])
    entries.append({"ts": time.time(), "close": float(close)})
    history[ticker] = entries[-30:]
    _save_price_history(history)


def _fetch_yfinance_close(symbol: str, period: str = "90d") -> Tuple[Optional[float], Optional[float], bool]:
    try:
        import yfinance as yf
        df = yf.download(symbol, period=period, progress=False, auto_adjust=False)
        if df is None or df.empty:
            return None, None, False
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            close = df["Close"].iloc[:, 0]
        else:
            close = df["Close"]
        latest = float(close.iloc[-1])
        ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
        return latest, ema50, True
    except Exception as e:
        logger.warning(f"yfinance fetch failed for {symbol}: {e}")
        return None, None, False


def _fetch_eia_spr_inventory() -> Tuple[Optional[float], bool]:
    try:
        from config import EIA_API_KEY
    except ImportError:
        return None, False
    if not EIA_API_KEY:
        return None, False
    try:
        import requests
        resp = requests.get(
            "https://api.eia.gov/v2/petroleum/stoc/wstk/data/",
            params=[
                ("api_key", EIA_API_KEY),
                ("frequency", "weekly"),
                ("data[0]", "value"),
                ("facets[series][]", "WCSSTUS1"),
                ("sort[0][column]", "period"),
                ("sort[0][direction]", "desc"),
                ("length", 1),
            ],
            timeout=15,
        )
        if resp.status_code != 200:
            return None, False
        rows = resp.json().get("response", {}).get("data", [])
        if not rows:
            return None, False
        return float(rows[0]["value"]), True
    except Exception as e:
        logger.warning(f"EIA SPR fetch failed: {e}")
        return None, False


_GDELT_HORMUZ_QUERY = 'Hormuz OR Iran OR "Strait of Hormuz" OR Bandar OR IRGC'


def _fetch_gdelt_conflict_count(query: str = _GDELT_HORMUZ_QUERY, hours_back: int = 168) -> Tuple[Optional[int], bool]:
    try:
        import requests
        resp = requests.get(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={"query": query, "mode": "timelinevol", "format": "json", "timespan": f"{hours_back}h"},
            timeout=15,
        )
        if resp.status_code != 200:
            return None, False
        timeline = resp.json().get("timeline", [])
        if not timeline:
            return 0, True
        total = 0
        for bucket in timeline[0].get("data", []):
            try:
                total += float(bucket.get("value", 0))
            except (TypeError, ValueError):
                continue
        return int(total), True
    except Exception as e:
        logger.warning(f"GDELT conflict-count fetch failed: {e}")
        return None, False


_TANKER_BASKET = ("FRO", "STNG", "DHT")


def _generic_cache_get(path: str, ttl: int) -> Optional[dict]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            entry = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(entry, dict):
        return None
    if (time.time() - float(entry.get("cached_at", 0))) <= ttl:
        return entry
    return None


def _generic_cache_set(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    out = dict(payload)
    out["cached_at"] = time.time()
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, default=str)
    except OSError as e:
        logger.warning(f"Could not write cache {path}: {e}")


def _fetch_tanker_basket() -> Tuple[Optional[float], Optional[float], bool]:
    try:
        import yfinance as yf
        closes: List[float] = []
        means: List[float] = []
        for symbol in _TANKER_BASKET:
            df = yf.download(symbol, period="90d", progress=False, auto_adjust=False)
            if df is None or df.empty:
                continue
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                series = df["Close"].iloc[:, 0]
            else:
                series = df["Close"]
            closes.append(float(series.iloc[-1]))
            means.append(float(series.tail(30).mean()))
        if not closes:
            return None, None, False
        return (sum(closes) / len(closes), sum(means) / len(means), True)
    except Exception as e:
        logger.warning(f"tanker-basket fetch failed: {e}")
        return None, None, False


def _fetch_ais_transit() -> Tuple[Optional[Dict[str, Any]], bool]:
    cached = _generic_cache_get(AIS_CACHE_PATH, AIS_TTL_SECONDS)
    if cached is not None:
        return cached, True
    basket_close, basket_30d_mean, ok = _fetch_tanker_basket()
    if not ok or basket_close is None or basket_30d_mean is None:
        return None, False
    disruption_active = basket_close > basket_30d_mean
    payload: Dict[str, Any] = {
        "mode": "tanker_basket_proxy",
        "basket_close": round(basket_close, 4),
        "basket_30d_mean": round(basket_30d_mean, 4),
        "disruption_active": bool(disruption_active),
        "ratio_vs_baseline": round(basket_close / basket_30d_mean, 4) if basket_30d_mean else None,
    }
    _generic_cache_set(AIS_CACHE_PATH, payload)
    return payload, True


def _fetch_maritime_insurance() -> Tuple[Optional[Dict[str, Any]], bool]:
    cached = _generic_cache_get(AIS_CACHE_PATH, AIS_TTL_SECONDS)
    if cached is None or "basket_close" not in cached:
        basket_close, basket_30d_mean, ok = _fetch_tanker_basket()
        if not ok or basket_close is None or basket_30d_mean is None:
            return None, False
    else:
        basket_close = float(cached["basket_close"])
        basket_30d_mean = float(cached["basket_30d_mean"])
    try:
        import yfinance as yf
        wow_changes: List[float] = []
        for symbol in _TANKER_BASKET:
            df = yf.download(symbol, period="60d", progress=False, auto_adjust=False)
            if df is None or df.empty:
                continue
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                series = df["Close"].iloc[:, 0]
            else:
                series = df["Close"]
            if len(series) < 14:
                continue
            this_week = float(series.tail(7).mean())
            prev_week = float(series.iloc[-14:-7].mean())
            if prev_week > 0:
                wow_changes.append((this_week - prev_week) / prev_week)
        if not wow_changes:
            return None, False
        avg_wow = sum(wow_changes) / len(wow_changes)
    except Exception as e:
        logger.warning(f"maritime-insurance proxy fetch failed: {e}")
        return None, False
    payload = {
        "mode": "tanker_basket_proxy",
        "avg_wow_change": round(avg_wow, 4),
        "basket_close": round(basket_close, 4),
        "basket_30d_mean": round(basket_30d_mean, 4),
        "premium_collapsing": avg_wow <= -0.20,
    }
    return payload, True


_FIRMS_BBOXES: Dict[str, Tuple[float, float, float, float]] = {
    "abadan_bandar_imam": (48.2, 30.2, 48.6, 30.5),
    "bandar_abbas":       (56.1, 27.1, 56.5, 27.3),
    "ras_tanura":         (50.0, 26.5, 50.4, 26.8),
}
_FIRMS_BASELINE_90D_MEAN = 30.0


def _fetch_firms_refinery_count() -> Tuple[Optional[Dict[str, Any]], bool]:
    cached = _generic_cache_get(FIRMS_CACHE_PATH, FIRMS_TTL_SECONDS)
    if cached is not None:
        return cached, True
    try:
        from config import FIRMS_API_KEY as _cfg_key  # type: ignore[attr-defined]
        firms_key = _cfg_key
    except (ImportError, AttributeError):
        firms_key = ""
    if not firms_key:
        logger.warning("FIRMS_API_KEY not configured; firms_refinery_activity will degrade")
        return None, False
    try:
        import requests
        by_bbox: Dict[str, int] = {}
        total = 0
        for name, (min_lon, min_lat, max_lon, max_lat) in _FIRMS_BBOXES.items():
            bbox_str = f"{min_lon},{min_lat},{max_lon},{max_lat}"
            url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{firms_key}/VIIRS_SNPP_NRT/{bbox_str}/1"
            resp = requests.get(url, timeout=20)
            if resp.status_code != 200:
                continue
            lines = [ln for ln in resp.text.strip().splitlines() if ln]
            count = max(0, len(lines) - 1)
            by_bbox[name] = count
            total += count
    except Exception as e:
        logger.warning(f"FIRMS fetch failed: {e}")
        return None, False
    payload = {
        "total_count": total,
        "by_bbox": by_bbox,
        "baseline_90d_mean": _FIRMS_BASELINE_90D_MEAN,
        "ratio_vs_baseline": round(total / _FIRMS_BASELINE_90D_MEAN, 4) if _FIRMS_BASELINE_90D_MEAN > 0 else None,
        "activity_suppressed": total < (_FIRMS_BASELINE_90D_MEAN * 0.4),
    }
    _generic_cache_set(FIRMS_CACHE_PATH, payload)
    return payload, True


def _load_ceasefire_sources(thesis_key: str) -> Optional[dict]:
    if not os.path.exists(CEASEFIRE_SOURCES_PATH):
        return None
    try:
        with open(CEASEFIRE_SOURCES_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except json.JSONDecodeError as e:
        logger.error(f"ceasefire_sources.json malformed: {e}")
        return None
    block = cfg.get(thesis_key)
    if not block:
        logger.warning(f"ceasefire_sources has no entry for thesis '{thesis_key}'")
        return None
    return block


def _terms_match(text: str, query_terms: List[str], context_terms: List[str]) -> bool:
    if not text:
        return False
    t = text.lower()
    if not any(qt.lower() in t for qt in query_terms):
        return False
    if not any(ct.lower() in t for ct in context_terms):
        return False
    return True


def _rss_source_confirms_ceasefire(
    rss_url: str,
    query_terms: List[str],
    context_terms: List[str],
    fallback_url: Optional[str] = None,
    max_items: int = 50,
) -> bool:
    import xml.etree.ElementTree as ET
    try:
        import requests
    except ImportError:
        return False
    for url in (rss_url, fallback_url):
        if not url:
            continue
        try:
            resp = requests.get(url, timeout=15, headers={"User-Agent": "BattureBot/1.0"})
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
        except Exception as e:
            logger.debug(f"RSS fetch/parse failed for {url}: {e}")
            continue
        items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
        for item in items[:max_items]:
            title = (item.findtext("title") or item.findtext("{http://www.w3.org/2005/Atom}title") or "")
            desc = (
                item.findtext("description") or
                item.findtext("{http://www.w3.org/2005/Atom}summary") or
                item.findtext("{http://www.w3.org/2005/Atom}content") or ""
            )
            if _terms_match(f"{title} {desc}", query_terms, context_terms):
                return True
        return False
    return False


def _gdelt_domain_confirms_ceasefire(
    domain: str,
    query_terms: List[str],
    context_terms: List[str],
    hours_back: int = 168,
) -> bool:
    try:
        import requests
        query_clause = " OR ".join(f'"{t}"' for t in query_terms)
        context_clause = " OR ".join(f'"{t}"' for t in context_terms)
        q = f"({query_clause}) ({context_clause}) domainis:{domain}"
        resp = requests.get(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={"query": q, "mode": "artlist", "format": "json", "maxrecords": 5, "timespan": f"{hours_back}h"},
            timeout=15,
        )
        if resp.status_code != 200:
            return False
        return bool(resp.json().get("articles", []))
    except Exception as e:
        logger.debug(f"GDELT ceasefire check failed for {domain}: {e}")
        return False


def check_ceasefire_score(thesis_key: str, *, force_refresh: bool = False) -> Dict[str, Any]:
    overrides = load_user_overrides().get(thesis_key, {})
    manual = overrides.get("ceasefire_manual_override")
    cfg = _load_ceasefire_sources(thesis_key)

    if not force_refresh:
        cached = _generic_cache_get(CEASEFIRE_CACHE_PATH, CEASEFIRE_TTL_SECONDS)
        if cached and cached.get("thesis_key") == thesis_key:
            view = {k: v for k, v in cached.items() if k != "cached_at"}
            view["from_cache"] = True
            if manual is True:
                view["score"] = float(view.get("threshold", 2.0))
                view["confirmed"] = True
                view["manual_override"] = True
            elif manual is False:
                view["score"] = 0.0
                view["confirmed"] = False
                view["manual_override"] = False
            return view

    if cfg is None:
        return {
            "score": 0.0, "threshold": 2.0,
            "confirmed": bool(manual is True), "by_category": {},
            "manual_override": manual, "sources_checked": 0,
            "sources_confirming": [], "from_cache": False,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "error": "ceasefire_sources_missing", "thesis_key": thesis_key,
        }

    query_terms = cfg.get("query_terms", ["ceasefire"])
    context_terms = cfg.get("context_terms", ["Iran"])
    threshold = float(cfg.get("confirmation_threshold", 2.0))
    caps = cfg.get("category_caps", {})
    by_category: Dict[str, float] = {}
    confirming: List[str] = []
    sources_checked = 0

    for source in cfg.get("sources", []):
        category = source.get("category", "other")
        platform = source.get("platform", "")
        weight = float(source.get("weight", 0.0))
        name = source.get("name", "")
        if weight <= 0:
            continue
        confirmed_by_source = False
        if platform == "gdelt_domain":
            domain = source.get("domain")
            if not domain:
                continue
            sources_checked += 1
            confirmed_by_source = _gdelt_domain_confirms_ceasefire(domain, query_terms, context_terms)
        elif platform == "rss":
            rss_url = source.get("rss_url")
            if not rss_url:
                continue
            sources_checked += 1
            confirmed_by_source = _rss_source_confirms_ceasefire(
                rss_url, query_terms, context_terms, fallback_url=source.get("rss_fallback_url"))
        else:
            continue
        if confirmed_by_source:
            by_category[category] = by_category.get(category, 0.0) + weight
            confirming.append(name)

    social_cfg = cfg.get("social_lookup", {})
    sector = social_cfg.get("sector", "geopolitics")
    per_account_max = float(social_cfg.get("per_account_max", 0.25))
    handles: List[str] = overrides.get("social_tier_confirmations", []) or []
    if handles:
        try:
            import social_tracker
            social_total = 0.0
            for handle in handles:
                w = social_tracker.get_account_weight(handle, sector)
                contrib = min(w, per_account_max)
                if contrib > 0:
                    social_total += contrib
                    confirming.append(handle)
            if social_total > 0:
                by_category["social"] = by_category.get("social", 0.0) + social_total
        except ImportError:
            logger.warning("social_tracker unavailable; Tier 3 social contributions skipped")

    capped: Dict[str, float] = {}
    for category, total in by_category.items():
        cap = caps.get(category)
        capped[category] = min(total, float(cap)) if cap is not None else total
    raw_score = sum(capped.values())

    confirmed = raw_score >= threshold
    if manual is True:
        raw_score = max(raw_score, threshold)
        confirmed = True
    elif manual is False:
        raw_score = 0.0
        confirmed = False

    result = {
        "score": round(raw_score, 4), "threshold": threshold, "confirmed": confirmed,
        "by_category": {k: round(v, 4) for k, v in capped.items()},
        "manual_override": manual, "sources_checked": sources_checked,
        "sources_confirming": confirming, "from_cache": False,
        "timestamp": datetime.now(timezone.utc).isoformat(), "thesis_key": thesis_key,
    }
    _generic_cache_set(CEASEFIRE_CACHE_PATH, result)
    return result


_SPR_SOUR_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "spr_sour_signal_cache.json")
_SPR_SOUR_CACHE_TTL = 86_400  # 24 hours


def _fetch_spr_sour_runway() -> Tuple[Optional[dict], bool]:
    """
    Fetch SPR sour crude runway from data_sources/spr_sour_signal.py.
    Returns (runway_dict, ok). Caches result at _SPR_SOUR_CACHE_PATH for 24h.
    Runway dict keys: runway_days, sour_total_mb, sour_usable_mb, alert, warning, confidence, ...
    """
    cached = _generic_cache_get(_SPR_SOUR_CACHE_PATH, _SPR_SOUR_CACHE_TTL)
    if cached is not None:
        return cached, True
    try:
        import importlib.util, sys as _sys
        spec = importlib.util.spec_from_file_location(
            "spr_sour_signal",
            os.path.join(_REPO_ROOT, "data_sources", "spr_sour_signal.py"),
        )
        if spec is None or spec.loader is None:
            raise ImportError("Could not locate data_sources/spr_sour_signal.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        runway = mod.compute_sour_runway()
        _generic_cache_set(_SPR_SOUR_CACHE_PATH, runway)
        return runway, True
    except Exception as e:
        logger.warning(f"SPR sour runway fetch failed: {e}")
        return None, False


def _evaluate_criterion(criterion: dict, overrides: Dict[str, Any], fetch_cache: Dict[str, Any]) -> Dict[str, Any]:
    name = criterion["name"]
    weight = float(criterion["weight"])
    source = criterion.get("fetch_source", "")
    out: Dict[str, Any] = {
        "name": name, "weight": weight, "value": None, "passed": False,
        "contribution": 0.0, "stale": False, "source": source, "error": None,
    }

    if source == "yfinance:BZ=F":
        latest, _, ok = fetch_cache.setdefault(source, _fetch_yfinance_close("BZ=F"))
        out["value"] = latest
        if not ok:
            out["error"] = "yfinance fetch failed"; return out
        out["passed"] = latest is not None and latest > 80.0

    elif source == "eia:PET.WCSSTUS1.W":
        value, ok = fetch_cache.setdefault(source, _fetch_eia_spr_inventory())
        out["value"] = value
        if not ok:
            out["error"] = "EIA fetch failed"; return out
        out["passed"] = value is not None and value < 250000.0

    elif source == "gdelt:query":
        count, ok = fetch_cache.setdefault(source, _fetch_gdelt_conflict_count())
        out["value"] = count
        if not ok:
            out["error"] = "GDELT fetch failed"; return out
        out["passed"] = count is not None and count > 150.0

    elif source == "yfinance:USO":
        latest, ema50, ok = fetch_cache.setdefault(source, _fetch_yfinance_close("USO"))
        if ok and latest is not None:
            _record_price("USO", latest)
        out["value"] = {"close": latest, "ema50": ema50}
        if not ok:
            out["error"] = "yfinance fetch failed"; return out
        out["passed"] = latest is not None and ema50 is not None and latest > ema50

    elif source == "yfinance:XLE":
        latest, ema50, ok = fetch_cache.setdefault(source, _fetch_yfinance_close("XLE"))
        if ok and latest is not None:
            _record_price("XLE", latest)
        out["value"] = {"close": latest, "ema50": ema50}
        if not ok:
            out["error"] = "yfinance fetch failed"; return out
        out["passed"] = latest is not None and ema50 is not None and latest > ema50

    elif source == "user_override":
        value = overrides.get(name, 0)
        out["value"] = value
        try:
            out["passed"] = int(value) == 0
        except (TypeError, ValueError):
            out["passed"] = False
            out["error"] = f"override {name} not numeric: {value!r}"

    elif source == "ceasefire_algorithm":
        thesis_key = fetch_cache.get("_thesis_key", "hormuz_structural")
        result = fetch_cache.setdefault("ceasefire_algorithm", check_ceasefire_score(thesis_key))
        out["value"] = {
            "score": result.get("score"), "threshold": result.get("threshold"),
            "confirmed": result.get("confirmed"), "by_category": result.get("by_category"),
            "manual_override": result.get("manual_override"),
        }
        out["passed"] = not bool(result.get("confirmed"))

    elif source == "ais:hormuz_corridor":
        payload, ok = fetch_cache.setdefault("ais:hormuz_corridor", _fetch_ais_transit())
        out["value"] = payload
        if not ok or payload is None:
            out["error"] = "AIS fetch failed"; return out
        out["passed"] = bool(payload.get("disruption_active"))

    elif source == "firms:gulf_refineries":
        payload, ok = fetch_cache.setdefault("firms:gulf_refineries", _fetch_firms_refinery_count())
        out["value"] = payload
        if not ok or payload is None:
            out["error"] = "FIRMS fetch failed"; return out
        out["passed"] = bool(payload.get("activity_suppressed"))

    elif source == "maritime_insurance:bdti_proxy":
        payload, ok = fetch_cache.setdefault("maritime_insurance:bdti_proxy", _fetch_maritime_insurance())
        out["value"] = payload
        if not ok or payload is None:
            out["error"] = "maritime-insurance fetch failed"; return out
        out["passed"] = not bool(payload.get("premium_collapsing"))

    elif source == "spr:sour_runway":
        # SPR sour crude runway tracker (data_sources/spr_sour_signal.py)
        # Both spr_sour_runway_imminent (< 90d) and spr_sour_runway_warning (< 180d)
        # share the same data fetch; criterion name controls the threshold.
        runway, ok = fetch_cache.setdefault("spr:sour_runway", _fetch_spr_sour_runway())
        out["value"] = runway
        if not ok or runway is None:
            out["error"] = "SPR sour runway fetch failed"; return out
        runway_days = runway.get("runway_days")
        if runway_days is None:
            out["error"] = "runway_days not in SPR data"; return out
        if name == "spr_sour_runway_imminent":
            out["passed"] = int(runway_days) < 90
        elif name == "spr_sour_runway_warning":
            out["passed"] = int(runway_days) < 180
        else:
            # Generic: fire on alert flag
            out["passed"] = bool(runway.get("alert", False))

    else:
        out["error"] = f"unknown fetch_source: {source}"
        return out

    if out["passed"]:
        out["contribution"] = weight
    return out


def _apply_stale_fallbacks(breakdown: List[Dict[str, Any]], last_known: Optional[dict]) -> List[Dict[str, Any]]:
    if not last_known:
        return breakdown
    prior_by_name = {c.get("name"): c for c in (last_known.get("criteria_breakdown") or [])}
    repaired: List[Dict[str, Any]] = []
    for entry in breakdown:
        if entry.get("error") and entry.get("name") in prior_by_name:
            prior = prior_by_name[entry["name"]]
            patched = dict(entry)
            patched["value"] = prior.get("value")
            patched["passed"] = bool(prior.get("passed"))
            patched["contribution"] = float(prior.get("contribution", 0.0))
            patched["stale"] = True
            patched["error"] = f"using stale value: {entry['error']}"
            repaired.append(patched)
        else:
            repaired.append(entry)
    return repaired


def compute_macro_score(thesis_key: str, *, force_refresh: bool = False) -> dict:
    theses = load_theses()
    if thesis_key not in theses:
        logger.warning(f"compute_macro_score: thesis '{thesis_key}' not configured")
        return {
            "score": None, "max_score": 0.0, "criteria_breakdown": [],
            "noise_dip_flag": False, "stale": False, "gate": False, "size_modifier": 0.0,
            "thesis_key": thesis_key, "timestamp": datetime.now(timezone.utc).isoformat(),
            "error": "thesis_not_found",
        }

    if not force_refresh:
        cached = _get_cached_score(thesis_key)
        if cached is not None:
            view = {k: v for k, v in cached.items() if k != "cached_at"}
            view["from_cache"] = True
            return view

    thesis = theses[thesis_key]
    overrides = load_user_overrides().get(thesis_key, {})
    last_known = _get_last_known_good(thesis_key)
    fetch_cache: Dict[str, Any] = {"_thesis_key": thesis_key}
    breakdown: List[Dict[str, Any]] = []

    for criterion in thesis.get("scoring_criteria", []):
        try:
            breakdown.append(_evaluate_criterion(criterion, overrides, fetch_cache))
        except Exception as e:
            logger.error(f"criterion {criterion.get('name')} raised: {e}")
            breakdown.append({
                "name": criterion.get("name"),
                "weight": float(criterion.get("weight", 0)),
                "value": None, "passed": False, "contribution": 0.0,
                "stale": False, "source": criterion.get("fetch_source"), "error": str(e),
            })

    breakdown = _apply_stale_fallbacks(breakdown, last_known)
    max_score = float(sum(float(c.get("weight", 0)) for c in thesis.get("scoring_criteria", [])))
    raw_total = float(sum(c.get("contribution", 0.0) for c in breakdown))
    score = round(max(0.0, min(max_score, raw_total)), 4)
    stale = any(bool(c.get("stale")) for c in breakdown)
    entry_threshold = float(thesis.get("entry_threshold", 8.0))
    noise_dip = _detect_noise_dip(thesis, score, last_known, breakdown)

    result = {
        "score": score, "max_score": max_score, "raw_total": raw_total,
        "criteria_breakdown": breakdown, "noise_dip_flag": noise_dip, "stale": stale,
        "gate": score >= entry_threshold,
        "size_modifier": size_modifier_for_score(score, entry_threshold),
        "thesis_key": thesis_key, "entry_threshold": entry_threshold,
        "exit_threshold": float(thesis.get("exit_threshold", 5.0)),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    cache_score(thesis_key, result)
    return result


def _operational_signals_intact(breakdown: List[Dict[str, Any]]) -> Tuple[bool, bool]:
    ops = [c for c in breakdown if c.get("name") in OPERATIONAL_CRITERIA]
    if not ops:
        return False, False
    intact = all(c.get("passed") and not c.get("error") for c in ops)
    return True, intact


def _detect_noise_dip(thesis: dict, current_score: float, last_known: Optional[dict], breakdown: List[Dict[str, Any]]) -> bool:
    if last_known is None:
        return False
    prior_score = last_known.get("score")
    if prior_score is None:
        return False
    score_moved = abs(current_score - float(prior_score)) >= NOISE_DIP_SCORE_STABILITY
    instruments = thesis.get("instruments", [])
    price_dipped = any(_has_recent_dip(t, NOISE_DIP_PRICE_DROP_PCT) for t in instruments)
    has_ops, ops_intact = _operational_signals_intact(breakdown)
    if has_ops:
        if ops_intact and (price_dipped or score_moved):
            return True
        return False
    if score_moved:
        return False
    return price_dipped


def _has_recent_dip(ticker: str, drop_pct: float) -> bool:
    history = _load_price_history()
    entries = history.get(ticker, [])
    if len(entries) < 2:
        return False
    prior_close = float(entries[-2]["close"])
    latest_close = float(entries[-1]["close"])
    if prior_close <= 0:
        return False
    return (latest_close - prior_close) / prior_close * 100.0 <= -abs(drop_pct)


def get_noise_dip_flag(thesis_key: str, ticker: Optional[str] = None) -> bool:
    theses = load_theses()
    thesis = theses.get(thesis_key)
    if not thesis:
        return False
    last_known = _get_last_known_good(thesis_key)
    if last_known is None:
        return False
    if ticker is not None and not _has_recent_dip(ticker, NOISE_DIP_PRICE_DROP_PCT):
        return False
    breakdown = last_known.get("criteria_breakdown") or []
    return _detect_noise_dip(thesis, float(last_known.get("score", 0.0)), last_known, breakdown)


__all__ = [
    "compute_macro_score",
    "get_noise_dip_flag",
    "cache_score",
    "load_user_overrides",
    "load_theses",
    "size_modifier_for_score",
    "SCORE_CACHE_TTL_SECONDS",
    "NOISE_DIP_PRICE_DROP_PCT",
    "NOISE_DIP_SCORE_STABILITY",
]
