"""
contrarian_monitor.py  (v2)
Expanded short-seller and institutional activist tracker.

Research firms:
  Hindenburg, Citron, MuddyWaters, SprucePoint, Kerrisdale, GothamCity,
  Grizzly, FuzzyPanda, Scorpion, JCapital, Bonitas

Institutional 13F filers (PUT positions):
  Scion (Burry, CIK 0001079114), Greenlight (Einhorn), Pershing Square (Ackman)
  + any 13F filer where a single PUT exceeds 20% of total portfolio

Threshold bump uses independent-probability aggregation across active theses,
with per-analyst outlier multiplier for calls that went against bullish consensus.
"""

import json
import re
import time
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, asdict, fields as dc_fields
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

_DIR             = Path(__file__).parent
DB_PATH          = _DIR / "contrarian_theses.json"
CACHE_PATH       = _DIR / "contrarian_cache.json"
HEADERS          = {"User-Agent": "swing-backtest-research kewjr10@gmail.com"}
_GAP             = 0.4          # seconds between EDGAR requests
CACHE_STALE_DAYS = 7            # re-fetch URLs older than this many days

# ── Research site registry ─────────────────────────────────────────────────────

RESEARCH_SITES: Dict[str, str] = {
    "Hindenburg":  "https://hindenburgresearch.com/research/",
    "Citron":      "https://citronresearch.com/citron-research/",
    "MuddyWaters": "https://muddywatersresearch.com/research/",
    "SprucePoint": "https://www.sprucepointcap.com/research/",
    "Kerrisdale":  "https://www.kerrisdalecap.com/investment-research/",
    "GothamCity":  "https://gothamcityresearch.com/research/",
    "Grizzly":     "https://grizzlyreports.com/research/",
    "FuzzyPanda":  "https://fuzzypandaresearch.com/research/",
    "Scorpion":    "https://www.scorpioncapital.com/reports/",
    "JCapital":    "https://www.jcapitalresearch.com/research.html",
    "Bonitas":     "https://bonitasresearch.com/research/",
}

# Known 13F filer CIKs; None = look up dynamically at refresh time
INSTITUTIONAL_FILERS: Dict[str, Optional[str]] = {
    "Scion":         "0001079114",   # Michael Burry
    "Greenlight":    None,           # David Einhorn — searched dynamically
    "PershingSquare": None,          # Bill Ackman  — searched dynamically
}

# Search terms for dynamic CIK lookup
_INSTITUTION_SEARCH: Dict[str, str] = {
    "Greenlight":    "Greenlight Capital Inc",
    "PershingSquare": "Pershing Square Capital Management",
}

# Minimum PUT position value (in $K) to create a thesis from 13F
_MIN_PUT_VALUE_K = 500

# ── Data model ─────────────────────────────────────────────────────────────────

@dataclass
class ContrarianThesis:
    analyst:         str
    ticker:          str
    publish_date:    str            # ISO YYYY-MM-DD
    thesis_price:    float
    direction:       str            # always "BEARISH"
    url:             str
    price_30d:       Optional[float] = None
    price_90d:       Optional[float] = None
    price_180d:      Optional[float] = None
    price_365d:      Optional[float] = None
    price_52wk_high: Optional[float] = None  # 52-week high at publish (outlier detection)


_VALID_FIELDS = {f.name for f in dc_fields(ContrarianThesis)}


# ── In-memory state ─────────────────────────────────────────────────────────────

_theses:    List[ContrarianThesis] = []
_url_cache: Dict[str, dict]        = {}   # url -> {content, fetched_at}
_spy_hist:  Optional[pd.Series]    = None

# Fired-signal log for summary reporting: list of {ticker, date, analysts, bump}
_fired_log: List[dict] = []

# Trades blocked per ticker this run
blocks: Dict[str, int] = {}


# ── Persistence ────────────────────────────────────────────────────────────────

def load():
    global _theses, _url_cache
    if DB_PATH.exists():
        raw = json.loads(DB_PATH.read_text("utf-8"))
        _theses = [
            ContrarianThesis(**{k: v for k, v in r.items() if k in _VALID_FIELDS})
            for r in raw
        ]
    if CACHE_PATH.exists():
        raw_cache = json.loads(CACHE_PATH.read_text("utf-8"))
        # Handle old flat-string format gracefully
        for url, val in raw_cache.items():
            if isinstance(val, str):
                _url_cache[url] = {"content": val, "fetched_at": "2000-01-01"}
            else:
                _url_cache[url] = val
    # Auto-populate price outcomes on load
    _auto_populate()


