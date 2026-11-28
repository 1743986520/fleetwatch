"""Sliding-window rate limiter for sandbox remediation.

Restarts are the only mutating action FleetWatch can take, and they are
capped per hour. When the budget is exhausted the policy degrades to
notify-only instead of acting.
"""

from __future__ import annotations

import time
from typing import Callable


class RestartBudget:
    def __init__(
        self,
        max_per_hour: int,
        window_seconds: float = 3600.0,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.max_per_hour = max_per_hour
        self.window_seconds = window_seconds
        self._now = now_fn
        self._events: list[float] = []

    def _prune(self) -> None:
        cutoff = self._now() - self.window_seconds
        self._events = [t for t in self._events if t > cutoff]

    def allow(self) -> bool:
        """True if a restart would fit inside the current window."""
        self._prune()
        return len(self._events) < self.max_per_hour

    def consume(self) -> bool:
        """Reserve one restart slot. Returns False when the budget is spent."""
        if not self.allow():
            return False
        self._events.append(self._now())
        return True

    def remaining(self) -> int:
        self._prune()
        return max(0, self.max_per_hour - len(self._events))
