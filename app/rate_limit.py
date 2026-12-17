"""In-memory sliding-window rate limiter (per-process).

TODO(prod): swap for Redis-backed limiter when running multiple workers.
"""
from __future__ import annotations

import threading
import time
from collections import deque


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_seconds: int = 60) -> bool:
        if limit <= 0:
            return False
        now = time.time()
        cutoff = now - window_seconds
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = deque()
                self._hits[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            # Opportunistic cleanup to bound memory.
            if len(self._hits) > 10_000:
                for k in list(self._hits):
                    if not self._hits[k] or self._hits[k][-1] < cutoff:
                        del self._hits[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()