def _save():
    DB_PATH.write_text(json.dumps([asdict(t) for t in _theses], indent=2), "utf-8")
    CACHE_PATH.write_text(json.dumps(_url_cache, indent=2), "utf-8")


def _add(t: ContrarianThesis):
    key = (t.analyst, t.ticker, t.publish_date)
    if not any((x.analyst, x.ticker, x.publish_date) == key for x in _theses):
        _theses.append(t)


def _auto_populate():
    """On load, fill in any missing price outcomes and 52wk-high data."""
    changed = False
    for t in _theses:
        if _populate_outcomes(t):
            changed = True
    if changed:
        _save()


# ── Price helpers ───────────────────────────────────────────────────────────────

def _spy_series() -> pd.Series:
    global _spy_hist
    if _spy_hist is None:
        _spy_hist = yf.download(
            "SPY", start="1993-01-01", auto_adjust=True, progress=False
        )["Close"].squeeze()
    return _spy_hist


def _price_on(ticker: str, target: date) -> Optional[float]:
    try:
        df = yf.download(
            ticker,
            start=target.isoformat(),
            end=(target + timedelta(days=7)).isoformat(),
            auto_adjust=True, progress=False,
        )["Close"]
        return float(df.squeeze().iloc[0]) if not df.empty else None
    except Exception:
        return None


def _spy_ret(start: date, end: date) -> float:
    try:
        s = _spy_series()
        sv = float(s.loc[s.index >= pd.Timestamp(start)].iloc[0])
        ev = float(s.loc[s.index <= pd.Timestamp(end)].iloc[-1])
        return ev / sv - 1.0
    except Exception:
        return 0.0


def _populate_outcomes(t: ContrarianThesis) -> bool:
    changed = False
    pub = date.fromisoformat(t.publish_date)

    # 52-week high at publish date (for outlier detection)
    if t.price_52wk_high is None:
        try:
            yr_ago = (pub - timedelta(days=365)).isoformat()
            hist = yf.download(
                t.ticker, start=yr_ago,
                end=(pub + timedelta(days=5)).isoformat(),
                auto_adjust=True, progress=False,
            )["Close"]
            if not hist.empty:
                t.price_52wk_high = round(float(hist.squeeze().max()), 4)
                changed = True
        except Exception:
            pass

    # Price at 30/90/180/365 days
    for attr, days in [("price_30d", 30), ("price_90d", 90),
                       ("price_180d", 180), ("price_365d", 365)]:
        if getattr(t, attr) is not None:
            continue
        target = pub + timedelta(days=days)
        if target > date.today():
            continue
        p = _price_on(t.ticker, target)
        if p is not None:
            setattr(t, attr, round(p, 4))
            changed = True
    return changed


# ── Accuracy and outlier scoring ───────────────────────────────────────────────

_WINDOW_W = {30: 1.0, 90: 0.8, 180: 0.6, 365: 0.4}


def _window_correct(t: ContrarianThesis, days: int) -> Optional[bool]:
    price = {30: t.price_30d, 90: t.price_90d,
             180: t.price_180d, 365: t.price_365d}[days]
    if price is None or t.thesis_price <= 0:
        return None
    stock_ret = price / t.thesis_price - 1.0
    pub       = date.fromisoformat(t.publish_date)
    spy_r     = _spy_ret(pub, pub + timedelta(days=days))
    return (stock_ret - spy_r) < -0.10


def analyst_accuracy(analyst: str, as_of: date) -> float:
    """Time-weighted accuracy rate over rolling 3-year window. 0.5 = no data."""
    # timedelta (not date(year-3, ...)) — the latter raises ValueError when
    # as_of is Feb 29 (year-3 is not a leap year), crashing the live
    # contrarian_threshold_bump path once every 4 years. Matches get_active().
    cutoff = as_of - timedelta(days=365 * 3)
    tw = cw = 0.0
    for t in _theses:
        if t.analyst != analyst:
            continue
        pub = date.fromisoformat(t.publish_date)
        if not (cutoff <= pub <= as_of):
            continue
        for days, w in _WINDOW_W.items():
            ok = _window_correct(t, days)
            if ok is None:
                continue
            tw += w
            if ok:
                cw += w
    return cw / tw if tw >= 1.0 else 0.5


