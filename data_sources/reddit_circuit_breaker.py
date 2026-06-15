"""
data_sources/reddit_circuit_breaker.py — Session-scoped circuit breaker for Reddit API.

After THRESHOLD consecutive 403 responses across any Reddit caller, the circuit
opens and all callers skip requests for the rest of the process lifetime.
A single non-403 response resets the counter.

Usage:
    from data_sources.reddit_circuit_breaker import reddit_cb

    if reddit_cb.is_open():
        return []  # skip
    resp = requests.get(...)
    if resp.status_code == 403:
        reddit_cb.record_403()
        return []
    else:
        reddit_cb.record_success()
"""

import logging
import threading

logger = logging.getLogger(__name__)

THRESHOLD = 3


class _RedditCircuitBreaker:
    def __init__(self, threshold: int = THRESHOLD):
        self._threshold = threshold
        self._consecutive_403 = 0
        self._open = False
        self._logged_open = False
        self._lock = threading.Lock()

    def is_open(self) -> bool:
        return self._open

    def record_403(self) -> None:
        with self._lock:
            self._consecutive_403 += 1
            if self._consecutive_403 >= self._threshold and not self._open:
                self._open = True
                if not self._logged_open:
                    logger.warning(
                        "Reddit API unavailable -- circuit open "
                        "(%d consecutive 403s). Skipping Reddit for this session.",
                        self._consecutive_403,
                    )
                    self._logged_open = True

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_403 = 0


reddit_cb = _RedditCircuitBreaker()
