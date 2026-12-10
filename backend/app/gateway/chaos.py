"""Fault injection for resilience demos and tests.

Wraps any provider (live or mock) so outages, error bursts, latency spikes, and forced 429s
can be injected at runtime from the Control Room, then watched in traces, breaker state,
fallback routing, SLO burn rates, and the Decision Log.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.gateway.providers.base import Provider, StreamEvent
from app.gateway.types import ChatRequest, ProviderError, RateLimitedError, RateLimitInfo


@dataclass
class ProviderFaults:
    error_rate: float = 0.0  # probability of a 503 before streaming
    extra_latency_ms: int = 0
    outage: bool = False  # every call fails (connection error)
    force_rate_limit: bool = False  # every call returns 429


@dataclass
class ChaosState:
    providers: dict[str, ProviderFaults] = field(default_factory=dict)
    rng: random.Random = field(default_factory=lambda: random.Random(7))

    def for_provider(self, name: str) -> ProviderFaults:
        return self.providers.setdefault(name, ProviderFaults())

    def reset(self) -> None:
        self.providers.clear()

    def snapshot(self) -> dict[str, Any]:
        return {name: vars(f).copy() for name, f in self.providers.items()}


class ChaosWrapper:
    def __init__(self, inner: Provider, chaos: ChaosState) -> None:
        self.inner = inner
        self.chaos = chaos
        self.name = inner.name

    async def list_models(self) -> list[str] | None:
        faults = self.chaos.for_provider(self.name)
        if faults.outage:  # health probes see the outage too
            return None
        return await self.inner.list_models()

    async def aclose(self) -> None:
        await self.inner.aclose()

    async def stream(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None = None
    ) -> AsyncIterator[StreamEvent]:
        faults = self.chaos.for_provider(self.name)
        if faults.extra_latency_ms:
            await asyncio.sleep(faults.extra_latency_ms / 1000)
        if faults.outage:
            raise ProviderError(f"[chaos] {self.name} unreachable (injected outage)", status=None)
        if faults.force_rate_limit:
            raise RateLimitedError(
                f"[chaos] {self.name} returned 429 (injected)",
                status=429,
                rate=RateLimitInfo(retry_after_s=10.0, remaining_tokens=0),
            )
        if faults.error_rate and self.chaos.rng.random() < faults.error_rate:
            raise ProviderError(f"[chaos] {self.name} returned 503 (injected)", status=503)
        async for event in self.inner.stream(model, req, extra):
            yield event