def _outlier_stats(analyst: str, as_of: date) -> Tuple[int, int]:
    """
    Returns (outlier_correct_calls, total_calls) in 3-year window.
    Outlier call = stock was within 10% of 52wk-high at publish (bullish consensus)
    AND proved correct with >20% underperformance vs SPY at 365 days.
    """
    # timedelta (not date(year-3, ...)) — leap-day safe; see analyst_accuracy.
    cutoff = as_of - timedelta(days=365 * 3)
    total = outlier_correct = 0
    for t in _theses:
        if t.analyst != analyst:
            continue
        pub = date.fromisoformat(t.publish_date)
        if not (cutoff <= pub <= as_of):
            continue
        total += 1
        # Was consensus bullish? (stock within 10% of 52wk high)
        if not (t.price_52wk_high and t.thesis_price >= t.price_52wk_high * 0.90):
            continue
        # Did it prove correct by >20% underperformance at 365 days?
        if t.price_365d is None or t.thesis_price <= 0:
            continue
        stock_ret = t.price_365d / t.thesis_price - 1.0
        pub_d     = date.fromisoformat(t.publish_date)
        spy_r     = _spy_ret(pub_d, pub_d + timedelta(days=365))
        if (stock_ret - spy_r) < -0.20:
            outlier_correct += 1
    return outlier_correct, total


def outlier_multiplier(analyst: str, as_of: date) -> float:
    """1.0 (no bonus) to 2.5 (consistently right against bullish consensus)."""
    oc, total = _outlier_stats(analyst, as_of)
    rate = oc / max(total, 1)
    return 1.0 + rate * 1.5


def _recency_w(publish_date: str, as_of: date) -> float:
    age = (as_of - date.fromisoformat(publish_date)).days
    return max(0.0, 1.0 - age / 365.0 * 0.8)


def _already_moved(t: ContrarianThesis, as_of: date) -> float:
    """0.0–1.0: stock has already fallen since thesis (uses stored window prices)."""
    pub  = date.fromisoformat(t.publish_date)
    days = (as_of - pub).days
    ref  = None
    if   days >= 300 and t.price_365d:  ref = t.price_365d
    elif days >= 120 and t.price_180d:  ref = t.price_180d
    elif days >= 60  and t.price_90d:   ref = t.price_90d
    elif days >= 20  and t.price_30d:   ref = t.price_30d
    if ref is None or t.thesis_price <= 0:
        return 0.0
    drop = (t.thesis_price - ref) / t.thesis_price
    return min(1.0, max(0.0, drop / 0.20))


# ── HTTP helpers ───────────────────────────────────────────────────────────────

def _get(url: str) -> Optional[requests.Response]:
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        return r
    except Exception as e:
        log.debug(f"GET {url}: {e}")
        return None


def _cached_get(url: str) -> Optional[str]:
    """Fetch URL, caching for CACHE_STALE_DAYS days."""
    entry = _url_cache.get(url, {})
    if entry:
        fetched = date.fromisoformat(entry.get("fetched_at", "2000-01-01"))
        if (date.today() - fetched).days < CACHE_STALE_DAYS:
            return entry.get("content")
    r = _get(url)
    if r:
        _url_cache[url] = {"content": r.text, "fetched_at": date.today().isoformat()}
        return r.text
    return None


# ── Institutional 13F fetchers ─────────────────────────────────────────────────

_NAME_MAP = {
    "APPLE":          "AAPL",
    "MICROSOFT":      "MSFT",
    "ALPHABET":       "GOOGL",
    "GOOGLE":         "GOOGL",
    "META PLATFORM":  "META",
    "SPDR S&P 500":   "SPY",
    "ISHARES S&P 500": "SPY",
    "AMAZON":         "AMZN",
    "NETFLIX":        "NFLX",
    "NVIDIA":         "NVDA",
    "TESLA":          "TSLA",
}


