"""Request and egress limits for a single process."""

from threading import Lock
import time


class Busy(Exception):
    """No generator available within the queue and time limits."""


class Budget:
    """A single process-wide token bucket. Does not need an IP address or cookies."""

    def __init__(self, burst, per_minute, clock=time.monotonic):
        self.burst = self.credit = burst
        self.per_second = per_minute / 60
        self.clock = clock
        self.updated = clock()
        self.lock = Lock()

    def take(self, amount=1, *, check_only=False):
        with self.lock:
            now = self.clock()
            self.credit = min(self.burst, self.credit + (now - self.updated) * self.per_second)
            self.updated = now
            if self.credit < amount:
                return False
            if not check_only:
                self.credit -= amount
            return True
