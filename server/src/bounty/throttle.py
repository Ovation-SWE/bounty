"""Attempt limits for the doors anyone can knock on: logging in, signing up, password reset links, and checking
your current password. Kept in memory (a restart forgets them), per server process.

Each limit counts events per key (a name, or the caller's address) in a sliding window. Logins count only failures
(a right password clears the name's count); sign-ups count every attempt. Behind a proxy every caller may share one
address, so address limits are looser than name limits.
"""

import threading
import time
from collections import deque
from math import ceil


class Limited(ValueError):
    status = 429

    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class Limit:
    def __init__(self, limit: int, window: float, what: str):
        self.limit, self.window, self.what = limit, window, what
        self.hits: dict[str, deque] = {}
        self.lock = threading.Lock()

    def _recent(self, key: str, t: float) -> deque:
        q = self.hits.get(key)
        if q is None:
            q = self.hits[key] = deque()
        while q and q[0] <= t - self.window:
            q.popleft()
        return q

    def check(self, key: str | None) -> None:
        """Raise Limited if `key` has used up its attempts."""
        if not key:
            return
        t = time.monotonic()
        with self.lock:
            q = self._recent(key, t)
            if len(q) >= self.limit:
                wait = max(1, ceil(q[0] + self.window - t))
                mins = max(1, ceil(wait / 60))
                raise Limited(f"Too many {self.what}. Try again in {mins} minute{'s' if mins != 1 else ''}.", wait)

    def hit(self, key: str | None) -> None:
        if not key:
            return
        t = time.monotonic()
        with self.lock:
            self._recent(key, t).append(t)
            if len(self.hits) > 10_000:  # forget keys with nothing recent, so the table can't grow without end
                for k in [k for k, q in self.hits.items() if not q or q[-1] <= t - self.window]:
                    del self.hits[k]

    def clear(self, key: str | None) -> None:
        with self.lock:
            self.hits.pop(key or "", None)


class Limits:
    """One server's limits."""

    def __init__(self):
        self.login_name = Limit(10, 15 * 60, "wrong passwords for this name")
        self.login_addr = Limit(50, 15 * 60, "wrong passwords from here")
        self.signup_addr = Limit(20, 60 * 60, "sign-ups from here")
        self.reset_addr = Limit(20, 15 * 60, "tries with reset links from here")
        self.password_user = Limit(10, 15 * 60, "wrong passwords")
