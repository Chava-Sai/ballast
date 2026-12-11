"""The Ballast gateway: quota-aware routing, circuit breaking, retries, fallback, shadow billing.

For each request the router builds an ordered candidate list:
    preferred tier on the primary provider -> other tier -> fallback providers
then filters out deployments whose breaker is open or whose *predicted* quota cannot absorb
the request. Low-priority work (e.g. LLM-judge evals) additionally needs spare headroom, so
background jobs never starve interactive traffic. Failures fail over before the first token;
429s update quota state instead of tripping breakers.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

from app.gateway.breaker import BreakerState, CircuitBreaker
from app.gateway.ledger import LedgerEntry
from app.gateway.pricing import PriceBook
from app.gateway.providers.base import Provider
from app.gateway.quota import Limits, QuotaTracker
from app.gateway.tokens import count_message_tokens
from app.gateway.types import (
    Attempt,
    ChatRequest,
    GatewayResult,
    NoCapacityError,
    ProviderError,
    ProviderResponse,
    RateLimitedError,
    Tier,
)
from app.telemetry import metrics
from app.telemetry import tracing as tr
from app.telemetry.logging import get_logger

log = get_logger(__name__)


@dataclass
class DeploymentSpec:
    id: str
    provider: str
    model: str
    tier: str  # small | large | guard
    limits: Limits
    prompt_cache: bool = False
    stream: bool = True  # False for models that reject streaming (e.g. text classifiers)
    extra: dict[str, Any] = field(default_factory=dict)
    available: bool = True
    unavailable_reason: str = ""


@dataclass
class RoutingPolicy:
    complexity_threshold: float = 0.5
    reserve_requests_per_day: int = 20
    low_priority_min_headroom: float = 0.35
    max_attempts: int = 4
    retry_backoff_base_s: float = 0.25
    max_output_tokens: int = 700
    degradation_level: int = 0

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> RoutingPolicy:
        known = {k: v for k, v in cfg.items() if k in cls.__dataclass_fields__}
        return cls(**known)


LedgerHook = Callable[[LedgerEntry], Awaitable[None]]


class Gateway:
    def __init__(
        self,
        deployments: list[DeploymentSpec],
        providers: dict[str, Provider],
        quota: QuotaTracker,
        breakers: dict[str, CircuitBreaker],
        pricing: PriceBook,
        policy: RoutingPolicy,
        ledger: LedgerHook | None = None,
        mode: str = "live",
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.deployments = deployments
        self.providers = providers
        self.quota = quota
        self.breakers = breakers
        self.pricing = pricing
        self.policy = policy
        self.ledger = ledger
        self.mode = mode
        self._sleep = sleep
        self._rng = random.Random(11)
        self._provider_order = {d.provider: i for i, d in reversed(list(enumerate(deployments)))}

    # ------------------------------------------------------------------ planning
    def deployment(self, deployment_id: str) -> DeploymentSpec:
        for d in self.deployments:
            if d.id == deployment_id:
                return d
        raise KeyError(deployment_id)

    def effective_tier(self, req: ChatRequest) -> tuple[str, str | None]:
        if req.purpose == "guard":
            return "guard", None
        tier: str = req.tier or "small"
        if tier == "large" and self.policy.degradation_level >= 1 and req.purpose in ("answer", "gateway"):
            return "small", "degradation level >= 1: large tier downgraded to small"
        return tier, None

    def plan(self, req: ChatRequest, est_tokens: int) -> tuple[list[DeploymentSpec], list[Attempt], str | None]:
        tier, note = self.effective_tier(req)
        low = req.priority == "low"
        skipped: list[Attempt] = []
        if low and self.policy.degradation_level >= 2:
            return [], [Attempt("*", "*", "*", "skipped", detail="low-priority work paused (degradation >= 2)")], note

        if req.deployment:
            pool = [d for d in self.deployments if d.id == req.deployment]
        elif tier == "guard":
            pool = [d for d in self.deployments if d.tier == "guard"]
        else:
            pool = [d for d in self.deployments if d.tier in ("small", "large")]
            pool.sort(key=lambda d: (self._provider_order.get(d.provider, 99), d.tier != tier))

        candidates: list[DeploymentSpec] = []
        for d in pool:
            if d.provider not in self.providers:
                skipped.append(Attempt(d.id, d.provider, d.model, "skipped", detail="provider not configured"))
                continue
            if not d.available:
                skipped.append(Attempt(d.id, d.provider, d.model, "skipped", detail=d.unavailable_reason))
                continue
            breaker = self.breakers.get(d.provider)
            if breaker and breaker.state == BreakerState.OPEN and breaker.snapshot()["reopen_in_s"]:
                skipped.append(Attempt(d.id, d.provider, d.model, "skipped", detail="circuit open"))
                continue
            ok, reason = self.quota.get(d.id).admit(
                est_tokens,
                reserve_requests=self.policy.reserve_requests_per_day if low else 0,
                min_headroom=self.policy.low_priority_min_headroom if low else 0.0,
            )
            if not ok:
                skipped.append(Attempt(d.id, d.provider, d.model, "skipped", detail=f"quota: {reason}"))
                continue
            candidates.append(d)
        return candidates, skipped, note

    # ------------------------------------------------------------------ execution
    async def complete(self, req: ChatRequest) -> GatewayResult:
        result: GatewayResult | None = None
        async for kind, payload in self.stream(req):
            if kind == "done":
                result = payload
        assert result is not None
        return result

    async def stream(self, req: ChatRequest) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("route", info) once, ("delta", text) per chunk, then ("done", GatewayResult).

        Each attempt is an async generator that forwards deltas and ends with a verdict:
        a GatewayResult, "retry" (retryable failure), or "next" (fail over).
        """
        tracer = tr.get_tracer()
        est_in = req.estimated_input_tokens or count_message_tokens(req.messages)
        est_tokens = est_in + min(req.max_tokens, 400)
        candidates, attempts, note = self.plan(req, est_tokens)
        route_span = tracer.start_span("gateway.route")
        route_span.set_attributes(
            {
                "ballast.route.requested_tier": req.tier or "small",
                "ballast.route.purpose": req.purpose,
                "ballast.route.priority": req.priority,
                "ballast.route.estimated_tokens": est_tokens,
                "ballast.route.candidates": [d.id for d in candidates] or ["<none>"],
                "ballast.route.skipped": [f"{a.deployment}: {a.detail}" for a in attempts] or ["<none>"],
                "ballast.route.degradation_level": self.policy.degradation_level,
                "ballast.mode": self.mode,
            }
        )
        if note:
            route_span.add_event("tier_downgraded", {"reason": note})
        route_ctx = trace.set_span_in_context(route_span)
        try:
            if not candidates:
                raise NoCapacityError("no deployment can accept this request right now", attempts)
            yield ("route", {"candidates": [d.id for d in candidates], "tier_note": note})
            first_choice = candidates[0].id
            for dep in candidates[: self.policy.max_attempts]:
                tries = 0
                while True:
                    tries += 1
                    breaker = self.breakers.get(dep.provider)
                    if breaker and not breaker.allow():
                        attempts.append(Attempt(dep.id, dep.provider, dep.model, "skipped", detail="circuit open"))
                        break
                    verdict: str | GatewayResult = "error"
                    async for kind, payload in self._run_attempt(dep, req, route_ctx, attempts):
                        if kind == "delta":
                            yield ("delta", payload)
                        else:
                            verdict = payload
                    if isinstance(verdict, GatewayResult):
                        real_attempts = [a for a in attempts if a.outcome != "skipped"]
                        verdict.fallback_used = dep.id != first_choice or len(real_attempts) > 1
                        verdict.attempts = attempts
                        route_span.set_attribute("ballast.route.selected", dep.id)
                        route_span.set_attribute("ballast.route.fallback_used", verdict.fallback_used)
                        route_span.set_attribute(
                            "ballast.route.attempts", [f"{a.deployment}:{a.outcome}" for a in attempts]
                        )
                        yield ("done", verdict)
                        return
                    if verdict == "retry" and tries < 2:
                        delay = self.policy.retry_backoff_base_s * (2 ** (tries - 1)) * (0.5 + self._rng.random())
                        await self._sleep(delay)
                        continue
                    break
            raise NoCapacityError("all candidate deployments failed", attempts)
        except NoCapacityError as exc:
            route_span.set_status(Status(StatusCode.ERROR, str(exc)))
            route_span.set_attribute("ballast.route.attempts", [f"{a.deployment}:{a.outcome}" for a in attempts])
            raise
        finally:
            route_span.end()

    async def _run_attempt(
        self, dep: DeploymentSpec, req: ChatRequest, parent_ctx: Any, attempts: list[Attempt]
    ) -> AsyncIterator[tuple[str, Any]]:
        tracer = tr.get_tracer()
        provider = self.providers[dep.provider]
        breaker = self.breakers.get(dep.provider)
        state = self.quota.get(dep.id)
        span: Span = tracer.start_span(f"chat {dep.model}", context=parent_ctx)
        span.set_attributes(
            {
                tr.GEN_AI_OPERATION: "chat",
                tr.GEN_AI_PROVIDER: dep.provider,
                tr.GEN_AI_REQUEST_MODEL: dep.model,
                tr.GEN_AI_MAX_TOKENS: req.max_tokens,
                tr.GEN_AI_TEMPERATURE: req.temperature,
                "ballast.deployment": dep.id,
                "ballast.purpose": req.purpose,
            }
        )
        started_wall = time.time()
        started = time.perf_counter()
        emitted = False
        resp: ProviderResponse | None = None
        try:
            async for kind, payload in provider.stream(dep.model, req, dep.extra or None):
                if kind == "delta":
                    if not emitted:
                        span.add_event("first_token")
                    emitted = True
                    yield ("delta", payload)
                elif kind == "done":
                    resp = payload
        except RateLimitedError as exc:
            latency = (time.perf_counter() - started) * 1000
            state.mark_rate_limited(exc.rate, message=str(exc))
            if breaker:
                breaker.release_probe()
            attempts.append(Attempt(dep.id, dep.provider, dep.model, "rate_limited", 429, latency, str(exc)[:200]))
            span.set_attribute("error.type", "rate_limited")
            span.set_status(Status(StatusCode.ERROR, "429 rate limited"))
            span.end()
            metrics.LLM_CALLS.labels(dep.id, req.purpose, "rate_limited").inc()
            await self._ledger(dep, req, "rate_limited", 429, latency)
            yield ("verdict", "next")
            return
        except ProviderError as exc:
            latency = (time.perf_counter() - started) * 1000
            if breaker:
                breaker.record_failure(str(exc))
            attempts.append(Attempt(dep.id, dep.provider, dep.model, "error", exc.status, latency, str(exc)[:200]))
            span.set_attribute("error.type", f"http_{exc.status}" if exc.status else "transport")
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
            span.end()
            metrics.LLM_CALLS.labels(dep.id, req.purpose, "error").inc()
            await self._ledger(dep, req, "error", exc.status, latency)
            if emitted:  # cannot transparently fail over after tokens reached the client
                raise
            yield ("verdict", "retry" if exc.retryable else "next")
            return
        except BaseException as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            span.end()
            if breaker:
                breaker.release_probe()
            raise

        assert resp is not None
        if breaker:
            breaker.record_success()
        usage = resp.usage
        state.record(usage.input_tokens - usage.cached_tokens + usage.output_tokens, at=started_wall)
        state.observe(resp.rate, at=time.time())
        cost, price_version = self.pricing.cost(dep.model, usage.input_tokens, usage.output_tokens, usage.cached_tokens)
        span.set_attributes(
            {
                tr.GEN_AI_RESPONSE_MODEL: resp.model,
                tr.GEN_AI_INPUT_TOKENS: usage.input_tokens,
                tr.GEN_AI_OUTPUT_TOKENS: usage.output_tokens,
                tr.GEN_AI_CACHED_TOKENS: usage.cached_tokens,
                tr.GEN_AI_FINISH_REASONS: [resp.finish_reason or "unknown"],
                "ballast.cost_usd": cost,
                "ballast.price_version": price_version,
                "ballast.ttft_ms": resp.ttft_ms or 0.0,
            }
        )
        if resp.rate:
            span.set_attributes(
                {
                    "ballast.ratelimit.remaining_requests": resp.rate.remaining_requests or -1,
                    "ballast.ratelimit.remaining_tokens": resp.rate.remaining_tokens or -1,
                }
            )
        span.end()
        attempts.append(Attempt(dep.id, dep.provider, dep.model, "ok", 200, resp.latency_ms))
        metrics.LLM_CALLS.labels(dep.id, req.purpose, "ok").inc()
        metrics.TOKENS.labels(dep.id, "input").inc(usage.input_tokens)
        metrics.TOKENS.labels(dep.id, "cached").inc(usage.cached_tokens)
        metrics.TOKENS.labels(dep.id, "output").inc(usage.output_tokens)
        metrics.COST.labels(dep.id, req.purpose).inc(cost)
        if resp.ttft_ms is not None:
            metrics.TTFT.labels(dep.id).observe(resp.ttft_ms / 1000)
        hr = state.headroom()
        metrics.QUOTA_REMAINING.labels(dep.id, "tpm").set(hr["tpm"])
        metrics.QUOTA_REMAINING.labels(dep.id, "rpd").set(hr["rpd"])
        await self._ledger(
            dep,
            req,
            "ok",
            200,
            resp.latency_ms,
            usage.input_tokens,
            usage.cached_tokens,
            usage.output_tokens,
            cost,
            price_version,
        )
        tier: Tier = "large" if dep.tier == "large" else "small"
        yield (
            "verdict",
            GatewayResult(
                content=resp.content,
                usage=usage,
                cost_usd=cost,
                price_version=price_version,
                deployment=dep.id,
                provider=dep.provider,
                model=resp.model,
                tier=tier,
                latency_ms=resp.latency_ms,
                ttft_ms=resp.ttft_ms,
                finish_reason=resp.finish_reason,
            ),
        )

    async def _ledger(
        self,
        dep: DeploymentSpec,
        req: ChatRequest,
        status: str,
        http_status: int | None,
        latency_ms: float,
        input_tokens: int = 0,
        cached_tokens: int = 0,
        output_tokens: int = 0,
        cost: float = 0.0,
        price_version: str = "",
    ) -> None:
        if self.ledger is None:
            return
        await self.ledger(
            LedgerEntry(
                purpose=req.purpose,
                provider=dep.provider,
                deployment=dep.id,
                model=dep.model,
                status=status,
                http_status=http_status,
                input_tokens=input_tokens,
                cached_tokens=cached_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                price_version=price_version or self.pricing.current,
                latency_ms=latency_ms,
                trace_id=req.trace_id,
                api_key_id=req.api_key_id,
                prompt_version=req.prompt_version,
            )
        )

    async def discover_models(self) -> list[str]:
        """Mark deployments whose model is not served by their provider (handles deprecations)."""
        notes: list[str] = []
        for name, provider in self.providers.items():
            served = await provider.list_models()
            if served is None:
                continue
            for d in self.deployments:
                if d.provider == name and d.model not in served:
                    d.available = False
                    d.unavailable_reason = f"model {d.model} not listed by provider {name}"
                    notes.append(d.unavailable_reason)
        return notes

    async def probe_open_breakers(self) -> list[tuple[str, bool]]:
        """Active health checks: once an open breaker's cooldown has elapsed, probe the provider with a
        quota-free call (`GET /models`) so recovery doesn't depend on user traffic arriving."""
        results: list[tuple[str, bool]] = []
        for name, breaker in self.breakers.items():
            if breaker.state != BreakerState.OPEN or not breaker.allow():  # allow() -> half-open probe slot
                continue
            healthy = await self.providers[name].list_models() is not None
            if healthy:
                breaker.record_success()
            else:
                breaker.record_failure("health probe failed")
            results.append((name, healthy))
        return results

    def snapshot(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "degradation_level": self.policy.degradation_level,
            "deployments": [
                {
                    "id": d.id,
                    "provider": d.provider,
                    "model": d.model,
                    "tier": d.tier,
                    "available": d.available and d.provider in self.providers,
                    "reason": d.unavailable_reason or ("" if d.provider in self.providers else "not configured"),
                    "quota": self.quota.get(d.id).snapshot(),
                }
                for d in self.deployments
            ],
            "breakers": [b.snapshot() for b in self.breakers.values()],
        }
