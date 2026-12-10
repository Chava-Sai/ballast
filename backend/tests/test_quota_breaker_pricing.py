from __future__ import annotations

import pytest

from app.gateway.breaker import BreakerState, CircuitBreaker
from app.gateway.complexity import score_complexity
from app.gateway.pricing import PriceBook
from app.gateway.quota import Limits, QuotaState, parse_duration, parse_rate_headers
from app.gateway.types import RateLimitInfo


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2m59.56s", 179.56), ("7.66s", 7.66), ("1h2m", 3720.0), ("250ms", 0.25), ("12", 12.0), ("", None), (None, None)],
)
def test_parse_duration(raw: str | None, expected: float | None) -> None:
    result = parse_duration(raw)
    assert result == pytest.approx(expected) if expected is not None else result is None


def test_parse_groq_headers() -> None:
    info = parse_rate_headers(
        {
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-requests": "987",
            "x-ratelimit-reset-requests": "1m26.4s",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-tokens": "6500",
            "x-ratelimit-reset-tokens": "11.25s",
            "retry-after": "3",
        }
    )
    assert info is not None
    assert (info.limit_requests, info.remaining_requests, info.remaining_tokens) == (1000, 987, 6500)
    assert info.reset_requests_s == pytest.approx(86.4)
    assert info.retry_after_s == 3.0
    assert parse_rate_headers({"content-type": "application/json"}) is None


def test_quota_local_tpm_window(fake_clock) -> None:
    q = QuotaState("d", Limits(rpm=30, rpd=1000, tpm=8000, tpd=200_000), clock=fake_clock)
    q.record(5000)
    ok, reason = q.admit(4000)
    assert not ok and "tokens/min" in reason
    assert q.seconds_until_tokens(4000) == pytest.approx(60.0)
    fake_clock.advance(61)
    assert q.admit(4000)[0]


def test_quota_headers_override_local_estimate(fake_clock) -> None:
    q = QuotaState("d", Limits(rpm=30, rpd=1000, tpm=8000, tpd=200_000), clock=fake_clock)
    q.observe(RateLimitInfo(limit_tokens=8000, remaining_tokens=1000, reset_tokens_s=30, remaining_requests=500))
    assert q.remaining_tokens_minute() == 1000
    assert q.remaining_requests_day() == 500
    assert not q.admit(2000)[0]
    fake_clock.advance(31)  # header snapshot expired -> back to local accounting
    assert q.remaining_tokens_minute() == 8000


def test_quota_cooldown_after_429_and_low_priority_rules(fake_clock) -> None:
    q = QuotaState("d", Limits(rpm=30, rpd=100, tpm=8000, tpd=200_000), clock=fake_clock)
    q.mark_rate_limited(RateLimitInfo(retry_after_s=10))
    ok, reason = q.admit(10)
    assert not ok and "cooling down" in reason
    fake_clock.advance(11)
    assert q.admit(10)[0]
    # low-priority work must leave headroom and respect the daily reserve
    q.record(5000)
    assert not q.admit(1000, min_headroom=0.35)[0]
    assert q.admit(1000)[0]
    for _ in range(80):
        q.record(1)
    assert not q.admit(10, reserve_requests=20)[0]


def test_breaker_lifecycle(fake_clock) -> None:
    transitions = []
    b = CircuitBreaker(
        "groq",
        failure_threshold=3,
        cooldown_s=30,
        clock=fake_clock,
        on_transition=lambda n, o, s, r: transitions.append((o, s)),
    )
    for _ in range(3):
        assert b.allow()
        b.record_failure("503")
    assert b.state == BreakerState.OPEN and not b.allow()
    fake_clock.advance(31)
    assert b.allow()  # half-open probe
    assert not b.allow()  # only one probe at a time
    b.record_failure("still down")
    assert b.state == BreakerState.OPEN
    fake_clock.advance(31)
    assert b.allow()
    b.record_success()
    assert b.state == BreakerState.CLOSED
    assert transitions[0] == (BreakerState.CLOSED, BreakerState.OPEN)
    assert transitions[-1] == (BreakerState.HALF_OPEN, BreakerState.CLOSED)


def test_pricing_cached_discount_and_versions() -> None:
    book = PriceBook(
        {
            "current": "new",
            "versions": {
                "new": {"models": {"m": {"input": 1.0, "cached_input": 0.5, "output": 2.0}}},
                "old": {"models": {"m": {"input": 4.0, "output": 8.0}}},
            },
        }
    )
    usd, version = book.cost("m", input_tokens=1_000_000, output_tokens=500_000, cached_tokens=400_000)
    assert version == "new"
    assert usd == pytest.approx(0.6 * 1.0 + 0.4 * 0.5 + 0.5 * 2.0)
    assert book.cost("m", 1_000_000, 0, version="old")[0] == pytest.approx(4.0)
    assert book.cost("unknown", 1000, 1000)[0] == 0.0


def test_complexity_routes_hard_questions_to_large_tier() -> None:
    assert score_complexity("What is the meal limit?").tier == "small"
    hard = score_complexity(
        "Compare the travel and expense policies: if I fly to London for a 3 day client visit, what is the total I "
        "can spend on hotels and meals, and why would business class not be allowed?",
        distinct_docs=2,
    )
    assert hard.tier == "large"
    assert hard.features["reasoning_terms"] > 0