def _find_13f_cik(search_name: str) -> Optional[str]:
    """Search EDGAR company index for a 13F filer; return zero-padded CIK."""
    try:
        r = requests.get(
            "https://www.sec.gov/cgi-bin/browse-edgar",
            params={"company": search_name, "CIK": "", "type": "13F-HR",
                    "dateb": "", "owner": "include", "count": "5",
                    "search_text": "", "action": "getcompany"},
            headers=HEADERS, timeout=20,
        )
        # EDGAR returns a table with CIK links: CIK=0001234567
        m = re.search(r'CIK=0*(\d{7,10})', r.text)
        return m.group(1).zfill(10) if m else None
    except Exception as e:
        log.debug(f"CIK search '{search_name}': {e}")
        return None


def _resolve_institutional_ciks():
    """Fill in None CIKs in INSTITUTIONAL_FILERS via dynamic EDGAR search."""
    for name, cik in list(INSTITUTIONAL_FILERS.items()):
        if cik is not None:
            continue
        search = _INSTITUTION_SEARCH.get(name, name)
        found = _find_13f_cik(search)
        if found:
            INSTITUTIONAL_FILERS[name] = found
            log.info(f"Resolved CIK for {name}: {found}")
        else:
            log.warning(f"Could not resolve CIK for {name}")
        time.sleep(_GAP)


_NS13F        = "http://www.sec.gov/edgar/document/thirteenf/informationtable"
_NS13F_PREFIX = f"{{{_NS13F}}}"


def _parse_infotable_xml(xml_text: str) -> Tuple[ET.Element, str]:
    """
    Parse 13F infotable XML with namespace awareness.

    Returns (root, ns_prefix) where ns_prefix is '{http://...}' when the
    default EDGAR namespace is present, or '' for non-namespaced legacy XML.

    The xsi:schemaLocation attribute that survives naive xmlns-stripping
    leaves xsi: as an undefined prefix and causes ParseError — hence we
    parse the raw text first and only fall back to stripping on failure.
    """
    # Strategy 1: parse as-is; handles the default-namespace case correctly
    try:
        root = ET.fromstring(xml_text)
        prefix = _NS13F_PREFIX if root.tag.startswith(_NS13F_PREFIX) else ""
        return root, prefix
    except ET.ParseError:
        pass

    # Strategy 2: strip xmlns declarations AND any remaining namespace-prefixed
    # attributes (e.g. xsi:schemaLocation) that become invalid after stripping
    clean = re.sub(r'\s+xmlns(?::[^=\s]*)?\s*=\s*"[^"]*"', "", xml_text)
    clean = re.sub(r'\s+\w+:[^\s=]+\s*=\s*"[^"]*"',        "", clean)
    root = ET.fromstring(clean)   # raises ET.ParseError to caller on failure
    return root, ""


