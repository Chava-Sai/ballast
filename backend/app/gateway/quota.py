"""Header-driven quota tracking and predictive admission control.

Groq returns `x-ratelimit-*` headers on every response (requests = per *day*, tokens = per
*minute*). We merge those authoritative snapshots with local sliding-window accounting, so
the router can predict whether a request fits *before* sending it, and route elsewhere
instead of eating a 429.

The headers carry no requests-per-minute or tokens-per-day figure, so those two start from
config. If the provider lowers them, the first 429 teaches the new value: Groq's error names
the exhausted limit ("... on requests per minute (RPM): Limit 10, Used 10 ..."), and a 429 that
neither the daily nor the token budget explains is read as the per-minute request limit.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.gateway.types import RateLimitInfo

_DURATION_RE = re.compile(r"(?P<value>\d+(?:\.\d+)?)(?P<unit>ms|h|m|s)")
_LIMIT_RE = re.compile(r"\((?P<kind>RPM|RPD|TPM|TPD)\)\s*:\s*Limit\s+(?P<value>\d+)", re.IGNORECASE)


def parse_limit_message(message: str | None) -> tuple[str, int] | None:
    """Read the exhausted limit from a Groq 429 body, e.g. `(RPM): Limit 30, Used 30` -> ("rpm", 30)."""
    if not message:
        return None
    m = _LIMIT_RE.search(message)
    if not m:
        return None
    return m.group("kind").lower(), int(m.group("value"))


def parse_duration(raw: str | None) -> float | None:
    """Parse Groq-style durations such as `2m59.56s`, `7.66s`, `1h2m`, `250ms`, or `12`."""
    if raw is None:
        return None
    raw = raw.strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        pass
    total, matched = 0.0, False
    for m in _DURATION_RE.finditer(raw):
        matched = True
        value, unit = float(m.group("value")), m.group("unit")
        total += {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}[unit] * value
    return total if matched else None


def _int(headers: Mapping[str, str], name: str) -> int | None:
    value = headers.get(name)
    if value is None:
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


def parse_rate_headers(headers: Mapping[str, str]) -> RateLimitInfo | None:
    lower = {k.lower(): v for k, v in headers.items()}
    info = RateLimitInfo(
        limit_requests=_int(lower, "x-ratelimit-limit-requests"),
        remaining_requests=_int(lower, "x-ratelimit-remaining-requests"),
        reset_requests_s=parse_duration(lower.get("x-ratelimit-reset-requests")),
        limit_tokens=_int(lower, "x-ratelimit-limit-tokens"),
        remaining_tokens=_int(lower, "x-ratelimit-remaining-tokens"),
        reset_tokens_s=parse_duration(lower.get("x-ratelimit-reset-tokens")),
        retry_after_s=parse_duration(lower.get("retry-after")),
    )
    if all(v is None for v in vars(info).values()):
        return None
    return info


@dataclass
class Limits:
    rpm: int
    rpd: int
    tpm: int
    tpd: int

    @classmethod
    def from_config(cls, spec: Mapping[str, Any], multiplier: float = 1.0) -> Limits:
        return cls(
            rpm=int(spec.get("rpm", 30) * multiplier),
            rpd=int(spec.get("rpd", 1000) * multiplier),
            tpm=int(spec.get("tpm", 8000) * multiplier),
            tpd=int(spec.get("tpd", 200_000) * multiplier),
        )


DAY = 86_400.0
MINUTE = 60.0


class QuotaState:
    def __init__(self, deployment_id: str, limits: Limits, clock: Callable[[], float] = time.time) -> None:
        self.deployment_id = deployment_id
        self.limits = limits
        self.clock = clock
        self._requests: deque[float] = deque()
        self._tokens: deque[tuple[float, int]] = deque()
        self.header: RateLimitInfo | None = None
        self.header_at: float | None = None
        self.cooldown_until = 0.0
        self.rate_limited_count = 0
        self.learned: dict[str, int] = {}  # limits taught by 429s, overriding config

    # ---- updates -------------------------------------------------------------------------
    def record(self, tokens: int, at: float | None = None) -> None:
        at = self.clock() if at is None else at
        self._requests.append(at)
        self._tokens.append((at, max(0, tokens)))
        self._prune(self.clock())

    def observe(self, rate: RateLimitInfo | None, at: float | None = None) -> None:
        if rate is None:
            return
        at = self.clock() if at is None else at
        if rate.limit_requests:
            self.limits.rpd = rate.limit_requests
        if rate.limit_tokens:
            self.limits.tpm = rate.limit_tokens
        self.header, self.header_at = rate, at
        if rate.retry_after_s:
            self.cooldown_until = max(self.cooldown_until, at + rate.retry_after_s)

    def mark_rate_limited(
        self, rate: RateLimitInfo | None, at: float | None = None, message: str | None = None
    ) -> None:
        at = self.clock() if at is None else at
        self.rate_limited_count += 1
        self.observe(rate, at)
        if not (rate and rate.retry_after_s):
            self.cooldown_until = max(self.cooldown_until, at + 5.0)
        self._learn(rate, at, message)

    def _learn(self, rate: RateLimitInfo | None, at: float, message: str | None) -> None:
        """Adopt the limit a 429 reveals, so the next minute is planned against the real ceiling."""
        named = parse_limit_message(message)
        if named:
            kind, value = named
            if value > 0:
                setattr(self.limits, kind, value)
                self.learned[kind] = value
            return
        # No limit named: if the daily requests and the token budget both had room, the request
        # count in the trailing minute is the only budget left that could have been exhausted.
        requests_left = rate.remaining_requests if rate else None
        tokens_left = rate.remaining_tokens if rate else None
        if (requests_left is None or requests_left > 0) and (tokens_left is None or tokens_left > 0):
            used = self._requests_since(at - MINUTE)
            if 0 < used < self.limits.rpm:
                self.limits.rpm = used
                self.learned["rpm"] = used

    def _prune(self, now: float) -> None:
        while self._requests and self._requests[0] <= now - DAY:
            self._requests.popleft()
        while self._tokens and self._tokens[0][0] <= now - DAY:
            self._tokens.popleft()

    # ---- estimates -----------------------------------------------------------------------
    def _tokens_since(self, since: float) -> int:
        return sum(t for ts, t in self._tokens if ts > since)

    def _requests_since(self, since: float) -> int:
        return sum(1 for ts in self._requests if ts > since)

    def remaining_requests_minute(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        return max(0, self.limits.rpm - self._requests_since(now - MINUTE))

    def remaining_requests_day(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        estimate = self.limits.rpd - self._requests_since(now - DAY)
        h = self.header
        if h and h.remaining_requests is not None and self.header_at is not None:
            if now < self.header_at + (h.reset_requests_s or DAY):
                estimate = min(estimate, h.remaining_requests - self._requests_since(self.header_at))
        return max(0, estimate)

    def remaining_tokens_minute(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        estimate = self.limits.tpm - self._tokens_since(now - MINUTE)
        h = self.header
        if h and h.remaining_tokens is not None and self.header_at is not None:
            if now < self.header_at + (h.reset_tokens_s or MINUTE):
                estimate = min(estimate, h.remaining_tokens - self._tokens_since(self.header_at))
        return max(0, estimate)

    def remaining_tokens_day(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        return max(0, self.limits.tpd - self._tokens_since(now - DAY))

    def headroom(self, now: float | None = None) -> dict[str, float]:
        now = self.clock() if now is None else now
        return {
            "rpm": self.remaining_requests_minute(now) / max(1, self.limits.rpm),
            "rpd": self.remaining_requests_day(now) / max(1, self.limits.rpd),
            "tpm": self.remaining_tokens_minute(now) / max(1, self.limits.tpm),
            "tpd": self.remaining_tokens_day(now) / max(1, self.limits.tpd),
        }

    def seconds_until_tokens(self, needed: int, now: float | None = None) -> float:
        """How long until `needed` tokens fit in the trailing-minute window."""
        now = self.clock() if now is None else now
        deficit = needed - self.remaining_tokens_minute(now)
        if deficit <= 0:
            return 0.0
        freed = 0
        for ts, t in self._tokens:
            if ts <= now - MINUTE:
                continue
            freed += t
            if freed >= deficit:
                return max(0.0, ts + MINUTE - now)
        return MINUTE

    def admit(
        self, est_tokens: int, now: float | None = None, reserve_requests: int = 0, min_headroom: float = 0.0
    ) -> tuple[bool, str]:
        now = self.clock() if now is None else now
        if now < self.cooldown_until:
            return False, f"cooling down {self.cooldown_until - now:.1f}s after 429"
        if self.remaining_requests_minute(now) < 1:
            return False, "requests/min exhausted"
        if self.remaining_requests_day(now) <= reserve_requests:
            return False, f"daily requests at reserve ({reserve_requests})"
        tpm_left = self.remaining_tokens_minute(now)
        if tpm_left < est_tokens:
            return False, f"tokens/min: need {est_tokens}, have {tpm_left}"
        if self.remaining_tokens_day(now) < est_tokens:
            return False, "tokens/day exhausted"
        if min_headroom > 0 and (tpm_left - est_tokens) / max(1, self.limits.tpm) < min_headroom:
            return False, f"headroom below {min_headroom:.0%} for low-priority work"
        return True, "ok"

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = self.clock() if now is None else now
        return {
            "deployment": self.deployment_id,
            "limits": vars(self.limits).copy(),
            "remaining": {
                "rpm": self.remaining_requests_minute(now),
                "rpd": self.remaining_requests_day(now),
                "tpm": self.remaining_tokens_minute(now),
                "tpd": self.remaining_tokens_day(now),
            },
            "headroom": self.headroom(now),
            "cooldown_s": max(0.0, self.cooldown_until - now),
            "rate_limited_count": self.rate_limited_count,
            "header_age_s": (now - self.header_at) if self.header_at else None,
            "source": "headers" if self.header_at else "local-estimate",
            "learned": dict(self.learned),
        }


class QuotaTracker:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self.states: dict[str, QuotaState] = {}

    def register(self, deployment_id: str, limits: Limits) -> QuotaState:
        state = QuotaState(deployment_id, limits, self.clock)
        self.states[deployment_id] = state
        return state

    def get(self, deployment_id: str) -> QuotaState:
        return self.states[deployment_id]

    def snapshot(self) -> list[dict[str, Any]]:
        now = self.clock()
        return [s.snapshot(now) for s in self.states.values()]
