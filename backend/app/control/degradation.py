"""Graceful degradation ladder, driven by live quota and provider health.

  L0 normal     full routing, LLM judge sampling on
  L1 conserve   complex questions also go to the small model (protects large-model quota)
  L2 shed       background LLM-judge paused; semantic-cache threshold relaxed (guards still on)
  L3 cache-only no usable provider capacity: serve verified cache hits, otherwise a clear
                "at capacity" response instead of errors and timeouts

Moving up is immediate; moving down requires two consecutive healthy evaluations
(hysteresis), so the system does not flap at a boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.cache.answer_cache import AnswerCache
from app.control.decisions import DecisionLog
from app.evals.worker import EvalWorker
from app.gateway.breaker import BreakerState
from app.gateway.router import Gateway
from app.telemetry import metrics

LEVEL_NAMES = {0: "normal", 1: "conserve", 2: "shed", 3: "cache-only"}


@dataclass
class Assessment:
    level: int
    reasons: list[str]
    signals: dict[str, Any]


class DegradationController:
    def __init__(self, gateway: Gateway, cache: AnswerCache, eval_worker: EvalWorker, decisions: DecisionLog) -> None:
        self.gateway = gateway
        self.cache = cache
        self.eval_worker = eval_worker
        self.decisions = decisions
        self.level = 0
        self.override: int | None = None
        self._healthy_streak = 0
        self.last: Assessment | None = None

    def assess(self) -> Assessment:
        g = self.gateway
        usable = []
        for d in g.deployments:
            if d.tier not in ("small", "large") or not d.available or d.provider not in g.providers:
                continue
            breaker = g.breakers.get(d.provider)
            if breaker and breaker.state == BreakerState.OPEN:
                continue
            usable.append(d)
        primary = g.deployments[0].provider if g.deployments else None
        primary_breaker = g.breakers.get(primary) if primary else None
        primary_down = bool(primary_breaker and primary_breaker.state == BreakerState.OPEN)

        rpd = {d.id: g.quota.get(d.id).headroom()["rpd"] for d in usable}
        tpm = {d.id: g.quota.get(d.id).headroom()["tpm"] for d in usable}
        cooling = {d.id for d in usable if g.quota.get(d.id).snapshot()["cooldown_s"] > 0}
        best_rpd = max(rpd.values(), default=0.0)
        large_rpd = max((rpd[d.id] for d in usable if d.tier == "large"), default=0.0)
        signals = {
            "usable": [d.id for d in usable],
            "best_rpd_headroom": round(best_rpd, 3),
            "large_rpd_headroom": round(large_rpd, 3),
            "tpm_headroom": {k: round(v, 3) for k, v in tpm.items()},
            "cooling_down": sorted(cooling),
            "primary_breaker_open": primary_down,
        }

        reasons: list[str] = []
        if not usable or best_rpd <= 0.01 or len(cooling) == len(usable):
            level = 3
            reasons.append("no usable deployment (quota exhausted, cooling down, or breakers open)")
        elif best_rpd < 0.15 or primary_down:
            level = 2
            reasons.append("primary provider circuit open" if primary_down else f"daily quota low ({best_rpd:.0%})")
        elif large_rpd < 0.35 or (cooling and len(cooling) >= len(usable) / 2):
            level = 1
            reasons.append(
                f"large-model daily quota at {large_rpd:.0%}"
                if large_rpd < 0.35
                else f"{len(cooling)} deployment(s) cooling down after 429s"
            )
        else:
            level = 0
            reasons.append("healthy")
        return Assessment(level, reasons, signals)

    async def evaluate(self, force: bool = False) -> Assessment:
        a = self.assess()
        target = self.override if self.override is not None else a.level
        if self.override is not None:
            a.reasons.insert(0, f"manual override to L{self.override}")
        if target > self.level:
            self._healthy_streak = 0
            await self._apply(target, a)
        elif target < self.level:
            self._healthy_streak += 1
            if self._healthy_streak >= 2 or self.override is not None or force:
                self._healthy_streak = 0
                await self._apply(target, a)
        else:
            self._healthy_streak = 0
        self.last = a
        return a

    async def _apply(self, level: int, a: Assessment) -> None:
        old, self.level = self.level, level
        self.gateway.policy.degradation_level = level
        self.cache.semantic_threshold = self.cache.base_threshold - (0.04 if level >= 2 else 0.0)
        self.eval_worker.paused = level >= 2
        metrics.DEGRADATION_LEVEL.set(level)
        direction = "escalated" if level > old else "recovered"
        await self.decisions.record(
            "degradation.level",
            f"Degradation {direction}: L{old} {LEVEL_NAMES[old]} -> L{level} {LEVEL_NAMES[level]} "
            f"({'; '.join(a.reasons)})",
            {"from": old, "to": level, "reasons": a.reasons, "signals": a.signals},
            severity="critical" if level >= 3 else ("warning" if level > old else "info"),
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "name": LEVEL_NAMES[self.level],
            "override": self.override,
            "reasons": self.last.reasons if self.last else [],
            "signals": self.last.signals if self.last else {},
            "semantic_threshold": self.cache.semantic_threshold,
            "judge_paused": self.eval_worker.paused,
        }
