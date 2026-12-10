"""Shared gateway data types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Tier = Literal["small", "large"]
Priority = Literal["high", "low"]


@dataclass
class ChatRequest:
    messages: list[dict[str, str]]
    max_tokens: int = 512
    temperature: float = 0.2
    tier: Tier | None = None
    deployment: str | None = None  # pin to a specific deployment id
    purpose: str = "answer"  # answer | judge | guard | gateway
    priority: Priority = "high"
    response_format: dict[str, Any] | None = None
    trace_id: str | None = None
    api_key_id: str | None = None
    prompt_version: str | None = None
    estimated_input_tokens: int | None = None


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class RateLimitInfo:
    """Parsed `x-ratelimit-*` headers. Groq semantics: requests = per day, tokens = per minute."""

    limit_requests: int | None = None
    remaining_requests: int | None = None
    reset_requests_s: float | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_tokens_s: float | None = None
    retry_after_s: float | None = None


@dataclass
class ProviderResponse:
    content: str
    usage: Usage
    model: str
    finish_reason: str | None
    http_status: int
    rate: RateLimitInfo | None
    latency_ms: float
    ttft_ms: float | None


class ProviderError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retryable: bool = True,
        rate: RateLimitInfo | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.rate = rate


class RateLimitedError(ProviderError):
    pass


@dataclass
class Attempt:
    deployment: str
    provider: str
    model: str
    outcome: str  # ok | rate_limited | error | skipped
    http_status: int | None = None
    latency_ms: float = 0.0
    detail: str = ""


@dataclass
class GatewayResult:
    content: str
    usage: Usage
    cost_usd: float
    price_version: str
    deployment: str
    provider: str
    model: str
    tier: Tier
    latency_ms: float
    ttft_ms: float | None
    finish_reason: str | None
    attempts: list[Attempt] = field(default_factory=list)
    fallback_used: bool = False


class NoCapacityError(Exception):
    """Every candidate deployment was unavailable (quota, breaker open, or failed)."""

    def __init__(self, message: str, attempts: list[Attempt]) -> None:
        super().__init__(message)
        self.attempts = attempts