def _parse_13f_for_puts(
    acc_clean: str,
    cik_plain: str,
    fdate: str,
    watchlist: List[str],
    analyst_name: str,
) -> List[ContrarianThesis]:
    """Parse one 13F-HR accession for PUT positions on watchlist tickers."""
    results = []
    base = f"https://www.sec.gov/Archives/edgar/data/{cik_plain}/{acc_clean}/"
    r = _get(base)
    if not r:
        return results

    xml_files = re.findall(r'href="([^"]+\.xml)"', r.text, re.I)
    info_url  = None
    for f in xml_files:
        fl = f.lower()
        if "infotable" in fl or "information" in fl or "form13f" in fl:
            # Build absolute URL: EDGAR hrefs can be absolute (/Archives/…),
            # relative-absolute (/…), or bare filenames (infotable.xml)
            if f.startswith("http"):
                info_url = f
            elif f.startswith("/"):
                info_url = f"https://www.sec.gov{f}"
            else:
                info_url = base + f
            break
    if not info_url and xml_files:
        f = xml_files[0]
        if f.startswith("http"):
            info_url = f
        elif f.startswith("/"):
            info_url = f"https://www.sec.gov{f}"
        else:
            info_url = base + f
    if not info_url:
        return results

    time.sleep(_GAP)
    r2 = _get(info_url)
    if not r2:
        return results

    try:
        root, ns = _parse_infotable_xml(r2.text)
    except ET.ParseError as e:
        log.debug(f"13F XML parse error {acc_clean}: {e}")
        return results

    def _txt(el: ET.Element, tag: str) -> str:
        return el.findtext(f"{ns}{tag}") or ""

    # Compute total portfolio value to detect concentrated positions
    all_values  = []
    put_entries = []
    for entry in root.findall(f".//{ns}infoTable"):
        raw_val = re.sub(r"[^\d]", "", _txt(entry, "value") or "0") or "0"
        val_k   = int(raw_val)
        all_values.append(val_k)
        if _txt(entry, "putCall").strip().upper() == "PUT":
            put_entries.append((entry, val_k))

    total_portfolio_k = sum(all_values) or 1
    log.info(
        f"  {analyst_name} {acc_clean}: {len(all_values)} positions parsed, "
        f"{len(put_entries)} PUTs found (ns={'yes' if ns else 'no'})"
    )

    pub_date = date.fromisoformat(fdate)
    for entry, val_k in put_entries:
        if val_k < _MIN_PUT_VALUE_K:
            continue
        concentrated = val_k / total_portfolio_k >= 0.20

        issuer  = _txt(entry, "nameOfIssuer").upper()
        matched = next((t for t in watchlist if t.upper() in issuer), None)
        if not matched:
            matched = next(
                (v for k, v in _NAME_MAP.items() if k in issuer and v in watchlist),
                None,
            )
        if not matched:
            continue

        price = _price_on(matched, pub_date) or 0.0
        results.append(ContrarianThesis(
            analyst=analyst_name,
            ticker=matched,
            publish_date=fdate,
            thesis_price=price,
            direction="BEARISH",
            url=info_url,
        ))
        log.info(
            f"  {analyst_name} PUT: {matched} filed {fdate} "
            f"(${val_k // 1000}M{'  CONCENTRATED' if concentrated else ''})"
        )
    return results


def print_scion_positions(filing_idx: int = 0):
    """
    Fetch and print all positions from a Scion 13F-HR filing.
    filing_idx=0 → most recent, 1 → second-most-recent, etc.
    Useful for confirming the parser works after the namespace fix.
    """
    import requests as _req
    cik = "0001079114"
    headers = {"User-Agent": "swing-backtest-research kewjr10@gmail.com"}
    try:
        r = _req.get(f"https://data.sec.gov/submissions/CIK{cik}.json",
                     headers=headers, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"Could not fetch EDGAR submissions: {e}")
        return

    recent   = r.json().get("filings", {}).get("recent", {})
    filings  = [(f, d, a) for f, d, a in zip(
        recent.get("form", []), recent.get("filingDate", []),
        recent.get("accessionNumber", []),
    ) if f in ("13F-HR", "13F-HR/A")]

    if filing_idx >= len(filings):
        print(f"Only {len(filings)} 13F filings available; filing_idx={filing_idx} out of range.")
        return

    form, fdate, acc = filings[filing_idx]
    acc_clean  = acc.replace("-", "")
    cik_plain  = cik.lstrip("0")
    base       = f"https://www.sec.gov/Archives/edgar/data/{cik_plain}/{acc_clean}/"
    print(f"\nScion 13F-HR  filed={fdate}  accession={acc}")
    print(f"Filing index : {base}\n")

    idx_r = _req.get(base, headers=headers, timeout=20)
    xml_files = re.findall(r'href="([^"]+\.xml)"', idx_r.text, re.I)
    info_url = None
    for f in xml_files:
        fl = f.lower()
        if "infotable" in fl or "information" in fl or "form13f" in fl:
            info_url = f"https://www.sec.gov{f}" if f.startswith("/") else base + f
            break
    if not info_url and xml_files:
        f = xml_files[0]
        info_url = f"https://www.sec.gov{f}" if f.startswith("/") else base + f
    if not info_url:
        print("No infotable XML found in filing index.")
        return

    xml_r = _req.get(info_url, headers=headers, timeout=20)
    root, ns = _parse_infotable_xml(xml_r.text)

    def _txt(el, tag):
        return el.findtext(f"{ns}{tag}") or ""

    entries = root.findall(f".//{ns}infoTable")
    print(f"{'Issuer':<40} {'Value($K)':>12} {'Shares':>12} {'Type':<4} {'PutCall':<8}")
    print("-" * 82)
    for e in entries:
        issuer  = _txt(e, "nameOfIssuer")[:39]
        val     = _txt(e, "value")
        # sshPrnamt and sshPrnamtType are children of shrsOrPrnAmt
        prn_el  = e.find(f"{ns}shrsOrPrnAmt") or e.find("shrsOrPrnAmt")
        shares  = (prn_el.findtext(f"{ns}sshPrnamt") or prn_el.findtext("sshPrnamt") or "") if prn_el is not None else ""
        shtype  = (prn_el.findtext(f"{ns}sshPrnamtType") or prn_el.findtext("sshPrnamtType") or "") if prn_el is not None else ""
        putcall = _txt(e, "putCall") or "—"
        print(f"{issuer:<40} {val:>12} {shares:>12} {shtype:<4} {putcall:<8}")
    print(f"\nTotal positions: {len(entries)}")
    puts = [e for e in entries if _txt(e, "putCall").strip().upper() == "PUT"]
    print(f"PUT positions  : {len(puts)}")


