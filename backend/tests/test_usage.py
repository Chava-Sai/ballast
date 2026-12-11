"""Anonymous usage counting: daily unique visitors without storing or logging addresses."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.telemetry.usage import UsageCounter
from tests.conftest import AppHarness

DAY = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def test_visitor_ids_are_stable_per_day_unlinkable_across_days_and_hide_the_address() -> None:
    u = UsageCounter("server-secret")
    a1 = u.visitor_id("203.0.113.7", DAY.date())
    assert a1 == u.visitor_id("203.0.113.7", DAY.date())  # same person, same day
    assert a1 != u.visitor_id("203.0.113.8", DAY.date())  # different person
    assert a1 != u.visitor_id("203.0.113.7", (DAY + timedelta(days=1)).date())  # not linkable tomorrow
    assert "203" not in a1 and len(a1) == 16
    assert a1 != UsageCounter("other-secret").visitor_id("203.0.113.7", DAY.date())  # keyed


def test_daily_tally_counts_people_and_questions() -> None:
    u = UsageCounter("s")
    for address in ("198.51.100.1", "198.51.100.1", "198.51.100.2"):
        u.record(address, "chat", now=DAY)
    assert u.today(now=DAY) == {"day": "2026-12-11", "unique_visitors": 2, "questions": 3}
    assert u.today(now=DAY + timedelta(days=1))["unique_visitors"] == 0


async def test_each_question_ticks_usage_without_keeping_the_address(harness: AppHarness) -> None:
    before = harness.c.usage.today()["questions"]
    r = await harness.client.post(
        "/api/chat/sync",
        json={"question": "How many PTO days do full-time employees get per year?"},
        headers={"x-forwarded-for": "192.0.2.44"},
    )
    assert r.status_code == 200
    assert harness.c.usage.today()["questions"] == before + 1
    assert all("192.0.2.44" not in v for day in harness.c.usage._visitors.values() for v in day)
