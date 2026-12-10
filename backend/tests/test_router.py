"""Gateway routing behaviour with scripted fake providers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.gateway.breaker import BreakerState, CircuitBreaker
from app.gateway.ledger import LedgerEntry
from app.gateway.pricing import PriceBook
from app.gateway.quota import Limits, QuotaTracker
from app.gateway.router import DeploymentSpec, Gateway, RoutingPolicy
from app.gateway.types import (
    ChatRequest,
    NoCapacityError,
    ProviderError,
    ProviderResponse,
    RateLimitedError,
    RateLimitInfo,
    Usage,
)


class ScriptedProvider:
    """Each call pops the next behaviour: 'ok', '429', '503', 'down'."""

    def __init__(self, name: str, script: list[str] | None = None, default: str = "ok") -> None:
        self.name = name
        self.script = list(script or [])
        self.default = default
        self.calls: list[str] = []

    async def list_models(self) -> list[str] | None:
        return None

    async def aclose(self) -> None:
        return None

    async def stream(self, model: str, req: ChatRequest, extra: dict[str, Any] | None = None) -> AsyncIterator[Any]:
        behaviour = self.script.pop(0) if self.script else self.default
        self.calls.append(f"{model}:{behaviour}")
        if behaviour == "429":
            raise RateLimitedError("429", status=429, rate=RateLimitInfo(retry_after_s=20, remaining_tokens=0))
        if behaviour == "503":
            raise ProviderError("503", status=503)
        if behaviour == "down":
            raise ProviderError("connection refused", status=None)
        yield ("delta", "hello ")
        yield ("delta", "world")
        yield (
            "done",
            ProviderResponse(
                "hello world",
                Usage(1000, 100, 400),
                model,
                "stop",
                200,
                RateLimitInfo(remaining_tokens=7000, limit_tokens=8000),
                12.0,
                5.0,
            ),
        )


def build(primary: ScriptedProvider, fallback: ScriptedProvider | None = None, **policy: Any) -> tuple[Gateway, list]:
    deployments = [
        DeploymentSpec("p-large", "primary", "big", "large", Limits(30, 1000, 8000, 200_000)),
        DeploymentSpec("p-small", "primary", "small", "small", Limits(30, 1000, 8000, 200_000)),
    ]
    providers: dict[str, Any] = {"primary": primary}
    if fallback:
        deployments.append(DeploymentSpec("f-large", "fallback", "fb", "large", Limits(20, 50, 20_000, 10**6)))
        providers["fallback"] = fallback
    quota = QuotaTracker()
    for d in deployments:
        quota.register(d.id, d.limits)
    breakers = {name: CircuitBreaker(name, failure_threshold=3, cooldown_s=30) for name in providers}
    ledger: list[LedgerEntry] = []

    async def record(e: LedgerEntry) -> None:
        ledger.append(e)

    async def no_sleep(_: float) -> None:
        return None

    pricing = PriceBook(
        {
            "current": "v",
            "versions": {
                "v": {
                    "models": {
                        "big": {"input": 1.0, "cached_input": 0.5, "output": 2.0},
                        "small": {"input": 0.5, "output": 1.0},
                        "fb": {"input": 0, "output": 0},
                    }
                }
            },
        }
    )
    gw = Gateway(
        deployments, providers, quota, breakers, pricing, RoutingPolicy(**policy), ledger=record, sleep=no_sleep
    )
    return gw, ledger


def req(**kw: Any) -> ChatRequest:
    return ChatRequest(messages=[{"role": "user", "content": "hi"}], max_tokens=100, **kw)


async def test_streams_and_bills_with_cached_tokens() -> None:
    gw, ledger = build(ScriptedProvider("primary"))
    events = [e async for e in gw.stream(req(tier="large"))]
    kinds = [k for k, _ in events]
    assert kinds == ["route", "delta", "delta", "done"]
    result = events[-1][1]
    assert result.deployment == "p-large" and not result.fallback_used
    assert result.cost_usd == pytest.approx((600 * 1.0 + 400 * 0.5 + 100 * 2.0) / 1e6)
    assert ledger[0].status == "ok" and ledger[0].cached_tokens == 400


async def test_429_fails_over_and_sets_cooldown() -> None:
    primary = ScriptedProvider("primary", ["429"])
    gw, ledger = build(primary)
    result = await gw.complete(req(tier="large"))
    assert result.deployment == "p-small"  # other tier on the same provider
    assert result.fallback_used
    assert [a.outcome for a in result.attempts] == ["rate_limited", "ok"]
    assert gw.breakers["primary"].state == BreakerState.CLOSED  # 429 is a quota signal, not a failure
    assert not gw.quota.get("p-large").admit(10)[0]  # cooling down per retry-after
    plan, skipped, _ = gw.plan(req(tier="large"), 500)
    assert [d.id for d in plan] == ["p-small"] and "cooling down" in skipped[0].detail
    assert [e.status for e in ledger] == ["rate_limited", "ok"]


async def test_retries_5xx_once_then_succeeds() -> None:
    gw, _ = build(ScriptedProvider("primary", ["503"]))
    result = await gw.complete(req(tier="large"))
    assert result.deployment == "p-large"
    assert [a.outcome for a in result.attempts] == ["error", "ok"]


async def test_outage_opens_breaker_and_routes_to_fallback() -> None:
    gw, _ = build(ScriptedProvider("primary", default="down"), ScriptedProvider("fallback"))
    result = await gw.complete(req(tier="large"))
    assert result.provider == "fallback" and result.fallback_used
    assert gw.breakers["primary"].state == BreakerState.OPEN
    # next request skips the open circuit without calling the provider
    calls_before = len(gw.providers["primary"].calls)  # type: ignore[attr-defined]
    result2 = await gw.complete(req(tier="large"))
    assert result2.provider == "fallback"
    assert len(gw.providers["primary"].calls) == calls_before  # type: ignore[attr-defined]


async def test_no_capacity_raises_with_attempt_log() -> None:
    gw, _ = build(ScriptedProvider("primary", default="down"))
    with pytest.raises(NoCapacityError) as err:
        await gw.complete(req(tier="small"))
    assert any(a.outcome == "error" for a in err.value.attempts)


async def test_low_priority_needs_headroom_and_pauses_under_degradation() -> None:
    gw, _ = build(ScriptedProvider("primary"))
    gw.quota.get("p-small").record(6000)
    gw.quota.get("p-large").record(6000)
    with pytest.raises(NoCapacityError):
        await gw.complete(req(tier="small", priority="low"))
    assert (await gw.complete(req(tier="small"))).deployment == "p-small"  # interactive still served
    gw.policy.degradation_level = 2
    plan, skipped, _ = gw.plan(req(priority="low"), 10)
    assert plan == [] and "paused" in skipped[0].detail


async def test_degradation_downgrades_large_to_small() -> None:
    gw, _ = build(ScriptedProvider("primary"), degradation_level=1)
    result = await gw.complete(req(tier="large"))
    assert result.deployment == "p-small"


async def test_active_health_probe_closes_breaker_without_user_traffic() -> None:
    class Healthy(ScriptedProvider):
        async def list_models(self) -> list[str] | None:
            return ["big", "small"]

    gw, _ = build(Healthy("primary", default="down"))
    with pytest.raises(NoCapacityError):
        await gw.complete(req(tier="small"))
    breaker = gw.breakers["primary"]
    assert breaker.state == BreakerState.OPEN
    assert await gw.probe_open_breakers() == []  # still cooling down: no probe yet
    breaker.cooldown_s = 0
    assert await gw.probe_open_breakers() == [("primary", True)]
    assert breaker.state == BreakerState.CLOSED
