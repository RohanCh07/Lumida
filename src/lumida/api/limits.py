"""How often someone may try to log in: a small in-memory limiter (one Lumida process
serves the API, so no shared store is needed).

Two limits apply to every login attempt, counted before the password is checked:
- per client address: ``LUMIDA_LOGIN_ATTEMPTS_PER_MINUTE`` (default 10), so one machine
  can't spray passwords across many accounts or keep re-locking one;
- per email: ``LUMIDA_LOGIN_ATTEMPTS_PER_HOUR`` (default 20), so many machines can't
  either.

Over a limit, the API answers 429 with ``Retry-After`` and doesn't touch the password or
the account's lockout counter.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable

# At most this many addresses or emails are remembered at once (memory stays bounded).
MAX_KEYS = 50_000


class SlidingWindowLimiter:
    """At most ``limit`` events per ``window`` seconds for each key."""

    def __init__(
        self, limit: int, window: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> float:
        """Record an attempt. Returns 0 if allowed, else the seconds until the next one is."""
        if self.limit <= 0:
            return 0.0  # 0 = no limit
        now = self._clock()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                if len(self._events) >= MAX_KEYS:
                    self._prune(now)
                events = self._events.setdefault(key, deque())
            while events and events[0] <= now - self.window:
                events.popleft()
            if len(events) >= self.limit:
                return max(events[0] + self.window - now, 1.0)
            events.append(now)
            return 0.0

    def _prune(self, now: float) -> None:
        for key in [k for k, v in self._events.items() if not v or v[-1] <= now - self.window]:
            del self._events[key]
        if len(self._events) >= MAX_KEYS:  # still full: drop the oldest half
            for key in sorted(self._events, key=lambda k: self._events[k][-1])[: MAX_KEYS // 2]:
                del self._events[key]


class LoginLimits:
    def __init__(self, per_address_per_minute: int = 10, per_email_per_hour: int = 20) -> None:
        self.by_address = SlidingWindowLimiter(per_address_per_minute, 60.0)
        self.by_email = SlidingWindowLimiter(per_email_per_hour, 3600.0)

    def check(self, address: str, email: str) -> int:
        """0 if this attempt may go ahead, else whole seconds to wait."""
        wait = self.by_address.hit(address)
        if not wait:
            wait = self.by_email.hit(email.strip().lower()[:320])
        return math.ceil(wait)
