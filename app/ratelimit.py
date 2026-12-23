"""A small in-memory sliding-window rate limiter, keyed by client IP and bucket.

Hisaab runs as one process on one free instance, so memory is the right store: no
Redis to sign up for. Limits reset when the instance restarts, which is acceptable for
slowing down password guessing and runaway clients.
"""

import threading
import time
from collections import defaultdict, deque

# bucket -> (requests, seconds)
LIMITS: dict[str, tuple[int, int]] = {
    "login": (10, 300),
    "magic": (5, 900),
    "signup": (5, 3600),
    "mcp": (120, 60),
    "oauth": (30, 60),
    "api": (240, 60),
    "public": (60, 60),
    "pdf": (20, 60),
}


class RateLimiter:
    def __init__(self, limits: dict[str, tuple[int, int]]):
        self.limits = limits
        self.hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, bucket: str, key: str) -> int | None:
        """Record a hit. Returns None if allowed, or the seconds to wait if over the limit."""
        allowed, window = self.limits[bucket]
        now = time.monotonic()
        with self.lock:
            hits = self.hits[(bucket, key)]
            while hits and hits[0] <= now - window:
                hits.popleft()
            if len(hits) >= allowed:
                return int(hits[0] + window - now) + 1
            hits.append(now)
            if len(self.hits) > 50_000:  # never grow without bound
                self.hits.clear()
        return None

    def reset(self) -> None:
        with self.lock:
            self.hits.clear()


limiter = RateLimiter(LIMITS)
