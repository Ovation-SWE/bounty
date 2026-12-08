"""Meter: charge points for time in use, and stop the app when they run out.

Two ways to feed it, pick one:
  - your own clock: call tick(seconds) with the real usage since the last call (e.g. audio played)
  - wall time: start(), then update() every few seconds, then stop()
It spends what's owed every `flush_every` seconds and on stop(), and calls on_exhausted() once when
the balance (minus queued and owed spends) reaches zero. Your app must stop paid usage then.
"""

from __future__ import annotations

import math
import time
from typing import Callable

from .client import Bounty


class Meter:
    def __init__(self, bounty: Bounty, *, minutes_per_point: float | None = None,
                 points_per_minute: float | None = None, item: str = "usage", flush_every: float = 60,
                 on_exhausted: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic):
        if (minutes_per_point is None) == (points_per_minute is None):
            raise ValueError("Give exactly one of minutes_per_point or points_per_minute.")
        ppm = points_per_minute if points_per_minute is not None else 1 / minutes_per_point
        if ppm <= 0:
            raise ValueError("The rate must be above 0.")
        self.bounty = bounty
        self.rate = ppm / 60  # points per second
        self.item = item
        self.flush_every = flush_every
        self.on_exhausted = on_exhausted
        self.clock = clock
        self.owed = 0.0
        self.running = False
        self._last = clock()
        self._last_flush = clock()
        self._fired = False

    def remaining(self) -> float:
        w = self.bounty.cached()
        return (w.available if w else 0.0) - self.owed

    def allowed(self) -> bool:
        return self.remaining() > 0

    def start(self) -> bool:
        """Begin metering. Returns False (and calls on_exhausted) if there's nothing to spend."""
        if not self.bounty.can_spend():
            self._exhaust()
            return False
        self._fired = False
        self.running = True
        self._last = self.clock()
        return True

    def update(self) -> None:
        if self.running:
            t = self.clock()
            self.tick(t - self._last)
            self._last = t

    def tick(self, seconds: float) -> None:
        if seconds <= 0:
            return
        self.owed += seconds * self.rate
        if self.clock() - self._last_flush >= self.flush_every:
            self.flush()
        if not self.allowed():
            self.flush()
            self._exhaust()

    def stop(self) -> None:
        self.update()
        self.running = False
        self.flush()

    def flush(self) -> None:
        self._last_flush = self.clock()
        pts = math.floor(self.owed * 100) / 100
        if pts > 0:
            self.owed -= pts
            self.bounty.spend(pts, self.item)

    def _exhaust(self) -> None:
        self.running = False
        if not self._fired:
            self._fired = True
            if self.on_exhausted:
                self.on_exhausted()
