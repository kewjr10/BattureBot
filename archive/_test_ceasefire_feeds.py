"""
_test_ceasefire_feeds.py — Standalone smoke test for news_rss + bluesky_reader.

Wires both feed fetchers together exactly as macro_scorer.check_ceasefire_score
will when it lands, prints a sample confirmation score, and exits non-zero only
if the modules themselves raise — empty results from a live API are expected
behaviour during quiet news cycles and DO NOT fail the run.

Usage:
    python _test_ceasefire_feeds.py
    python _test_ceasefire_feeds.py --offline   # mock all network, fast CI smoke

This file is a research / validation harness — not a production integration.
The real wiring will live in macro_scorer.check_ceasefire_score once that
function is built in a follow-up task.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from unittest.mock import patch

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import bluesky_reader  # noqa: E402
import news_rss  # noqa: E402

LOG_PATH = os.path.join(_REPO_ROOT, "logs", "feed_fetcher_build.log")


def _setup_logging() -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def _offline_mocks():
    """
    Mock-only patches used by --offline. Returns the list of patch ctxmgrs.
    Synthesises one fresh ceasefire RSS item from BBC, one Bluesky post from
    reuters.com — enough to verify weighting works end to end.
    """
    from email.utils import format_datetime
    from datetime import datetime, timezone

    now = time.time()
    fresh = format_datetime(datetime.fromtimestamp(now - 300, tz=timezone.utc))
    rss_body = f"""<?xml version='1.0'?>
<rss version='2.0'><channel>
  <item>
    <title>Ceasefire agreement signed</title>
    <description>Multi-party truce reached overnight.</description>
    <link>https://example.com/news</link>
    <pubDate>{fresh}</pubDate>
  </item>
</channel></rss>""".encode("utf-8")

    def _rss_http(url):
        return rss_body  # any source returns the same payload offline

    bsky_fresh = datetime.fromtimestamp(now - 300, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    bsky_payload = {
        "feed": [{
            "post": {
                "uri":         "at://did:plc:reuters/feed.post/1",
                "author":      {"handle": "reuters.com", "did": "did:plc:reuters"},
                "record":      {"text": "Ceasefire confirmed by both sides",
                                "createdAt": bsky_fresh},
                "likeCount":   100,
                "repostCount": 50,
            }
        }]
    }
    return [
        patch.object(news_rss, "_http_get", side_effect=_rss_http),
        patch.object(bluesky_reader, "_http_get_json", return_value=bsky_payload),
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true",
                        help="Use mocked feed payloads (no network)")
    parser.add_argument("--window-hours", type=int, default=6)
    args = parser.parse_args()

    _setup_logging()
    log = logging.getLogger("ceasefire_smoke")
    log.info("=" * 60)
    log.info("Ceasefire feed smoke test — offline=%s window_hours=%d",
             args.offline, args.window_hours)
    log.info("=" * 60)

    ctxmgrs = _offline_mocks() if args.offline else []
    for cm in ctxmgrs:
        cm.__enter__()

    try:
        # 1. RSS confirmation
        log.info("Step 1/3: scanning RSS sources...")
        rss_result = news_rss.check_ceasefire_mentions(window_hours=args.window_hours)
        log.info("RSS: %d total matches across %d sources confirming: %s",
                 rss_result["total_count"],
                 len(rss_result["sources_confirming"]),
                 rss_result["sources_confirming"])

        # 2. Bluesky confirmation
        log.info("Step 2/3: scanning Bluesky default handles...")
        bsky_result = bluesky_reader.check_ceasefire_bluesky(
            window_hours=args.window_hours,
        )
        log.info("Bluesky: %d total matches across %d handles confirming: %s",
                 bsky_result["total_count"],
                 len(bsky_result["sources_confirming"]),
                 bsky_result["sources_confirming"])

        # 3. Apply credibility weighting using the existing source-weight table.
        log.info("Step 3/3: applying source-weight credibility scoring...")
        rss_score = news_rss.score_source_confirmations(rss_result)
        # Treat Bluesky outlet handles equivalent to their RSS bloc — pull weights
        # from data/ceasefire_sources.json -> bluesky_handles.
        bsky_weights = _load_bluesky_weights()
        bsky_score = news_rss.score_source_confirmations(bsky_result, source_weights=bsky_weights)

        total = round(rss_score + bsky_score, 4)
        log.info("=" * 60)
        log.info("rss_score       = %.4f", rss_score)
        log.info("bluesky_score   = %.4f", bsky_score)
        log.info("CEASEFIRE TOTAL = %.4f  (threshold 2.0 -> %s)",
                 total, "CONFIRMED" if total >= 2.0 else "below threshold")
        log.info("=" * 60)

        summary = {
            "rss":     rss_result,
            "bluesky": bsky_result,
            "weighted_scores": {
                "rss":     rss_score,
                "bluesky": bsky_score,
                "total":   total,
            },
        }
        log.info("Full summary JSON:\n%s", json.dumps(_safe(summary), indent=2)[:4000])

    except Exception as e:
        log.exception("Smoke test raised — modules are not feed-fetcher safe: %s", e)
        return 1
    finally:
        for cm in ctxmgrs:
            cm.__exit__(None, None, None)

    return 0


def _load_bluesky_weights() -> dict:
    """Map each Bluesky handle in ceasefire_sources.json to its weight."""
    path = os.path.join(_REPO_ROOT, "data", "ceasefire_sources.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {h: 0.5 for h in bluesky_reader.DEFAULT_HANDLES}
    handles_cfg = (cfg.get("hormuz_structural", {})
                       .get("bluesky_handles", {})
                       .get("handles", []))
    weights = {}
    for h in handles_cfg:
        if not isinstance(h, dict):
            continue
        name = h.get("handle")
        if not name:
            continue
        try:
            weights[name] = float(h.get("weight", 0.5))
        except (TypeError, ValueError):
            weights[name] = 0.5
    # check_ceasefire_bluesky's sources_confirming list uses handles as keys.
    return weights


def _safe(obj):
    """Make obj JSON-safe (drop datetime, etc.)."""
    if isinstance(obj, dict):
        return {k: _safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_safe(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


if __name__ == "__main__":
    sys.exit(main())
