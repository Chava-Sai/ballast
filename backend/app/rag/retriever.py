"""Hybrid retrieval (dense + BM25 fused with RRF) followed by cross-encoder reranking."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.rag.embeddings import Models, sigmoid
from app.rag.store import VectorStore
from app.telemetry import metrics
from app.telemetry.tracing import get_tracer


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    doc_name: str
    heading: str
    text: str
    content_hash: str
    token_count: int
    fusion_score: float
    rerank_logit: float = 0.0

    @property
    def relevance(self) -> float:
        return sigmoid(self.rerank_logit)


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk]
    timings_ms: dict[str, float] = field(default_factory=dict)
    query_vector: list[float] = field(default_factory=list)

    @property
    def top_relevance(self) -> float:
        return self.chunks[0].relevance if self.chunks else 0.0


class Retriever:
    def __init__(
        self,
        models: Models,
        store: VectorStore,
        candidates: int = 12,
        final_k: int = 8,
        model: str = "Xenova/ms-marco-MiniLM-L-6-v2",
    ) -> None:
        self.models = models
        self.store = store
        self.candidates = candidates
        self.final_k = final_k
        self.model_name = model.split("/")[-1]

    async def retrieve(self, query: str) -> RetrievalResult:
        tracer = get_tracer()
        timings: dict[str, float] = {}
        with tracer.start_as_current_span("retrieval.hybrid") as span:
            t0 = time.perf_counter()
            dense = await self.models.embed_query(query)
            sparse = await self.models.sparse_query(query)
            points = await self.store.hybrid_search(dense, sparse, limit=self.candidates)
            timings["hybrid"] = (time.perf_counter() - t0) * 1000
            span.set_attributes(
                {
                    "retrieval.strategy": "dense+bm25 rrf",
                    "retrieval.candidates": len(points),
                    "retrieval.embedding_model": "bge-small-en-v1.5",
                }
            )
        metrics.STAGE_LATENCY.labels("retrieval").observe(timings["hybrid"] / 1000)
        chunks = [
            RetrievedChunk(
                chunk_id=str(p.payload.get("chunk_id", p.id)) if p.payload else str(p.id),
                document_id=(p.payload or {}).get("document_id", ""),
                doc_name=(p.payload or {}).get("doc_name", ""),
                heading=(p.payload or {}).get("heading", ""),
                text=(p.payload or {}).get("text", ""),
                content_hash=(p.payload or {}).get("content_hash", ""),
                token_count=int((p.payload or {}).get("token_count", 0)),
                fusion_score=float(p.score),
            )
            for p in points
        ]
        if not chunks:
            return RetrievalResult([], timings, dense)

        with tracer.start_as_current_span("retrieval.rerank") as span:
            t0 = time.perf_counter()
            logits = await self.models.cross_scores(query, [f"{c.heading}\n{c.text}" for c in chunks])
            for c, logit in zip(chunks, logits, strict=True):
                c.rerank_logit = logit
            chunks.sort(key=lambda c: c.rerank_logit, reverse=True)
            chunks = chunks[: self.final_k]
            timings["rerank"] = (time.perf_counter() - t0) * 1000
            span.set_attributes(
                {
                    "rerank.model": self.model_name,
                    "rerank.candidates": len(logits),
                    "rerank.threads": getattr(self.models.backend, "threads", None) or 0,
                    "rerank.top_relevance": round(chunks[0].relevance, 4),
                    "rerank.top_docs": [c.doc_name for c in chunks[:3]],
                }
            )
        metrics.STAGE_LATENCY.labels("rerank").observe(timings["rerank"] / 1000)
        return RetrievalResult(chunks, timings, dense)
