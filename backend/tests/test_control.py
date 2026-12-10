"""SLO burn-rate math and canary statistics against a real (temporary) database."""

from __future__ import annotations

import shutil
import tempfile
from datetime import UTC, datetime, timedelta

import pytest

from app.control.canary import prob_worse
from app.control.slo import SLOEngine
from app.db.models import Trace, new_id
from app.db.session import close_db, init_db, session_scope

SLO_CFG = {
    "compliance_window_hours": 1,
    "time_compression": 1,
    "burn_rate_alerts": [
        {"name": "fast-burn", "long_window_min": 30, "short_window_min": 5, "burn_rate": 10, "severity": "critical"}
    ],
    "slos": [
        {"name": "availability", "description": "", "objective": 0.99, "sli": "availability"},
        {"name": "groundedness", "description": "", "objective": 0.9, "sli": "groundedness"},
    ],
}


@pytest.fixture
async def db():
    tmp = tempfile.mkdtemp()
    await init_db(f"sqlite+aiosqlite:///{tmp}/slo.db")
    yield
    await close_db()
    shutil.rmtree(tmp, ignore_errors=True)


async def _add(n: int, minutes_ago: float, **fields) -> None:
    async with session_scope() as s:
        for _ in range(n):
            s.add(
                Trace(
                    id=new_id(),
                    created_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
                    route="chat",
                    cache_status="miss",
                    abstained=False,
                    **fields,
                )
            )


async def test_slo_budget_and_burn_rate_alert(db) -> None:
    engine = SLOEngine(SLO_CFG)
    await _add(90, 20, status="ok", grounded=True)
    await _add(10, 2, status="error", grounded=None)
    async with session_scope() as s:
        statuses = {x.name: x for x in await engine.evaluate(s)}
    avail = statuses["availability"]
    assert avail.total == 100 and avail.good == 90
    assert avail.error_budget_remaining == pytest.approx(1 - 0.10 / 0.01)  # budget blown 10x
    alert = avail.alerts[0]
    assert alert.short_burn == pytest.approx(100.0)  # all recent requests failed
    assert alert.firing
    fired = engine.transitions(list(statuses.values()))
    assert [(k, s.name) for k, s, _ in fired] == [("fire", "availability")]
    assert engine.transitions(list(statuses.values())) == []  # no duplicate pages
    assert statuses["groundedness"].good == 90 and not statuses["groundedness"].firing


def test_bayesian_canary_probability() -> None:
    assert prob_worse((18, 20), (2, 20), margin=0.05) > 0.99  # clearly worse canary
    assert prob_worse((180, 200), (190, 200), margin=0.05) < 0.01  # healthy canary, enough samples
    assert prob_worse((18, 20), (19, 20), margin=0.05) < 0.25  # healthy but still uncertain at n=20
    assert 0.2 < prob_worse((5, 10), (5, 10), margin=0.0) < 0.8  # no evidence either way
