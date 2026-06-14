"""
geo_monitor.py — Geopolitical intelligence monitor for BattureBot
Polls shipwreck75.bsky.social every 90 seconds and writes material alerts to logs/geo_monitor.log

Usage:
    python geo_monitor.py

Runs indefinitely. Safe to kill with Ctrl+C or NSSM.
"""

import sys
import time
import json
import logging
import requests
from datetime import datetime, timezone
from pathlib import Path

# Windows consoles/redirected stdout default to cp1252, which cannot encode the
# alert emoji or the smart-quotes/em-dashes that appear in Bluesky posts. Force
# UTF-8 so the monitor never dies on a non-ASCII character. Guard each stream in
# case it is None (e.g. launched under pythonw) or already non-reconfigurable.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# ── Config ────────────────────────────────────────────────────────────────────
BSKY_URL = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
ACTOR = "shipwreck75.bsky.social"
POLL_INTERVAL = 90  # seconds
LAST_SEEN_CID_FILE = Path("logs/geo_monitor_cursor.txt")
LOG_FILE = Path("logs/geo_monitor.log")
ALERTS_LOG = Path("logs/alerts.log")

# Keywords that trigger an ALERT (case-insensitive)
ALERT_KEYWORDS = [
    "iran", "hormuz", "hezbollah", "lebanon", "idf", "centcom",
    "ceasefire", "brent", "wti", "blockade", "nuclear", "strike",
    "missile", "drone", "tanker", "ship incident", "deal collapsi",
    "deal falling", "reject", "withdraw", "violation"
]

# ── Logging setup ─────────────────────────────────────────────────────────────
Path("logs").mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger("geo_monitor")


def load_last_seen_cid():
    if LAST_SEEN_CID_FILE.exists():
        return LAST_SEEN_CID_FILE.read_text().strip()
    # Bootstrap: mark the known-as-of-start post as seen
    return "bafyreia5cdoksevv5pzysok6kfswd6gcawgku2pjb4ii4igqz26av4dem4"


def save_last_seen_cid(cid: str):
    LAST_SEEN_CID_FILE.write_text(cid)


def is_material(text: str) -> bool:
    tl = text.lower()
    return any(kw in tl for kw in ALERT_KEYWORDS)


def write_alert(post_text: str, created_at: str, cid: str):
    ts = datetime.now(timezone.utc).isoformat()
    msg = (
        f"GEO_ALERT [{created_at}] shipwreck75 — {post_text[:500]}"
    )
    log.warning("⚠️  MATERIAL POST DETECTED:\n%s", msg)
    # Also write to alerts.log so existing bot alert watcher picks it up
    with open(ALERTS_LOG, "a", encoding="utf-8") as f:
        f.write(f"{ts} GEO_ALERT {msg}\n")


def fetch_new_posts(last_cid: str):
    """Fetch feed and return list of posts newer than last_cid (newest-first)."""
    try:
        resp = requests.get(
            BSKY_URL,
            params={"actor": ACTOR, "limit": 20},
            timeout=15
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        log.error("Fetch error: %s", e)
        return [], last_cid

    posts = data.get("feed", [])
    new_posts = []
    new_last_cid = last_cid

    for item in posts:
        post = item.get("post", {})
        cid = post.get("cid", "")
        if cid == last_cid:
            break  # hit the watermark, stop
        new_posts.append(post)

    # New last_cid is the most recent post (first in feed)
    if posts:
        new_last_cid = posts[0]["post"]["cid"]

    return new_posts, new_last_cid


def main():
    log.info("geo_monitor starting. Actor=%s, interval=%ds", ACTOR, POLL_INTERVAL)
    last_cid = load_last_seen_cid()
    log.info("Resuming from CID: %s", last_cid)

    while True:
        new_posts, new_last_cid = fetch_new_posts(last_cid)

        if new_posts:
            log.info("%d new post(s) detected", len(new_posts))
            for post in reversed(new_posts):  # process oldest-first
                record = post.get("record", {})
                text = record.get("text", "")
                created_at = record.get("createdAt", "")
                cid = post.get("cid", "")
                log.info("[%s] %s", created_at, text[:200])
                if is_material(text):
                    write_alert(text, created_at, cid)
            last_cid = new_last_cid
            save_last_seen_cid(last_cid)
        else:
            log.debug("No new posts. Last CID: %s", last_cid)

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
