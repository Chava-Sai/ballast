"""The control loop: observe -> evaluate -> decide -> act, every few seconds."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from app.db.session import session_scope
from app.telemetry import metrics
from app.telemetry.logging import get_logger

if TYPE_CHECKING:
    from app.container import Container

log = get_logger(__name__)


class ControlLoop:
    def __init__(self, c: Container) -> None:
        self.c = c
        self.ticks = 0
        self.last_tick_at: float | None = None
        self.last_slos: list[Any] = []
        self.last_duration_ms = 0.0

    async def tick(self) -> None:
        t0 = time.perf_counter()
        c = self.c
        async with session_scope() as session:
            statuses = await c.slo.evaluate(session)
        self.last_slos = statuses
        for s in statuses:
            metrics.SLO_BUDGET_REMAINING.labels(s.name).set(s.error_budget_remaining)
            for a in s.alerts:
                metrics.SLO_BURN_RATE.labels(s.name, a.name).set(a.short_burn)
        for kind, s, a in c.slo.transitions(statuses):
            if kind == "fire":
                await c.decisions.record(
                    "slo.alert",
                    f"{a.severity.upper()} {s.name} SLO {a.name}: burn rate {a.long_burn:.1f}x "
                    f"({a.long_window_min:g}m) / {a.short_burn:.1f}x ({a.short_window_min:g}m) "
                    f">= {a.threshold:g}x; error budget remaining {s.error_budget_remaining:.0%}",
                    {"slo": s.name, "alert": a.name, "long_burn": a.long_burn, "short_burn": a.short_burn},
                    severity=a.severity,
                )
            else:
                await c.decisions.record(
                    "slo.resolved", f"{s.name} SLO {a.name} alert resolved", {"slo": s.name, "alert": a.name}
                )
        async with session_scope() as session:
            await c.canary.evaluate(session)
        await c.gateway.probe_open_breakers()
        await c.degradation.evaluate()
        for snap in c.gateway.quota.snapshot():
            metrics.QUOTA_REMAINING.labels(snap["deployment"], "tpm").set(snap["headroom"]["tpm"])
            metrics.QUOTA_REMAINING.labels(snap["deployment"], "rpd").set(snap["headroom"]["rpd"])
        if self.ticks % 4 == 0:
            async with session_scope() as session:
                await c.gaps.run(session)
        self.ticks += 1
        self.last_tick_at = time.time()
        self.last_duration_ms = (time.perf_counter() - t0) * 1000

    async def run_forever(self, interval_s: float) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("control_tick_failed")
            await asyncio.sleep(interval_s)
