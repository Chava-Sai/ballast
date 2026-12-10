"""SLOs, error budgets, and multi-window multi-burn-rate alerting (Google SRE Workbook).

SLIs are computed from the trace table:
  availability : good = not (error | degraded)
  latency      : good = latency <= threshold                  (excludes blocked requests)
  groundedness : good = tier-1 evaluation passed               (generated, non-abstained answers)
  cost         : good = cost <= per-answer ceiling             (successful requests)
Burn rate = observed error rate / allowed error rate (1 - objective). An alert fires only when
BOTH the long and the short window exceed the threshold: fast detection, few false alarms.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Trace


@dataclass
class SLOSpec:
    name: str
    description: str
    objective: float
    sli: str
    threshold_ms: float | None = None
    threshold_usd: float | None = None


@dataclass
class AlertSpec:
    name: str
    long_window_min: float
    short_window_min: float
    burn_rate: float
    severity: str


@dataclass
class AlertState:
    name: str
    severity: str
    threshold: float
    long_burn: float
    short_burn: float
    long_window_min: float
    short_window_min: float
    firing: bool


@dataclass
class SLOStatus:
    name: str
    description: str
    objective: float
    sli_value: float | None
    good: int
    total: int
    error_budget_remaining: float
    alerts: list[AlertState] = field(default_factory=list)

    @property
    def firing(self) -> list[AlertState]:
        return [a for a in self.alerts if a.firing]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _good_total_exprs(spec: SLOSpec) -> tuple[Any, Any]:
    """SQL expressions (good_case, total_case) for one SLI."""
    total: Any
    good: Any
    if spec.sli == "availability":
        total = True
        good = not_(Trace.status.in_(["error", "degraded"]))
    elif spec.sli == "latency":
        total = Trace.status != "blocked"
        good = and_(total, Trace.latency_ms <= (spec.threshold_ms or 4000))
    elif spec.sli == "groundedness":
        total = and_(
            Trace.cache_status == "miss",
            Trace.grounded.is_not(None),
            or_(Trace.abstained.is_(False), Trace.abstained.is_(None)),
        )
        good = and_(total, Trace.grounded.is_(True))
    elif spec.sli == "cost":
        total = Trace.status == "ok"
        good = and_(total, Trace.cost_usd <= (spec.threshold_usd or 0.002))
    else:
        raise ValueError(f"unknown SLI {spec.sli}")
    good_case = func.sum(case((good, 1), else_=0))
    total_case = func.sum(case((total, 1), else_=0)) if total is not True else func.count(Trace.id)
    return good_case, total_case


class SLOEngine:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.compression = float(cfg.get("time_compression", 1) or 1)
        self.compliance_min = float(cfg.get("compliance_window_hours", 168)) * 60
        self.slos = [SLOSpec(**s) for s in cfg["slos"]]
        self.alerts = [AlertSpec(**a) for a in cfg["burn_rate_alerts"]]
        self.min_events_short = 4
        self._firing: set[tuple[str, str]] = set()

    def scaled(self, minutes: float) -> float:
        return minutes / self.compression

    async def _counts(self, session: AsyncSession, since: datetime) -> dict[str, tuple[int, int]]:
        cols = []
        for spec in self.slos:
            good, total = _good_total_exprs(spec)
            cols.extend([good.label(f"{spec.name}_good"), total.label(f"{spec.name}_total")])
        row = (await session.execute(select(*cols).where(Trace.created_at >= since, Trace.route == "chat"))).one()
        m = row._mapping
        return {s.name: (int(m[f"{s.name}_good"] or 0), int(m[f"{s.name}_total"] or 0)) for s in self.slos}

    async def evaluate(self, session: AsyncSession, now: datetime | None = None) -> list[SLOStatus]:
        now = now or datetime.now(UTC)
        windows = {self.compliance_min}
        for a in self.alerts:
            windows.update({a.long_window_min, a.short_window_min})
        counts = {w: await self._counts(session, now - timedelta(minutes=self.scaled(w))) for w in windows}

        statuses = []
        for spec in self.slos:
            good, total = counts[self.compliance_min][spec.name]
            allowed = max(1e-9, 1 - spec.objective)
            err = (total - good) / total if total else 0.0
            budget_remaining = 1 - err / allowed if total else 1.0
            alerts = []
            for a in self.alerts:
                lg, lt = counts[a.long_window_min][spec.name]
                sg, stt = counts[a.short_window_min][spec.name]
                long_burn = ((lt - lg) / lt) / allowed if lt else 0.0
                short_burn = ((stt - sg) / stt) / allowed if stt else 0.0
                eps = 1e-9  # burn rates are ratios of ratios: compare with tolerance at the threshold
                firing = (
                    long_burn >= a.burn_rate - eps and short_burn >= a.burn_rate - eps and stt >= self.min_events_short
                )
                alerts.append(
                    AlertState(
                        a.name,
                        a.severity,
                        a.burn_rate,
                        round(long_burn, 2),
                        round(short_burn, 2),
                        round(self.scaled(a.long_window_min), 2),
                        round(self.scaled(a.short_window_min), 2),
                        firing,
                    )
                )
            statuses.append(
                SLOStatus(
                    spec.name,
                    spec.description,
                    spec.objective,
                    round(good / total, 4) if total else None,
                    good,
                    total,
                    round(budget_remaining, 4),
                    alerts,
                )
            )
        return statuses

    def transitions(self, statuses: list[SLOStatus]) -> list[tuple[str, SLOStatus, AlertState]]:
        """Return newly-firing ("fire") and newly-resolved ("resolve") alerts since last call."""
        events = []
        now_firing = set()
        for s in statuses:
            for a in s.alerts:
                key = (s.name, a.name)
                if a.firing:
                    now_firing.add(key)
                    if key not in self._firing:
                        events.append(("fire", s, a))
                elif key in self._firing:
                    events.append(("resolve", s, a))
        self._firing = now_firing
        return events
