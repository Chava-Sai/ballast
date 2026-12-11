"""Composition root: builds and owns every long-lived service."""

from __future__ import annotations

import asyncio
from typing import Any

from app.cache.answer_cache import AnswerCache
from app.config import Settings, load_yaml
from app.control.canary import CanaryController
from app.control.decisions import DecisionLog
from app.control.degradation import DegradationController
from app.control.gaps import GapDetector
from app.control.loop import ControlLoop
from app.control.slo import SLOEngine
from app.db.session import close_db, init_db
from app.evals.groundedness import GroundednessScorer
from app.evals.worker import EvalWorker
from app.gateway.chaos import ChaosState
from app.gateway.factory import build_gateway
from app.gateway.keys import KeyManager
from app.gateway.ledger import Ledger
from app.gateway.pricing import PriceBook
from app.gateway.router import Gateway
from app.kv import KVStore, make_kv
from app.rag.embeddings import Models, available_cpus, make_backend
from app.rag.ingest import Ingestor
from app.rag.pipeline import ChatPipeline
from app.rag.prompts import PromptRegistry
from app.rag.retriever import Retriever
from app.rag.store import VectorStore
from app.telemetry.logging import get_logger
from app.telemetry.tracing import QueueSpanExporter, drain_spans_forever, drain_spans_once, setup_tracing
from app.telemetry.usage import UsageCounter

log = get_logger(__name__)


class Container:
    span_exporter: QueueSpanExporter
    usage: UsageCounter
    onnx_threads: int
    models_cfg: dict[str, Any]
    kv: KVStore
    decisions: DecisionLog
    chaos: ChaosState
    ledger: Ledger
    pricing: PriceBook
    gateway: Gateway
    guard_enabled: bool
    guard_threshold: float
    guard_block_alone: float
    keys: KeyManager
    models: Models
    store: VectorStore
    cache: AnswerCache
    retriever: Retriever
    context_budget_tokens: int
    min_answerable_relevance: float
    prompts: PromptRegistry
    scorer: GroundednessScorer
    eval_worker: EvalWorker
    ingestor: Ingestor
    pipeline: ChatPipeline
    slo: SLOEngine
    canary: CanaryController
    degradation: DegradationController
    gaps: GapDetector
    control: ControlLoop

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._tasks: set[asyncio.Task[Any]] = set()
        self._background: list[asyncio.Task[Any]] = []

    def track(self, task: asyncio.Task[Any]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @classmethod
    async def create(cls, settings: Settings) -> Container:
        c = cls(settings)
        c.span_exporter = setup_tracing(settings.service_name, settings.otlp_endpoint)
        await init_db(settings.database_url)
        models_cfg = load_yaml("models.yaml", settings)
        c.models_cfg = models_cfg
        c.kv = make_kv(settings.redis_url)
        c.decisions = DecisionLog()
        c.chaos = ChaosState()
        c.ledger = Ledger()
        c.pricing = PriceBook(load_yaml("pricing.yaml", settings))
        c.gateway = build_gateway(models_cfg, settings, c.pricing, c.chaos, c.ledger, c.decisions)
        guard = models_cfg.get("guard") or {}
        c.guard_enabled = (
            bool(guard.get("enabled"))
            and "guard" in {d.id for d in c.gateway.deployments}
            and (guard.get("provider", "groq") in c.gateway.providers)
        )
        c.guard_threshold = float(guard.get("threshold", 0.5))
        c.guard_block_alone = float(guard.get("block_alone", 0.995))
        c.keys = KeyManager(c.kv)

        c.onnx_threads = settings.onnx_threads or available_cpus()
        backend = make_backend(
            settings.embedding_backend,
            settings.dense_model,
            settings.sparse_model,
            settings.rerank_model,
            str(settings.models_cache_dir),
            threads=c.onnx_threads,
        )
        c.models = Models(backend)
        c.store = VectorStore(c.models.dim, url=settings.qdrant_url, path=settings.qdrant_path)
        await asyncio.to_thread(c.store.ensure_collections)
        c.cache = AnswerCache(c.store, c.models)
        c.usage = UsageCounter(settings.usage_secret or settings.admin_token)
        c.retriever = Retriever(c.models, c.store, candidates=settings.rerank_candidates, model=settings.rerank_model)
        c.context_budget_tokens = 1200
        c.min_answerable_relevance = 0.01  # calibrated on the golden set (docs/evals.md)
        c.prompts = PromptRegistry()
        await c.prompts.load(settings.config_dir / "prompts")
        c.scorer = GroundednessScorer(c.models)
        c.eval_worker = EvalWorker(c.gateway)
        c.ingestor = Ingestor(c.models, c.store, c.cache, c.decisions)
        c.pipeline = ChatPipeline(c)
        c.slo = SLOEngine(load_yaml("slos.yaml", settings))
        c.canary = CanaryController(c.prompts, c.decisions)
        c.degradation = DegradationController(c.gateway, c.cache, c.eval_worker, c.decisions)
        c.gaps = GapDetector(c.models)
        c.control = ControlLoop(c)
        return c

    async def start(self) -> None:
        s = self.settings
        if s.effective_llm_mode == "live":
            notes = await self.gateway.discover_models()
            for note in notes:
                await self.decisions.record("deployment.unavailable", note, severity="warning")
        if s.seed_corpus_on_startup:
            reports = await self.ingestor.seed(s.corpus_dir)
            log.info("corpus_seeded", documents=len(reports))
        # Load every model now (the cross-encoder otherwise loads on the first question, ~2 s).
        warmup = getattr(self.models.backend, "warmup", None)
        if callable(warmup):
            await asyncio.to_thread(warmup)
            log.info("models_warm", onnx_threads=self.onnx_threads)
        self._background.append(asyncio.create_task(drain_spans_forever(self.span_exporter)))
        self._background.append(asyncio.create_task(self.ledger.run_forever()))
        if s.eval_worker_enabled:
            self._background.append(asyncio.create_task(self.eval_worker.run_forever()))
        if s.control_loop_enabled:
            self._background.append(asyncio.create_task(self.control.run_forever(s.control_loop_interval_s)))
        await self.decisions.record(
            "system.start",
            f"Ballast started in {s.effective_llm_mode} mode with {len(self.gateway.providers)} provider(s)",
            {"mode": s.effective_llm_mode, "providers": sorted(self.gateway.providers)},
            actor="system",
        )

    async def flush(self) -> None:
        """Flush telemetry/ledger queues (used by tests and shutdown)."""
        from app.telemetry.tracing import force_flush

        force_flush()
        await drain_spans_once(self.span_exporter)
        await self.ledger.flush()

    async def close(self) -> None:
        for t in self._background:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.flush()
        for p in self.gateway.providers.values():
            await p.aclose()
        await self.kv.close()
        self.store.close()
        await close_db()