def _fetch_institutional_puts(filer_name: str, cik: str,
                               watchlist: List[str]) -> List[ContrarianThesis]:
    """Fetch all 13F-HR filings for a given filer and extract PUT theses."""
    results = []
    r = _get(f"https://data.sec.gov/submissions/CIK{cik}.json")
    if not r:
        log.warning(f"{filer_name}: could not reach EDGAR (CIK {cik})")
        return results
    recent = r.json().get("filings", {}).get("recent", {})
    cik_plain = cik.lstrip("0")
    for form, fdate, acc in zip(
        recent.get("form", []),
        recent.get("filingDate", []),
        recent.get("accessionNumber", []),
    ):
        if form not in ("13F-HR", "13F-HR/A"):
            continue
        time.sleep(_GAP)
        results.extend(
            _parse_13f_for_puts(acc.replace("-", ""), cik_plain, fdate, watchlist, filer_name)
        )
    log.info(f"{filer_name}: found {len(results)} PUT theses on watchlist")
    return results


# ── Website scrapers ───────────────────────────────────────────────────────────

def _scrape_site(base_url: str, analyst: str, watchlist: List[str]) -> List[ContrarianThesis]:
    """Generic research-page scraper: finds href+text containing watchlist tickers."""
    results = []
    html = _cached_get(base_url)
    if not html:
        log.debug(f"{analyst}: could not fetch {base_url}")
        return results

    ticker_pat = "|".join(re.escape(t) for t in watchlist)
    pattern    = r'href="([^"]+)"[^>]*>([^<]{2,120}(?:' + ticker_pat + r')[^<]{0,120})'
    seen: set  = set()
    for m in re.finditer(pattern, html, re.I):
        href, title = m.group(1), m.group(2).strip()
        for ticker in watchlist:
            if ticker.upper() not in title.upper() and ticker.upper() not in href.upper():
                continue
            dm   = re.search(r"/(\d{4})/(\d{1,2})/", href)
            pub  = f"{dm.group(1)}-{int(dm.group(2)):02d}-01" if dm else date.today().isoformat()
            key  = (analyst, ticker, pub)
            if key in seen:
                continue
            seen.add(key)
            full = href if href.startswith("http") else base_url.rstrip("/") + href
            price = _price_on(ticker, date.fromisoformat(pub)) or 0.0
            results.append(ContrarianThesis(
                analyst=analyst, ticker=ticker, publish_date=pub,
                thesis_price=price, direction="BEARISH", url=full,
            ))
    if results:
        log.info(f"{analyst}: found {len(results)} thesis mentions on watchlist")
    return results


# ── Main interface ─────────────────────────────────────────────────────────────

def refresh(watchlist: List[str]):
    """Fetch new data from all sources, populate outcomes, persist."""
    load()
    log.info("Contrarian monitor: refreshing all sources…")

    # Resolve dynamic institutional CIKs
    _resolve_institutional_ciks()

    # Fetch institutional 13F PUT theses
    for name, cik in INSTITUTIONAL_FILERS.items():
        if not cik:
            continue
        for t in _fetch_institutional_puts(name, cik, watchlist):
            _add(t)

    # Scrape research firm websites
    for analyst, url in RESEARCH_SITES.items():
        for t in _scrape_site(url, analyst, watchlist):
            _add(t)

    # Populate price outcomes for any new/incomplete theses
    any(_populate_outcomes(t) for t in _theses)
    _save()
    log.info(f"Contrarian monitor: {len(_theses)} total theses stored.")


