"""
truth_social.py — Real-time @realDonaldTrump signal source for BattureBot
=========================================================================
Monitors Donald Trump's Truth Social posts and converts them into macro
trade signals. A single Truth Social post has moved individual equities
(e.g. DAL +5.3%) and whole sectors (tariffs, oil, defense) within minutes,
so this is a fast, high-impact event source that complements the slower
macro stack (GDELT tone, prediction markets, Fed comms).

Fetch strategy (graceful degradation, first success wins)
---------------------------------------------------------
Truth Social runs a Mastodon-compatible API but sits behind Cloudflare,
which 403s datacenter / non-browser requests (a JS bot-challenge a plain
browser UA does not clear). We therefore try multiple strategies in order
and return from the first that yields posts:

  1. trumpstruth.org RSS mirror (PRIMARY — not Cloudflare-gated)
       GET https://trumpstruth.org/feed
     A public archive of @realDonaldTrump posts. Stable per-post guid
       (/statuses/<id>) for dedup; RFC822 pubDate. This is the only path that
     reliably works from a datacenter IP today.
  2. Mastodon API account lookup + statuses (truthsocial.com, Cloudflare-gated)
       GET /api/v1/accounts/lookup?acct=realDonaldTrump   -> account id
       GET /api/v1/accounts/{id}/statuses?limit=10        -> posts
  3. RSS feed (truthsocial.com, Cloudflare-gated)
       GET /@realDonaldTrump.rss
  4. HTML scrape (truthsocial.com, last resort)
       GET /@realDonaldTrump

All requests use a realistic browser User-Agent and bounded timeouts. Any
network/parse failure in one strategy falls through to the next; total
failure returns [] (never raises out of the public entrypoint).

Keyword categorization (case-insensitive substring match, v1)
-------------------------------------------------------------
  WAR_ATTACK : attack, bomb, strike, military, troops, sanctions
  PEACE_DEAL : deal, peace, ceasefire, canceled, cancelled, agreement, signing
  OIL        : oil, gas, energy, OPEC, Iran, Hormuz, blockade
  MARKET_FED : tariff, tariffs, China, trade, Fed, interest rate, inflation
  COMPANY    : any ticker symbol found in watchlist.json (word-boundary match)

macro_impact heuristic (documented for auditability)
----------------------------------------------------
  BEARISH (risk-off / escalation):
      - WAR_ATTACK present, OR
      - "blockade" present, OR
      - a NEW sanctions mention ("sanction"/"sanctions" + an escalatory verb
        like impose/new/add)
  BULLISH (risk-on / de-escalation):
      - PEACE_DEAL present, OR
      - OIL + a cancellation cue ("canceled"/"cancelled") — e.g. a strike or
        tariff being called off de-escalates the oil/geopolitics premium
      ... and NOT already classified BEARISH (escalation wins ties).
  NEUTRAL : everything else.

confidence (0.0–1.0)
--------------------
Scaled by the number and strength of matched keywords:
    base   = min(1.0, 0.25 * len(keywords_matched))
    + 0.15 if a "strong" keyword matched (attack/bomb/strike/blockade/
            ceasefire/peace/tariff/sanctions)
    + 0.10 if a watchlist COMPANY ticker matched (named-company posts move a
            specific stock and are highly actionable)
    clamped to [0.0, 1.0]; NEUTRAL with zero keywords -> 0.0.

Output: one signal dict PER post (see ``_build_signal``).

State / dedup
-------------
Last-seen post_id is cached in data/truth_social_state.json so only NEW
posts are emitted and alerted. New high-confidence (>=0.6) signals append a
TRUTH_SOCIAL_SIGNAL line to logs/alerts.log.

Public entrypoint
------------------
``fetch_truth_social_signals(force_all=False)`` mirrors how
data_sources/polymarket_fetcher exposes ``get_macro_signals`` — call it from
macro_sentinel. On success it calls update_signal_health("truth_social","ok");
on failure update_signal_health("truth_social","error", str(exc)) and [].
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Paths / constants
# ─────────────────────────────────────────────────────────────────────────────
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STATE_PATH = os.path.join(_REPO_ROOT, "data", "truth_social_state.json")
_ALERTS_LOG = os.path.join(_REPO_ROOT, "logs", "alerts.log")
_WATCHLIST_PATH = os.path.join(_REPO_ROOT, "watchlist.json")

_BASE = "https://truthsocial.com"
# trumpstruth.org is a public archive/mirror of @realDonaldTrump's Truth Social
# posts. Unlike truthsocial.com (Cloudflare bot-challenge → 403 for datacenter
# IPs), its RSS feed serves clean, well-structured items to plain requests, so
# it is the reliable primary fetch path. Stable per-post guid/link
# (/statuses/<id>) gives a durable dedup key; pubDate is RFC822.
_MIRROR_FEED = "https://trumpstruth.org/feed"
_ACCT = "realDonaldTrump"
_TIMEOUT = 15
_LIMIT = 10

# Realistic browser UA — Cloudflare 403s obvious bot/datacenter agents.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
              "application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# ─────────────────────────────────────────────────────────────────────────────
# Keyword categories
# ─────────────────────────────────────────────────────────────────────────────
_CATEGORIES: Dict[str, List[str]] = {
    "WAR_ATTACK": ["attack", "bomb", "strike", "military", "troops", "sanctions"],
    "PEACE_DEAL": ["deal", "peace", "ceasefire", "canceled", "cancelled",
                   "agreement", "signing"],
    "OIL":        ["oil", "gas", "energy", "opec", "iran", "hormuz", "blockade"],
    "MARKET_FED": ["tariff", "tariffs", "china", "trade", "fed",
                   "interest rate", "inflation"],
}

_STRONG_KEYWORDS = {
    "attack", "bomb", "strike", "blockade", "ceasefire", "peace",
    "tariff", "tariffs", "sanctions",
}

_CANCEL_CUES = {"canceled", "cancelled"}
_SANCTION_ESCALATE = re.compile(
    r"\b(impose|imposing|new|add|adding|more|additional|hit|hitting)\b[^.]*\bsanction",
    re.IGNORECASE,
)


# ─────────────────────────────────────────────────────────────────────────────
# Watchlist ticker matcher
# ─────────────────────────────────────────────────────────────────────────────
def _load_watchlist_symbols() -> List[str]:
    """Read watchlist.json (schema: {"symbols": ["AAPL", ...]}). [] on failure."""
    try:
        with open(_WATCHLIST_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        syms = data.get("symbols", [])
        return [str(s).upper() for s in syms if isinstance(s, str)]
    except Exception as e:
        logger.debug("truth_social: watchlist load failed: %s", e)
        return []


def _match_company_tickers(text: str, symbols: List[str]) -> List[str]:
    """
    Return watchlist tickers mentioned in *text*. Word-boundary, case-
    sensitive on the ticker token (so "$AAPL" / "AAPL" hit, but "MU" does
    not fire on the word "much"). Cashtag ($AAPL) and bare uppercase tokens
    both match; common English words that collide with tickers are filtered
    by requiring the surrounding token to be uppercase or cashtag-prefixed.
    """
    if not symbols:
        return []
    hits: List[str] = []
    # Tokens that are cashtags or standalone uppercase words.
    tokens = set(re.findall(r"\$?[A-Z]{1,5}\b", text))
    cashtags = {t.lstrip("$") for t in tokens if t.startswith("$")}
    plain = {t for t in tokens if not t.startswith("$")}
    for sym in symbols:
        if sym in cashtags:
            hits.append(sym)
        elif sym in plain:
            hits.append(sym)
    # Dedup preserve order
    seen: set = set()
    out: List[str] = []
    for h in hits:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Categorization + heuristics
# ─────────────────────────────────────────────────────────────────────────────
def categorize(text: str, symbols: Optional[List[str]] = None) -> Dict:
    """
    Categorize a post body. Returns:
        {"categories": [...], "keywords_matched": [...],
         "companies": [...], "macro_impact": "...", "confidence": float}

    Pure function over *text* — no network, no I/O (watchlist symbols may be
    passed in for testability; loaded lazily if omitted). This is the unit
    the offline test exercises.
    """
    if symbols is None:
        symbols = _load_watchlist_symbols()

    low = text.lower()
    categories: List[str] = []
    keywords: List[str] = []

    for cat, kws in _CATEGORIES.items():
        matched = [kw for kw in kws if kw in low]
        if matched:
            categories.append(cat)
            keywords.extend(matched)

    companies = _match_company_tickers(text, symbols)
    if companies:
        categories.append("COMPANY")

    # Dedup keywords preserve order
    seen: set = set()
    kw_unique: List[str] = []
    for k in keywords:
        if k not in seen:
            seen.add(k)
            kw_unique.append(k)

    impact = _macro_impact(low, categories, kw_unique)
    confidence = _confidence(kw_unique, bool(companies), impact)

    return {
        "categories": categories,
        "keywords_matched": kw_unique,
        "companies": companies,
        "macro_impact": impact,
        "confidence": confidence,
    }


def _macro_impact(low: str, categories: List[str], keywords: List[str]) -> str:
    """Map categories/keywords to BULLISH | BEARISH | NEUTRAL (see docstring)."""
    bearish = (
        "WAR_ATTACK" in categories
        or "blockade" in keywords
        or bool(_SANCTION_ESCALATE.search(low))
    )
    if bearish:
        return "BEARISH"

    cancel_cue = any(c in keywords for c in _CANCEL_CUES)
    bullish = (
        "PEACE_DEAL" in categories
        or ("OIL" in categories and cancel_cue)
    )
    if bullish:
        return "BULLISH"

    return "NEUTRAL"


def _confidence(keywords: List[str], has_company: bool, impact: str) -> float:
    if not keywords and not has_company:
        return 0.0
    score = min(1.0, 0.25 * len(keywords))
    if any(k in _STRONG_KEYWORDS for k in keywords):
        score += 0.15
    if has_company:
        score += 0.10
    return round(max(0.0, min(1.0, score)), 3)


# ─────────────────────────────────────────────────────────────────────────────
# HTML stripping
# ─────────────────────────────────────────────────────────────────────────────
_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    # <br> / </p> -> spaces so words don't fuse.
    txt = re.sub(r"(?i)<br\s*/?>|</p>|</div>", " ", raw)
    txt = _TAG_RE.sub("", txt)
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


# ─────────────────────────────────────────────────────────────────────────────
# Fetch strategies (each returns list of {"post_id","text","ts"} or [])
# ─────────────────────────────────────────────────────────────────────────────
def _fetch_via_api() -> List[Dict]:
    sess = requests.Session()
    sess.headers.update(_HEADERS)
    look = sess.get(
        f"{_BASE}/api/v1/accounts/lookup",
        params={"acct": _ACCT},
        timeout=_TIMEOUT,
    )
    if look.status_code != 200:
        raise RuntimeError(f"lookup HTTP {look.status_code}")
    acct_id = look.json().get("id")
    if not acct_id:
        raise RuntimeError("lookup returned no account id")

    stat = sess.get(
        f"{_BASE}/api/v1/accounts/{acct_id}/statuses",
        params={"limit": _LIMIT, "exclude_replies": "true"},
        timeout=_TIMEOUT,
    )
    if stat.status_code != 200:
        raise RuntimeError(f"statuses HTTP {stat.status_code}")

    posts: List[Dict] = []
    for s in stat.json():
        body = _strip_html(s.get("content", "") or "")
        if not body:
            continue
        posts.append({
            "post_id": str(s.get("id")),
            "text": body,
            "ts": s.get("created_at") or _now_iso(),
        })
    return posts


def _parse_rss_items(xml: str) -> List[Dict]:
    """Parse a Truth Social RSS document into post dicts. Shared by the mirror
    feed and the (Cloudflare-gated) truthsocial.com RSS strategy."""
    items = re.findall(r"<item\b.*?</item>", xml, re.DOTALL | re.IGNORECASE)
    posts: List[Dict] = []
    for it in items[:_LIMIT]:
        guid = _rss_tag(it, "guid") or _rss_tag(it, "link")
        desc = _rss_tag(it, "description") or _rss_tag(it, "title")
        pub = _rss_tag(it, "pubDate")
        body = _strip_html(desc or "")
        if not body:
            continue
        posts.append({
            "post_id": (guid or body[:40]).strip(),
            "text": body,
            "ts": _parse_rss_date(pub),
        })
    return posts


def _fetch_via_mirror() -> List[Dict]:
    """Primary path: trumpstruth.org RSS mirror (not Cloudflare-gated)."""
    resp = requests.get(_MIRROR_FEED, headers=_HEADERS, timeout=_TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"mirror HTTP {resp.status_code}")
    posts = _parse_rss_items(resp.text)
    if not posts:
        raise RuntimeError("mirror feed yielded no items")
    return posts


def _fetch_via_rss() -> List[Dict]:
    resp = requests.get(
        f"{_BASE}/@{_ACCT}.rss", headers=_HEADERS, timeout=_TIMEOUT
    )
    if resp.status_code != 200:
        raise RuntimeError(f"rss HTTP {resp.status_code}")
    posts = _parse_rss_items(resp.text)
    if not posts:
        raise RuntimeError("rss yielded no items")
    return posts


def _fetch_via_scrape() -> List[Dict]:
    resp = requests.get(
        f"{_BASE}/@{_ACCT}", headers=_HEADERS, timeout=_TIMEOUT
    )
    if resp.status_code != 200:
        raise RuntimeError(f"scrape HTTP {resp.status_code}")
    page = resp.text
    posts: List[Dict] = []

    # Truth Social embeds an initial-state JSON blob; try to pull status
    # contents out of it. Fall back to visible <p> text if absent.
    for m in re.finditer(r'"content"\s*:\s*"((?:[^"\\]|\\.)*)"', page):
        raw = m.group(1)
        try:
            decoded = json.loads(f'"{raw}"')  # unescape JSON string
        except Exception:
            decoded = raw
        body = _strip_html(decoded)
        if body and len(body) > 8:
            posts.append({
                "post_id": body[:40],
                "text": body,
                "ts": _now_iso(),
            })
        if len(posts) >= _LIMIT:
            break

    if not posts:
        raise RuntimeError("scrape found no post content")
    return posts


def _rss_tag(item_xml: str, tag: str) -> Optional[str]:
    m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", item_xml, re.DOTALL | re.IGNORECASE)
    if not m:
        return None
    val = m.group(1).strip()
    # Strip CDATA wrapper if present.
    cd = re.match(r"<!\[CDATA\[(.*?)\]\]>", val, re.DOTALL)
    return cd.group(1).strip() if cd else val


def _parse_rss_date(pub: Optional[str]) -> str:
    if not pub:
        return _now_iso()
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
        try:
            dt = datetime.strptime(pub.strip(), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError):
            continue
    return _now_iso()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fetch_raw_posts() -> List[Dict]:
    """Try each strategy in order; return first non-empty result. Raises if all fail."""
    errors = []
    for name, fn in (("mirror", _fetch_via_mirror),
                     ("api", _fetch_via_api),
                     ("rss", _fetch_via_rss),
                     ("scrape", _fetch_via_scrape)):
        try:
            posts = fn()
            if posts:
                logger.info("truth_social: fetched %d posts via %s", len(posts), name)
                return posts
            errors.append(f"{name}: empty")
        except Exception as e:  # noqa: BLE001 — try next strategy
            errors.append(f"{name}: {e}")
            logger.debug("truth_social: %s strategy failed: %s", name, e)
    raise RuntimeError("; ".join(errors) or "all strategies failed")


# ─────────────────────────────────────────────────────────────────────────────
# State (last-seen dedup)
# ─────────────────────────────────────────────────────────────────────────────
def _load_state() -> Dict:
    try:
        with open(_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state: Dict) -> None:
    try:
        os.makedirs(os.path.dirname(_STATE_PATH), exist_ok=True)
        with open(_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except OSError as e:
        logger.debug("truth_social: state write failed: %s", e)


def _append_alert(sig: Dict) -> None:
    try:
        os.makedirs(os.path.dirname(_ALERTS_LOG), exist_ok=True)
        line = (
            f"{_now_iso()} [SIGNAL] TRUTH_SOCIAL_SIGNAL {sig['ts']} "
            f"{sig['macro_impact']} conf={sig['confidence']} "
            f"cats={','.join(sig['categories']) or '-'} :: {sig['text']}\n"
        )
        with open(_ALERTS_LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        logger.debug("truth_social: alert write failed: %s", e)


# ─────────────────────────────────────────────────────────────────────────────
# Signal building
# ─────────────────────────────────────────────────────────────────────────────
def _build_signal(post: Dict, symbols: List[str]) -> Dict:
    cat = categorize(post["text"], symbols=symbols)
    return {
        "source": "truth_social",
        "ts": post.get("ts") or _now_iso(),
        "post_id": post["post_id"],
        "text": post["text"][:200],
        "categories": cat["categories"],
        "macro_impact": cat["macro_impact"],
        "confidence": cat["confidence"],
        "keywords_matched": cat["keywords_matched"],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Class wrapper (spec asked for a class)
# ─────────────────────────────────────────────────────────────────────────────
class TruthSocialSignalSource:
    """Fetch + categorize @realDonaldTrump posts into BattureBot signals."""

    def __init__(self, symbols: Optional[List[str]] = None):
        self._symbols = symbols if symbols is not None else _load_watchlist_symbols()

    def fetch_raw(self) -> List[Dict]:
        """Raw posts via api->rss->scrape fallback. Raises if all fail."""
        return _fetch_raw_posts()

    def build_signals(self, posts: List[Dict]) -> List[Dict]:
        return [_build_signal(p, self._symbols) for p in posts]

    def fetch(self, force_all: bool = False) -> List[Dict]:
        """
        Fetch posts, build signals, dedup against last-seen state, alert
        new high-confidence ones, update signal_health. Returns the NEW
        signals (or all of them when *force_all*).
        """
        return fetch_truth_social_signals(force_all=force_all, _symbols=self._symbols)


# ─────────────────────────────────────────────────────────────────────────────
# Public module entrypoint (mirrors polymarket_fetcher.get_macro_signals)
# ─────────────────────────────────────────────────────────────────────────────
def fetch_truth_social_signals(
    force_all: bool = False,
    _symbols: Optional[List[str]] = None,
) -> List[Dict]:
    """
    Fetch latest @realDonaldTrump posts and return a list of NEW signal dicts.

    - Tries API -> RSS -> scrape (first success wins).
    - Dedups against data/truth_social_state.json by post_id; only posts newer
      than the last seen are emitted (set *force_all* to emit everything).
    - Appends TRUTH_SOCIAL_SIGNAL to logs/alerts.log for each NEW signal with
      confidence >= 0.6.
    - update_signal_health("truth_social","ok") on success;
      update_signal_health("truth_social","error", str(exc)) + [] on failure.
    """
    symbols = _symbols if _symbols is not None else _load_watchlist_symbols()
    try:
        raw_posts = _fetch_raw_posts()
    except Exception as exc:  # noqa: BLE001
        logger.warning("truth_social: fetch failed (all strategies): %s", exc)
        _mark_health("error", str(exc))
        return []

    state = _load_state()
    seen_ids = set(state.get("seen_ids", []))
    last_id = state.get("last_post_id")

    signals: List[Dict] = []
    new_signals: List[Dict] = []
    for post in raw_posts:
        sig = _build_signal(post, symbols)
        signals.append(sig)
        is_new = force_all or (post["post_id"] not in seen_ids)
        if is_new:
            new_signals.append(sig)
            if sig["confidence"] >= 0.6:
                _append_alert(sig)

    # Persist newest post id + a bounded seen-id ring.
    all_ids = [p["post_id"] for p in raw_posts]
    merged = list(seen_ids) + [i for i in all_ids if i not in seen_ids]
    state["seen_ids"] = merged[-200:]
    state["last_post_id"] = all_ids[0] if all_ids else last_id
    state["last_fetch"] = _now_iso()
    _save_state(state)

    _mark_health("ok")
    logger.info(
        "truth_social: %d posts fetched, %d new (%d high-conf alerts)",
        len(signals), len(new_signals),
        sum(1 for s in new_signals if s["confidence"] >= 0.6),
    )
    return new_signals


def _mark_health(status: str, error: Optional[str] = None) -> None:
    try:
        if _REPO_ROOT not in sys.path:
            sys.path.insert(0, _REPO_ROOT)
        from signal_health import update_signal_health
        update_signal_health("truth_social", status, error)
    except Exception as e:  # noqa: BLE001
        logger.debug("truth_social: signal_health update failed: %s", e)


__all__ = [
    "TruthSocialSignalSource",
    "fetch_truth_social_signals",
    "categorize",
]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import pprint
    print("=== fetch_truth_social_signals(force_all=True) ===")
    out = fetch_truth_social_signals(force_all=True)
    pprint.pprint(out)
    print(f"\n{len(out)} signal(s).")
