"""Per-user sliding-window rate limiter (M1-06)."""

from __future__ import annotations

from collections import deque
import math
import time


class SlidingWindowRateLimiter:
    """In-memory per-user sliding window limiter with clean Redis-swappable interface."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self._max_requests = max(1, int(max_requests))
        self._window_seconds = max(1, int(window_seconds))
        self._events: dict[str, deque[float]] = {}

    @property
    def max_requests(self) -> int:
        return self._max_requests

    def set_max_requests(self, max_requests: int) -> None:
        self._max_requests = max(1, int(max_requests))

    def check(self, key: str, now: float | None = None) -> tuple[bool, int, int]:
        """Record a hit if allowed and return (allowed, remaining, retry_after_seconds)."""
        current = now if now is not None else time.monotonic()
        cutoff = current - self._window_seconds
        bucket = self._events.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self._max_requests:
            retry_after = max(1, math.ceil(self._window_seconds - (current - bucket[0])))
            return False, 0, retry_after

        bucket.append(current)
        remaining = max(0, self._max_requests - len(bucket))
        return True, remaining, 0
