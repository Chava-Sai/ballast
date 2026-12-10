"""Decision Log: an auditable record of every automated (or human) control action."""

from __future__ import annotations

import asyncio
from typing import Any

from app.db.models import Decision
from app.db.session import session_scope
from app.telemetry import metrics
from app.telemetry.logging import get_logger

log = get_logger(__name__)


class DecisionLog:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    async def record(
        self,
        kind: str,
        summary: str,
        details: dict[str, Any] | None = None,
        severity: str = "info",
        actor: str = "controller",
    ) -> None:
        metrics.DECISIONS.labels(kind).inc()
        log.info("decision", kind=kind, summary=summary, severity=severity, actor=actor)
        try:
            async with session_scope() as session:
                session.add(Decision(kind=kind, summary=summary, details=details or {}, severity=severity, actor=actor))
        except Exception as exc:
            log.warning("decision_persist_failed", error=str(exc))

    def record_soon(
        self, kind: str, summary: str, details: dict[str, Any] | None = None, severity: str = "info"
    ) -> None:
        """Fire-and-forget variant for synchronous callbacks (e.g. breaker transitions)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.record(kind, summary, details, severity))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
