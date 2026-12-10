"""Background tier-2 evaluation worker.

Samples answered requests and judges them with an LLM, as *low-priority* gateway traffic.
The router only admits low-priority calls when there is spare quota headroom, so evaluation
never competes with users. Jobs that cannot get capacity are deferred, not failed.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

from app.db.models import EvalResult, Trace
from app.db.session import session_scope
from app.evals.judge import judge
from app.gateway.router import Gateway
from app.gateway.types import NoCapacityError
from app.telemetry.logging import get_logger

log = get_logger(__name__)


@dataclass
class JudgeJob:
    trace_id: str
    question: str
    answer: str
    context: str
    local_passed: bool
    attempts: int = 0


class EvalWorker:
    def __init__(self, gateway: Gateway, sample_rate: float = 0.35, max_queue: int = 500) -> None:
        self.gateway = gateway
        self.sample_rate = sample_rate
        self.queue: asyncio.Queue[JudgeJob] = asyncio.Queue(maxsize=max_queue)
        self.paused = False
        self.stats = {"enqueued": 0, "judged": 0, "deferred": 0, "dropped": 0, "errors": 0}
        self._rng = random.Random(3)

    def maybe_enqueue(self, job: JudgeJob, force: bool = False) -> bool:
        if not force and self._rng.random() > self.sample_rate:
            return False
        try:
            self.queue.put_nowait(job)
            self.stats["enqueued"] += 1
            return True
        except asyncio.QueueFull:
            self.stats["dropped"] += 1
            return False

    async def run_forever(self) -> None:
        while True:
            job = await self.queue.get()
            if self.paused:
                await self._defer(job, 10.0)
                continue
            try:
                await self.process(job)
            except NoCapacityError:
                self.stats["deferred"] += 1
                await self._defer(job, 15.0)
            except Exception as exc:
                self.stats["errors"] += 1
                log.warning("judge_failed", trace_id=job.trace_id, error=str(exc)[:200])

    async def _defer(self, job: JudgeJob, delay: float) -> None:
        job.attempts += 1
        if job.attempts > 8:
            self.stats["dropped"] += 1
            return
        await asyncio.sleep(delay)
        try:
            self.queue.put_nowait(job)
        except asyncio.QueueFull:
            self.stats["dropped"] += 1

    async def process(self, job: JudgeJob) -> None:
        verdict = await judge(self.gateway, job.context, job.question, job.answer, job.trace_id)
        async with session_scope() as session:
            session.add(
                EvalResult(
                    trace_id=job.trace_id,
                    evaluator="llm_judge",
                    score=verdict.groundedness / 5,
                    passed=verdict.passed,
                    details={
                        "groundedness": verdict.groundedness,
                        "relevance": verdict.relevance,
                        "reason": verdict.reason,
                        "model": verdict.model,
                        "cost_usd": verdict.cost_usd,
                        "local_passed": job.local_passed,
                    },
                )
            )
            trace = await session.get(Trace, job.trace_id)
            if trace is not None:
                trace.judge_score = verdict.groundedness / 5
        self.stats["judged"] += 1
