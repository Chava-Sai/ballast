"""Local model inference: dense embeddings, BM25 sparse vectors, and cross-encoder scoring.

Everything runs in-process on ONNX Runtime via fastembed (no torch, no API calls), so
ingestion and evaluation never consume LLM provider quota. A deterministic hashing backend
exists for fast unit tests.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import re
from collections import Counter
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol

import numpy as np

SparseVec = tuple[list[int], list[float]]


class ModelBackend(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...
    def sparse_documents(self, texts: list[str]) -> list[SparseVec]: ...
    def sparse_query(self, text: str) -> SparseVec: ...
    def cross_scores(self, query: str, docs: list[str]) -> list[float]: ...


def available_cpus() -> int:
    """CPUs this process may actually use: the cgroup CPU quota when there is one (containers),
    else the affinity-aware count. `os.cpu_count()` reports the host and over-sizes thread pools."""
    try:  # cgroup v2: "<quota> <period>" or "max <period>"
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota != "max":
            return max(1, math.ceil(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    try:  # cgroup v1
        quota_us = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
        period_us = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
        if quota_us > 0 and period_us > 0:
            return max(1, math.ceil(quota_us / period_us))
    except (OSError, ValueError):
        pass
    count = os.process_cpu_count() if hasattr(os, "process_cpu_count") else os.cpu_count()
    return max(1, count or 1)


class FastEmbedBackend:
    dim = 384
    # Re-rank in small batches: a batch pads every pair to its longest member, and on one or two
    # threads that padding costs more than the extra calls (32 -> 4 measured 20% faster on 1 thread).
    rerank_batch = 4

    def __init__(
        self, dense_model: str, sparse_model: str, rerank_model: str, cache_dir: str, threads: int | None = None
    ) -> None:
        self._names = (dense_model, sparse_model, rerank_model)
        self._cache_dir = cache_dir
        self.threads = threads

    @cached_property
    def _dense(self) -> Any:
        from fastembed import TextEmbedding

        return TextEmbedding(self._names[0], cache_dir=self._cache_dir, threads=self.threads)

    @cached_property
    def _sparse(self) -> Any:
        from fastembed import SparseTextEmbedding

        return SparseTextEmbedding(self._names[1], cache_dir=self._cache_dir)

    @cached_property
    def _cross(self) -> Any:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        return TextCrossEncoder(self._names[2], cache_dir=self._cache_dir, threads=self.threads)

    def warmup(self) -> None:
        self.embed_query("warmup")
        self.sparse_query("warmup")
        self.cross_scores("warmup", ["warmup"])

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._dense.embed(texts, batch_size=32)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._dense.query_embed(text))).tolist()

    def sparse_documents(self, texts: list[str]) -> list[SparseVec]:
        return [(v.indices.tolist(), v.values.tolist()) for v in self._sparse.embed(texts, batch_size=32)]

    def sparse_query(self, text: str) -> SparseVec:
        v = next(iter(self._sparse.query_embed(text)))
        return v.indices.tolist(), v.values.tolist()

    def cross_scores(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        return [float(s) for s in self._cross.rerank(query, docs, batch_size=self.rerank_batch)]


_TOKEN = re.compile(r"[a-z0-9$%]+")


class HashBackend:
    """Deterministic, dependency-free stand-in for tests (feature hashing)."""

    dim = 384

    @staticmethod
    def _tokens(text: str) -> list[str]:
        return _TOKEN.findall(text.lower())

    def _bucket(self, token: str) -> int:
        return int(hashlib.md5(token.encode()).hexdigest()[:8], 16)

    def _dense(self, text: str) -> list[float]:
        vec = np.zeros(self.dim, dtype=np.float32)
        for tok in self._tokens(text):
            h = self._bucket(tok)
            vec[h % self.dim] += 1.0 if (h >> 9) & 1 else -1.0
        norm = float(np.linalg.norm(vec)) or 1.0
        return (vec / norm).tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._dense(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._dense(text)

    def _sparse(self, text: str) -> SparseVec:
        counts = Counter(self._bucket(t) % 1_000_003 for t in self._tokens(text))
        idx = sorted(counts)
        return idx, [float(counts[i]) for i in idx]

    def sparse_documents(self, texts: list[str]) -> list[SparseVec]:
        return [self._sparse(t) for t in texts]

    def sparse_query(self, text: str) -> SparseVec:
        return self._sparse(text)

    def cross_scores(self, query: str, docs: list[str]) -> list[float]:
        q = set(self._tokens(query))
        out = []
        for d in docs:
            dt = set(self._tokens(d))
            overlap = len(q & dt) / max(1, len(q))
            out.append(12 * overlap - 6)  # logit-like scale: ~-6 (unrelated) .. +6 (all terms)
        return out


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


class Models:
    """Async facade: CPU-bound inference is offloaded to worker threads."""

    def __init__(self, backend: ModelBackend) -> None:
        self.backend = backend
        self.dim = backend.dim

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.backend.embed_documents, texts)

    async def embed_query(self, text: str) -> list[float]:
        return await asyncio.to_thread(self.backend.embed_query, text)

    async def sparse_documents(self, texts: list[str]) -> list[SparseVec]:
        return await asyncio.to_thread(self.backend.sparse_documents, texts)

    async def sparse_query(self, text: str) -> SparseVec:
        return await asyncio.to_thread(self.backend.sparse_query, text)

    async def cross_scores(self, query: str, docs: list[str]) -> list[float]:
        return await asyncio.to_thread(self.backend.cross_scores, query, docs)

    async def cross_scores_pairs(self, pairs: list[tuple[str, str]]) -> list[float]:
        """Score (claim, passage) pairs, grouping by claim for batching."""

        def run() -> list[float]:
            out: list[float] = [0.0] * len(pairs)
            by_query: dict[str, list[int]] = {}
            for i, (q, _) in enumerate(pairs):
                by_query.setdefault(q, []).append(i)
            for q, idxs in by_query.items():
                scores = self.backend.cross_scores(q, [pairs[i][1] for i in idxs])
                for i, s in zip(idxs, scores, strict=True):
                    out[i] = s
            return out

        return await asyncio.to_thread(run)


def make_backend(
    kind: str, dense: str, sparse: str, rerank: str, cache_dir: str, threads: int | None = None
) -> ModelBackend:
    if kind == "hash":
        return HashBackend()
    return FastEmbedBackend(dense, sparse, rerank, cache_dir, threads=threads)
