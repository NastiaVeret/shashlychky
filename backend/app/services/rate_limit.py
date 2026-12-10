"""In-memory sliding-window rate limiter.

Guards expensive endpoints (recipe generation calls Gemini) against bursts from one client and
against the whole service eating the model quota. State lives in the process: Cloud Run runs up
to `--max-instances` copies, so the effective limit is at most that many times the configured
one. Good enough to stop abuse and runaway clients without adding Redis.

Not thread-safe on purpose: it is used from the event loop only, and `hit` never awaits.
"""

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

# Past this many tracked keys, idle ones are dropped so spoofed or rotating keys cannot grow
# memory without bound.
MAX_TRACKED_KEYS = 10_000


@dataclass(frozen=True, slots=True)
class Limit:
    requests: int
    window_seconds: float


class SlidingWindowLimiter:
    def __init__(self, limits: list[Limit], clock: Callable[[], float] = time.monotonic) -> None:
        self._limits = [lim for lim in limits if lim.requests > 0]
        self._window = max((lim.window_seconds for lim in self._limits), default=0.0)
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float | None:
        """Record a request for `key`. Returns None if allowed, else seconds until it would be.

        A rejected request is not recorded, so a client hammering the endpoint is let back in
        as soon as its window frees up.
        """
        if not self._limits:
            return None
        now = self._clock()
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= MAX_TRACKED_KEYS:
                self._evict_idle(now)
            hits = self._hits[key] = deque()
        while hits and hits[0] <= now - self._window:
            hits.popleft()

        retry_after = 0.0
        for lim in self._limits:
            start = now - lim.window_seconds
            # `hits` is sorted; count the ones inside this limit's window from the right.
            in_window = 0
            for t in reversed(hits):
                if t <= start:
                    break
                in_window += 1
            if in_window >= lim.requests:
                # The oldest hit that still counts must leave the window first.
                oldest_counted = hits[len(hits) - lim.requests]
                retry_after = max(retry_after, oldest_counted + lim.window_seconds - now)
        if retry_after > 0:
            return retry_after
        hits.append(now)
        return None

    def reset(self) -> None:
        self._hits.clear()

    def _evict_idle(self, now: float) -> None:
        cutoff = now - self._window
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
            del self._hits[key]


def retry_after_header(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))
