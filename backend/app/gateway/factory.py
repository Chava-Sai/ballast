"""Builds the gateway from YAML config + settings (live Groq or simulated providers)."""

from __future__ import annotations

from typing import Any

from app.config import Settings
from app.control.decisions import DecisionLog
from app.gateway.breaker import BreakerState, CircuitBreaker
from app.gateway.chaos import ChaosState, ChaosWrapper
from app.gateway.ledger import Ledger
from app.gateway.pricing import PriceBook
from app.gateway.providers.base import Provider
from app.gateway.providers.mock import MockProvider
from app.gateway.providers.openai_compat import OpenAICompatProvider
from app.gateway.quota import Limits, QuotaTracker
from app.gateway.router import DeploymentSpec, Gateway, RoutingPolicy
from app.telemetry import metrics

_BREAKER_GAUGE = {BreakerState.CLOSED: 0, BreakerState.HALF_OPEN: 1, BreakerState.OPEN: 2}


def build_deployments(cfg: dict[str, Any], settings: Settings) -> list[DeploymentSpec]:
    mock = settings.effective_llm_mode == "mock"
    multiplier = 1.0
    if mock:
        multiplier = settings.mock_limit_multiplier or float(cfg.get("mock", {}).get("limit_multiplier", 1.0))
    deployments = []
    for d in cfg["deployments"]:
        model = d["model"]
        if d["provider"] == "fallback" and settings.fallback_model:
            model = settings.fallback_model
        deployments.append(
            DeploymentSpec(
                id=d["id"],
                provider=d["provider"],
                model=model,
                tier=d["tier"],
                limits=Limits.from_config(d.get("limits", {}), multiplier),
                prompt_cache=bool(d.get("prompt_cache", False)),
                extra=dict(d.get("extra") or {}),
            )
        )
    guard = cfg.get("guard") or {}
    if guard.get("enabled"):
        deployments.append(
            DeploymentSpec(
                id="guard",
                provider=guard.get("provider", "groq"),
                model=guard["model"],
                tier="guard",
                limits=Limits.from_config(guard.get("limits", {}), multiplier),
                stream=bool(guard.get("stream", True)),
            )
        )
    return deployments


def build_providers(cfg: dict[str, Any], settings: Settings, deployments: list[DeploymentSpec]) -> dict[str, Provider]:
    providers: dict[str, Provider] = {}
    names = {d.provider for d in deployments}
    if settings.effective_llm_mode == "mock":
        mock_cfg = cfg.get("mock", {})
        for name in names:
            providers[name] = MockProvider(
                name,
                {d.model: d.limits for d in deployments if d.provider == name},
                base_latency_ms=float(mock_cfg.get("base_latency_ms", 250)),
                tokens_per_second=float(mock_cfg.get("tokens_per_second", 450)),
                speed_factor=0.0 if settings.env == "test" else 1.0,
            )
        return providers
    for name in names:
        spec = cfg["providers"].get(name, {})
        base_url = spec.get("base_url") or getattr(settings, spec.get("base_url_setting", ""), None)
        api_key = getattr(settings, spec.get("api_key_setting", ""), None)
        if not base_url:
            continue  # e.g. no fallback provider configured
        if api_key is None and "localhost" not in base_url and "127.0.0.1" not in base_url:
            continue
        # models declared non-streaming in config (e.g. classifiers) skip the streaming attempt entirely
        no_stream = [d.model for d in deployments if d.provider == name and not d.stream]
        providers[name] = OpenAICompatProvider(
            name,
            base_url,
            api_key,
            settings.request_timeout_s,
            spec.get("max_tokens_field", "max_tokens"),
            non_streaming_models=no_stream,
        )
    return providers


def build_gateway(
    cfg: dict[str, Any],
    settings: Settings,
    pricing: PriceBook,
    chaos: ChaosState,
    ledger: Ledger,
    decisions: DecisionLog,
) -> Gateway:
    deployments = build_deployments(cfg, settings)
    raw = build_providers(cfg, settings, deployments)
    providers: dict[str, Provider] = {name: ChaosWrapper(p, chaos) for name, p in raw.items()}

    quota = QuotaTracker()
    for d in deployments:
        quota.register(d.id, d.limits)

    def on_transition(provider: str, old: BreakerState, new: BreakerState, reason: str) -> None:
        metrics.BREAKER_STATE.labels(provider).set(_BREAKER_GAUGE[new])
        severity = "critical" if new == BreakerState.OPEN else "info"
        decisions.record_soon(
            f"breaker.{new.value}",
            f"Circuit breaker for provider '{provider}' {old.value} -> {new.value}: {reason}",
            {"provider": provider, "from": old.value, "to": new.value, "reason": reason},
            severity=severity,
        )

    bcfg = cfg.get("breaker", {})
    breakers = {
        name: CircuitBreaker(
            name,
            failure_threshold=int(bcfg.get("failure_threshold", 3)),
            cooldown_s=float(bcfg.get("cooldown_s", 30)),
            on_transition=on_transition,
        )
        for name in providers
    }
    for name in providers:
        metrics.BREAKER_STATE.labels(name).set(0)
    return Gateway(
        deployments=deployments,
        providers=providers,
        quota=quota,
        breakers=breakers,
        pricing=pricing,
        policy=RoutingPolicy.from_config(cfg.get("routing", {})),
        ledger=ledger.record,
        mode=settings.effective_llm_mode,
    )
