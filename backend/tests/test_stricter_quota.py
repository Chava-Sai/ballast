"""What happens if the provider tightens its free tier below the configured limits?

Scenario: Ballast is configured with Groq's published free-tier limits for gpt-oss (30 RPM,
1,000 RPD, 8K TPM), but the provider actually enforces 10 RPM and 100 RPD. The provider side is
the mock's server quota, which speaks Groq's dialect: `x-ratelimit-*` headers (requests per day,
tokens per minute) and a 429 body naming the exhausted limit.
"""

from __future__ import annotations

import pytest

from app.gateway.providers.mock import _ServerQuota
from app.gateway.quota import Limits, QuotaState, parse_limit_message
from app.gateway.types import RateLimitInfo

PUBLISHED = Limits(rpm=30, rpd=1000, tpm=8000, tpd=200_000)
STRICTER = Limits(rpm=10, rpd=100, tpm=8000, tpd=200_000)
TOKENS = 600  # a typical packed RAG request


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "Rate limit reached for model `openai/gpt-oss-20b` in organization `org_x` service tier `on_demand` "
            "on requests per minute (RPM): Limit 10, Used 10, Requested 1. Please try again in 5.2s.",
            ("rpm", 10),
        ),
        ("... on tokens per minute (TPM): Limit 6000, Used 5800, Requested 900 ...", ("tpm", 6000)),
        ("... on requests per day (RPD): Limit 100, Used 100, Requested 1 ...", ("rpd", 100)),
        ("429 Too Many Requests", None),
        (None, None),
    ],
)
def test_parse_limit_message(message: str | None, expected: tuple[str, int] | None) -> None:
    assert parse_limit_message(message) == expected


def test_headers_announce_a_lower_daily_limit(fake_clock) -> None:
    q = QuotaState("groq-small", Limits(**vars(PUBLISHED)), clock=fake_clock)
    headers = RateLimitInfo(
        limit_requests=100, remaining_requests=3, reset_requests_s=3600, limit_tokens=8000, remaining_tokens=8000
    )
    q.observe(headers)
    assert q.limits.rpd == 100
    assert q.remaining_requests_day() == 3
    ok, reason = q.admit(TOKENS, reserve_requests=5)
    assert not ok and "daily requests at reserve" in reason


def test_a_named_429_teaches_the_real_rpm(fake_clock) -> None:
    q = QuotaState("groq-small", Limits(**vars(PUBLISHED)), clock=fake_clock)
    for _ in range(10):
        q.record(TOKENS)
        fake_clock.advance(1)
    q.mark_rate_limited(
        RateLimitInfo(retry_after_s=2, remaining_requests=990, remaining_tokens=2000),
        message="429: Rate limit reached ... on requests per minute (RPM): Limit 10, Used 10, Requested 1",
    )
    assert q.limits.rpm == 10 and q.learned == {"rpm": 10}
    fake_clock.advance(3)  # past the retry-after: admission now stops on the learned limit, not a 429
    ok, reason = q.admit(TOKENS)
    assert not ok and reason == "requests/min exhausted"
    fake_clock.advance(60)
    assert q.admit(TOKENS)[0]
    assert q.snapshot()["learned"] == {"rpm": 10}


def test_an_unexplained_429_is_read_as_the_minute_request_limit(fake_clock) -> None:
    q = QuotaState("groq-small", Limits(**vars(PUBLISHED)), clock=fake_clock)
    for _ in range(12):
        q.record(TOKENS)
    # daily requests and tokens both have room, and the body names no limit
    q.mark_rate_limited(RateLimitInfo(remaining_requests=500, remaining_tokens=4000), message="429 Too Many Requests")
    assert q.limits.rpm == 12 and q.learned == {"rpm": 12}
    # a 429 explained by the token budget teaches nothing about requests per minute
    other = QuotaState("groq-large", Limits(**vars(PUBLISHED)), clock=fake_clock)
    other.record(TOKENS)
    other.mark_rate_limited(RateLimitInfo(remaining_tokens=0), message="429")
    assert other.limits.rpm == 30 and other.learned == {}


def _simulate(state: QuotaState | None, server: _ServerQuota, clock, minutes: int, every_s: float) -> dict[str, int]:
    """Offer one request every `every_s` seconds. With a state, Ballast's admission decides
    whether to send; without one, a plain client sends everything."""
    out = {"offered": 0, "served": 0, "provider_429": 0, "held_back": 0}
    end = clock.t + minutes * 60
    while clock.t < end:
        out["offered"] += 1
        if state is not None and not state.admit(TOKENS)[0]:
            out["held_back"] += 1  # the router would send this to another deployment or the cache
        else:
            limited = server.check(TOKENS, clock.t)
            if limited is not None:
                out["provider_429"] += 1
                if state is not None:
                    state.mark_rate_limited(limited, message=f"429: Rate limit reached {server.last_reason}")
            else:
                server.consume(TOKENS, clock.t)
                out["served"] += 1
                if state is not None:
                    state.record(TOKENS)
                    state.observe(server.info(clock.t))
        clock.advance(every_s)
    return out


def test_ballast_adapts_to_a_stricter_free_tier_without_a_config_change(fake_clock) -> None:
    demand = {"minutes": 15, "every_s": 2.0}  # 30 requests a minute for 15 minutes: 450 offered

    plain = _simulate(None, _ServerQuota(Limits(**vars(STRICTER))), fake_clock, **demand)

    state = QuotaState("groq-small", Limits(**vars(PUBLISHED)), clock=fake_clock)
    ballast = _simulate(state, _ServerQuota(Limits(**vars(STRICTER))), fake_clock, **demand)

    # Both are capped by the provider at 100 a day; only the plain client keeps hammering it.
    assert plain["served"] == 100 and ballast["served"] == 100
    assert plain["provider_429"] == plain["offered"] - 100  # every overflow request is a 429
    # Ballast pays one 429 to learn the per-minute ceiling; the daily one arrives in headers.
    assert ballast["provider_429"] == 1
    assert state.limits.rpm == 10 and state.limits.rpd == 100
    assert state.learned == {"rpm": 10}
    assert ballast["held_back"] == ballast["offered"] - 101
