"""In-memory failure limiter for login attempts (R12).

Idea: remember the times of recent failures per key. When a key has
`max_failures` failures inside the last `window_seconds`, it is blocked until
the oldest of those failures falls out of the window.

Limits of this design (documented on purpose):
  * State lives in memory, so it resets when the server restarts.
  * It is per process. We run one process, so that is fine here.
"""
import math
import threading
import time
from collections import deque


class FailureLimiter:
    def __init__(self, max_failures, window_seconds, max_keys=10_000, clock=time.monotonic):
        if max_failures < 1 or window_seconds <= 0 or max_keys < 1:
            raise ValueError("max_failures and max_keys must be >= 1 and window_seconds > 0")
        self.max_failures = max_failures
        self.window = window_seconds
        self.max_keys = max_keys
        self._clock = clock          # injectable so tests need no real waiting
        self._lock = threading.Lock()  # Flask's dev server is threaded
        self._failures = {}          # key -> deque of failure times

    def _prune(self, key, now):
        """Drop failures older than the window. Returns the deque, or None if nothing is left."""
        times = self._failures.get(key)
        if times is None:
            return None
        while times and times[0] <= now - self.window:
            times.popleft()
        if not times:
            del self._failures[key]
            return None
        return times

    def retry_after(self, key):
        """0 if the key may try now, otherwise the whole seconds to wait."""
        with self._lock:
            now = self._clock()
            times = self._prune(key, now)
            if times is None or len(times) < self.max_failures:
                return 0
            return max(1, math.ceil(times[0] + self.window - now))

    def record_failure(self, key):
        with self._lock:
            now = self._clock()
            times = self._prune(key, now)
            if times is None:
                times = deque(maxlen=self.max_failures)
                self._failures[key] = times
            times.append(now)
            if len(self._failures) > self.max_keys:
                self._make_room(now)

    def reset(self, key):
        """Forget a key (called after a successful login)."""
        with self._lock:
            self._failures.pop(key, None)

    def _make_room(self, now):
        """Keep memory bounded: drop expired keys first, then the oldest keys."""
        for key in list(self._failures):
            self._prune(key, now)
        while len(self._failures) > self.max_keys:
            oldest = next(iter(self._failures))
            del self._failures[oldest]