def get_active(ticker: str, as_of: date) -> List[ContrarianThesis]:
    cutoff = as_of - timedelta(days=365)
    return [
        t for t in _theses
        if t.ticker == ticker
        and cutoff <= date.fromisoformat(t.publish_date) <= as_of
    ]


def contrarian_threshold_bump(
    ticker: str,
    base_threshold: float,
    as_of: Optional[date] = None,
) -> float:
    """
    Aggregate independent contrarian signals via probability combination.

    For N active theses:
      combined_weight = product(1 - signal_i)
      aggregated      = 1 - combined_weight      (0 → no signal, 1 → max)
      bump            = aggregated * 2.0          (max +2.0 on threshold)

    Each signal:
      signal_i = min(1, acc * outlier_mult * recency * (1 - already_moved))
    """
    if as_of is None:
        as_of = date.today()
    active = get_active(ticker, as_of)
    if not active:
        return 0.0

    combined_weight = 1.0
    fired: List[Tuple[str, float]] = []

    for t in active:
        acc     = analyst_accuracy(t.analyst, as_of)
        om      = outlier_multiplier(t.analyst, as_of)
        recency = _recency_w(t.publish_date, as_of)
        moved   = _already_moved(t, as_of)
        signal  = min(1.0, acc * om * recency * (1.0 - moved))
        combined_weight *= (1.0 - signal)
        fired.append((t.analyst, round(signal, 4)))

    aggregated = 1.0 - combined_weight
    bump = min(aggregated * 2.0, max(0.0, 9.5 - base_threshold))

    if bump > 0.05:
        _fired_log.append({
            "ticker": ticker,
            "date":   as_of.isoformat(),
            "fired":  fired,
            "bump":   round(bump, 3),
        })

    return bump


def summary(as_of: Optional[date] = None) -> str:
    if as_of is None:
        as_of = date.today()

    lines = ["=== Contrarian Monitor ==="]
    analysts = sorted({t.analyst for t in _theses}) if _theses else []

    if analysts:
        lines.append(f"  {'Analyst':<15} {'Accuracy':>8} {'OutlierMult':>12} {'OutlierCalls':>13} {'Total':>6}")
        lines.append("  " + "-" * 60)
        for a in analysts:
            acc    = analyst_accuracy(a, as_of)
            om     = outlier_multiplier(a, as_of)
            oc, tt = _outlier_stats(a, as_of)
            lines.append(f"  {a:<15} {acc:>8.2f} {om:>12.2f} {oc:>13}/{tt:<5}")
    else:
        lines.append("  (no theses loaded)")

    active_all = [t for t in _theses if get_active(t.ticker, as_of)]
    if active_all:
        lines.append("\nActive theses (within 365 days):")
        for t in active_all:
            bump = contrarian_threshold_bump(t.ticker, 0, as_of)
            lines.append(
                f"    {t.analyst} BEARISH {t.ticker}"
                f"  since {t.publish_date}  bump=+{bump:.3f}"
            )
    else:
        lines.append("\n  No active theses for current watchlist.")

    if _fired_log:
        from collections import Counter
        analyst_counts = Counter(
            a for entry in _fired_log for a, _ in entry["fired"]
        )
        lines.append(f"\nSignals fired this run: {len(_fired_log)}")
        for a, n in analyst_counts.most_common():
            lines.append(f"    {a}: fired {n}x")

    if blocks:
        lines.append("\nTrades blocked by contrarian signal:")
        for tk, n in sorted(blocks.items()):
            lines.append(f"    {tk}: {n}")

    return "\n".join(lines)


# Auto-load on import (best-effort — a malformed theses DB or a transient
# yfinance failure inside _auto_populate must never break import for every caller)
try:
    load()
except Exception as _load_exc:  # noqa: BLE001
    log.warning(f"contrarian_monitor auto-load failed: {_load_exc}")
