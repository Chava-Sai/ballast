"""Progressive prompt delivery with Bayesian canary analysis and automatic rollback.

Quality signal: tier-1 groundedness pass rate of generated answers (cache hits and
abstentions excluded) for stable vs canary since the rollout started. Each arm's pass rate
gets a Beta(1+passes, 1+fails) posterior; Monte Carlo estimates

    P(canary worse than stable by more than `margin`)

Roll back when that probability is high. Step traffic up (10% -> 25% -> 50% -> promote) when
the canary is very likely no worse. Error-rate regressions also trigger rollback. Every
decision, with its statistics, goes to the Decision Log.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.control.decisions import DecisionLog
from app.db.models import Deployment, Trace
from app.rag.prompts import PromptRegistry


@dataclass
class ArmStats:
    version: str
    n: int
    passed: int
    errors: int
    requests: int
    p95_latency_ms: float | None

    @property
    def pass_rate(self) -> float | None:
        return self.passed / self.n if self.n else None

    @property
    def error_rate(self) -> float:
        return self.errors / self.requests if self.requests else 0.0


@dataclass
class CanaryAnalysis:
    prompt: str
    stable: ArmStats
    canary: ArmStats
    weight: float
    p_canary_worse: float
    p_canary_not_worse: float
    decision: str  # wait | step_up | promote | rollback
    reason: str
    analysed_at: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["stable"]["pass_rate"] = self.stable.pass_rate
        d["canary"]["pass_rate"] = self.canary.pass_rate
        return d


def prob_worse(
    stable: tuple[int, int], canary: tuple[int, int], margin: float, draws: int = 20_000, seed: int = 0
) -> float:
    """P(rate_canary < rate_stable - margin) under independent Beta(1+s, 1+f) posteriors."""
    rng = np.random.default_rng(seed)
    s_pass, s_n = stable
    c_pass, c_n = canary
    rs = rng.beta(1 + s_pass, 1 + s_n - s_pass, draws)
    rc = rng.beta(1 + c_pass, 1 + c_n - c_pass, draws)
    return float(np.mean(rc < rs - margin))


class CanaryController:
    def __init__(
        self,
        prompts: PromptRegistry,
        decisions: DecisionLog,
        min_samples: int = 10,
        step_samples: int = 20,
        margin: float = 0.05,
        rollback_confidence: float = 0.9,
        promote_confidence: float = 0.9,
        steps: tuple[float, ...] = (0.1, 0.25, 0.5),
    ) -> None:
        self.prompts = prompts
        self.decisions = decisions
        self.min_samples = min_samples
        self.step_samples = step_samples
        self.margin = margin
        self.rollback_confidence = rollback_confidence
        self.promote_confidence = promote_confidence
        self.steps = steps
        self.latest: dict[str, CanaryAnalysis] = {}

    async def _arm(self, session: AsyncSession, version: str, since: datetime) -> ArmStats:
        quality_rows = case(
            ((Trace.cache_status == "miss") & Trace.grounded.is_not(None) & (Trace.abstained.is_(False)), 1), else_=0
        )
        q = select(
            func.sum(quality_rows),
            func.sum(
                case(
                    ((Trace.cache_status == "miss") & (Trace.grounded.is_(True)) & (Trace.abstained.is_(False)), 1),
                    else_=0,
                )
            ),
            func.sum(case((Trace.status.in_(["error", "degraded"]), 1), else_=0)),
            func.count(Trace.id),
        ).where(Trace.prompt_version == version, Trace.created_at >= since, Trace.route == "chat")
        n, passed, errors, requests = (await session.execute(q)).one()
        lat = list(
            (
                await session.execute(
                    select(Trace.latency_ms).where(
                        Trace.prompt_version == version, Trace.created_at >= since, Trace.cache_status == "miss"
                    )
                )
            ).scalars()
        )
        p95 = float(np.percentile(lat, 95)) if lat else None
        return ArmStats(version, int(n or 0), int(passed or 0), int(errors or 0), int(requests or 0), p95)

    async def evaluate(self, session: AsyncSession) -> list[CanaryAnalysis]:
        analyses = []
        for name, rollout in list(self.prompts.rollouts.items()):
            dep = await session.get(Deployment, rollout.id)
            if dep is None:
                continue
            since = dep.started_at if dep.started_at.tzinfo else dep.started_at.replace(tzinfo=UTC)
            stable = await self._arm(session, rollout.stable, since)
            canary = await self._arm(session, rollout.canary, since)
            p_worse = prob_worse((stable.passed, stable.n), (canary.passed, canary.n), self.margin)
            p_not_worse = 1 - p_worse
            decision, reason = "wait", f"collecting samples ({canary.n}/{self.min_samples} canary)"
            if canary.n >= self.min_samples and stable.n >= self.min_samples // 2:
                if p_worse >= self.rollback_confidence:
                    decision = "rollback"
                    reason = (
                        f"groundedness regression: canary {canary.pass_rate:.0%} vs stable "
                        f"{stable.pass_rate:.0%}, P(worse by >{self.margin:.0%}) = {p_worse:.2f}"
                    )
                elif canary.requests >= 5 and canary.error_rate > stable.error_rate + 0.15:
                    decision = "rollback"
                    reason = f"error rate regression: canary {canary.error_rate:.0%} vs stable {stable.error_rate:.0%}"
                elif p_not_worse >= self.promote_confidence and canary.n >= self._needed(rollout.weight):
                    if rollout.weight >= self.steps[-1]:
                        decision, reason = (
                            "promote",
                            (
                                f"canary no worse with P={p_not_worse:.2f} over {canary.n} "
                                f"samples at {rollout.weight:.0%} traffic"
                            ),
                        )
                    else:
                        decision, reason = "step_up", f"healthy at {rollout.weight:.0%} (P not worse={p_not_worse:.2f})"
            analysis = CanaryAnalysis(
                name,
                stable,
                canary,
                rollout.weight,
                round(p_worse, 4),
                round(p_not_worse, 4),
                decision,
                reason,
                datetime.now(UTC).isoformat(),
            )
            self.latest[name] = analysis
            await self._act(name, analysis)
            analyses.append(analysis)
        return analyses

    def _needed(self, weight: float) -> int:
        idx = self.steps.index(weight) if weight in self.steps else 0
        return self.step_samples * (idx + 1)

    async def _act(self, name: str, a: CanaryAnalysis) -> None:
        details = a.to_dict()
        if a.decision == "rollback":
            await self.prompts.finish_rollout(name, "rolled_back", details)
            await self.decisions.record(
                "canary.rollback",
                f"Rolled back {name}:{a.canary.version} -> {a.stable.version}. {a.reason}",
                details,
                severity="critical",
            )
        elif a.decision == "promote":
            await self.prompts.finish_rollout(name, "promoted", details)
            await self.decisions.record(
                "canary.promote",
                f"Promoted {name}:{a.canary.version} to stable. {a.reason}",
                details,
            )
        elif a.decision == "step_up":
            nxt = next((s for s in self.steps if s > a.weight), self.steps[-1])
            await self.prompts.set_weight(name, nxt)
            await self.prompts.save_analysis(name, details)
            await self.decisions.record(
                "canary.step_up",
                f"{name}:{a.canary.version} traffic {a.weight:.0%} -> {nxt:.0%}. {a.reason}",
                details,
            )
        else:
            await self.prompts.save_analysis(name, details)
