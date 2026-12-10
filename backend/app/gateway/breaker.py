"""Per-provider circuit breakers (closed -> open -> half-open -> closed).

Only *failures* (5xx, timeouts, connection errors) trip a breaker. 429s are quota signals,
handled by the quota tracker, so a busy-but-healthy provider is never marked as down.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import Enum


class BreakerState(str, Enum):
    CLOSED = "closed"
    HALF_OPEN = "half_open"
    OPEN = "open"


TransitionHook = Callable[[str, BreakerState, BreakerState, str], None]


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        failure_threshold: int = 3,
        cooldown_s: float = 30.0,
        clock: Callable[[], float] = time.time,
        on_transition: TransitionHook | None = None,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.cooldown_s = cooldown_s
        self.clock = clock
        self.on_transition = on_transition
        self.state = BreakerState.CLOSED
        self.consecutive_failures = 0
        self.opened_at = 0.0
        self._probe_in_flight = False
        self.last_error = ""

    def _transition(self, new: BreakerState, reason: str) -> None:
        old, self.state = self.state, new
        if old != new and self.on_transition:
            self.on_transition(self.name, old, new, reason)

    def allow(self) -> bool:
        if self.state == BreakerState.CLOSED:
            return True
        if self.state == BreakerState.OPEN:
            if self.clock() - self.opened_at >= self.cooldown_s:
                self._transition(BreakerState.HALF_OPEN, "cooldown elapsed; probing")
            else:
                return False
        # HALF_OPEN: allow a single probe request at a time
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._probe_in_flight = False
        self.consecutive_failures = 0
        if self.state != BreakerState.CLOSED:
            self._transition(BreakerState.CLOSED, "probe succeeded")

    def record_failure(self, error: str = "") -> None:
        self._probe_in_flight = False
        self.last_error = error[:300]
        self.consecutive_failures += 1
        if self.state == BreakerState.HALF_OPEN or self.consecutive_failures >= self.failure_threshold:
            self.opened_at = self.clock()
            self._transition(BreakerState.OPEN, f"{self.consecutive_failures} consecutive failures: {error[:120]}")

    def release_probe(self) -> None:
        """Release a half-open probe slot without a verdict (e.g. request was rate limited)."""
        self._probe_in_flight = False

    def snapshot(self) -> dict[str, object]:
        remaining = 0.0
        if self.state == BreakerState.OPEN:
            remaining = max(0.0, self.cooldown_s - (self.clock() - self.opened_at))
        return {
            "provider": self.name,
            "state": self.state.value,
            "consecutive_failures": self.consecutive_failures,
            "reopen_in_s": round(remaining, 1),
            "last_error": self.last_error,
        }
