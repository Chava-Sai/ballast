"""Qdrant vector store: hybrid chunk index + provenance-aware answer cache.

Runs embedded (local file mode, zero infrastructure) or against a Qdrant server; the client
API is identical. Calls are offloaded to threads because the embedded client is synchronous.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient, models

from app.rag.embeddings import SparseVec

CHUNKS = "chunks"
CACHE = "answer_cache"


class VectorStore:
    def __init__(self, dim: int, url: str | None = None, path: Path | None = None) -> None:
        self.dim = dim
        self.remote = bool(url)
        if url:
            self.client = QdrantClient(url=url, timeout=30)
        else:
            assert path is not None
            path.mkdir(parents=True, exist_ok=True)
            self.client = QdrantClient(path=str(path))
        self._lock = asyncio.Lock()

    def ensure_collections(self) -> None:
        existing = {c.name for c in self.client.get_collections().collections}
        if CHUNKS not in existing:
            self.client.create_collection(
                CHUNKS,
                vectors_config={"dense": models.VectorParams(size=self.dim, distance=models.Distance.COSINE)},
                sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
            )
            if self.remote:  # payload indexes are a no-op in embedded mode
                for field in ("document_id", "chunk_id"):
                    self.client.create_payload_index(CHUNKS, field, models.PayloadSchemaType.KEYWORD)
                self.client.create_payload_index(CHUNKS, "quarantined", models.PayloadSchemaType.BOOL)
        if CACHE not in existing:
            self.client.create_collection(
                CACHE, vectors_config=models.VectorParams(size=self.dim, distance=models.Distance.COSINE)
            )
            if self.remote:
                for field in ("deps", "query_hash", "prompt_version"):
                    self.client.create_payload_index(CACHE, field, models.PayloadSchemaType.KEYWORD)

    async def _run(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        # The embedded client is not thread-safe for concurrent writes; serialise access.
        async with self._lock:
            return await asyncio.to_thread(fn, *args, **kwargs)

    # ------------------------------------------------------------------ chunks
    async def upsert_chunks(
        self, ids: list[str], dense: list[list[float]], sparse: list[SparseVec], payloads: list[dict[str, Any]]
    ) -> None:
        points = [
            models.PointStruct(
                id=pid,
                vector={"dense": d, "bm25": models.SparseVector(indices=s[0], values=s[1])},
                payload=p,
            )
            for pid, d, s, p in zip(ids, dense, sparse, payloads, strict=True)
        ]
        if points:
            await self._run(self.client.upsert, CHUNKS, points=points, wait=True)

    async def delete_chunks(self, chunk_ids: list[str]) -> None:
        if chunk_ids:
            await self._run(
                self.client.delete,
                CHUNKS,
                points_selector=models.PointIdsList(points=list[models.ExtendedPointId](chunk_ids)),
            )

    async def hybrid_search(
        self, dense: list[float], sparse: SparseVec, limit: int = 20, prefetch: int = 30
    ) -> list[models.ScoredPoint]:
        not_quarantined = models.Filter(
            must_not=[models.FieldCondition(key="quarantined", match=models.MatchValue(value=True))]
        )
        result = await self._run(
            self.client.query_points,
            CHUNKS,
            prefetch=[
                models.Prefetch(query=dense, using="dense", limit=prefetch, filter=not_quarantined),
                models.Prefetch(
                    query=models.SparseVector(indices=sparse[0], values=sparse[1]),
                    using="bm25",
                    limit=prefetch,
                    filter=not_quarantined,
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limit,
            with_payload=True,
        )
        return list(result.points)

    async def count_chunks(self) -> int:
        result = await self._run(self.client.count, CHUNKS)
        return int(result.count)

    # ------------------------------------------------------------------ answer cache
    async def cache_put(self, point_id: str, vector: list[float], payload: dict[str, Any]) -> None:
        await self._run(
            self.client.upsert, CACHE, points=[models.PointStruct(id=point_id, vector=vector, payload=payload)]
        )

    async def cache_exact(self, query_hash: str, prompt_version: str) -> list[models.Record]:
        records, _ = await self._run(
            self.client.scroll,
            CACHE,
            scroll_filter=models.Filter(
                must=[
                    models.FieldCondition(key="query_hash", match=models.MatchValue(value=query_hash)),
                    models.FieldCondition(key="prompt_version", match=models.MatchValue(value=prompt_version)),
                ]
            ),
            limit=1,
            with_payload=True,
        )
        return list(records)

    async def cache_semantic(
        self, vector: list[float], prompt_version: str, threshold: float
    ) -> list[models.ScoredPoint]:
        result = await self._run(
            self.client.query_points,
            CACHE,
            query=vector,
            query_filter=models.Filter(
                must=[models.FieldCondition(key="prompt_version", match=models.MatchValue(value=prompt_version))]
            ),
            score_threshold=threshold,
            limit=1,
            with_payload=True,
        )
        return list(result.points)

    async def cache_set_payload(self, point_id: str | int, payload: dict[str, Any]) -> None:
        await self._run(self.client.set_payload, CACHE, payload=payload, points=[point_id])

    async def cache_delete_by_deps(self, chunk_ids: list[str]) -> int:
        """Delete every cached answer grounded on any of the given chunks. Returns count removed."""
        if not chunk_ids:
            return 0
        flt = models.Filter(must=[models.FieldCondition(key="deps", match=models.MatchAny(any=chunk_ids))])
        count = await self._run(self.client.count, CACHE, count_filter=flt, exact=True)
        if count.count:
            await self._run(self.client.delete, CACHE, points_selector=models.FilterSelector(filter=flt))
        return int(count.count)

    async def cache_delete_older_than(self, cutoff_epoch: float) -> None:
        flt = models.Filter(must=[models.FieldCondition(key="created_at", range=models.Range(lt=cutoff_epoch))])
        await self._run(self.client.delete, CACHE, points_selector=models.FilterSelector(filter=flt))

    async def cache_clear(self) -> None:
        await self._run(self.client.delete_collection, CACHE)
        await self._run(self.ensure_collections)

    async def cache_count(self) -> int:
        result = await self._run(self.client.count, CACHE)
        return int(result.count)

    def close(self) -> None:
        self.client.close()
