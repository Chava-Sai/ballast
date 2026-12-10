"""Provenance-aware, quality-gated answer cache (exact + semantic).

Three properties distinguish it from a plain semantic cache:

1. Provenance: every entry records the chunk ids it was grounded on. Chunk ids are derived
   from content hashes, so when a document changes, only answers that depended on changed
   chunks are invalidated. Nothing else is flushed.
2. Quality gate: only answers that passed groundedness evaluation are admitted, so a
   hallucination is never replayed at cache speed.
3. Verify-before-serve: a semantic hit is served only if (a) the new question retrieves
   overlapping evidence and (b) the new question has no novel content terms that the cached
   question/answer don't cover. This prevents "domestic vs international" style near-miss errors.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from app.rag.embeddings import Models
from app.rag.store import VectorStore
from app.telemetry.content import fingerprint

_WORD = re.compile(r"[a-z0-9$%.]+")
_STOP = frozenset(
    """
    a an the is are was were be of to in on for at by with from as and or what which who when where why
    how do does did can could should would will my our your their i we you it this that there much many
    any please tell me about get acme
    """.split()
)


def normalize_query(q: str) -> str:
    return " ".join(_WORD.findall(q.lower())).strip(" .")


def content_terms(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall(text.lower()):
        w = w.strip(".")
        if len(w) < 2 or w in _STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


@dataclass
class CacheHit:
    kind: str  # exact | semantic
    point_id: str
    answer: str
    citations: list[dict[str, Any]]
    deps: list[str]
    similarity: float
    cost_saved_usd: float
    groundedness: float
    source_trace_id: str
    cached_query: str


class AnswerCache:
    def __init__(
        self,
        store: VectorStore,
        models: Models,
        ttl_s: float = 7 * 86_400,
        semantic_threshold: float = 0.92,
        min_groundedness: float = 0.8,
    ) -> None:
        self.store = store
        self.models = models
        self.ttl_s = ttl_s
        self.base_threshold = semantic_threshold
        self.semantic_threshold = semantic_threshold
        self.min_groundedness = min_groundedness
        self.stats = {
            "exact_hits": 0,
            "semantic_hits": 0,
            "semantic_rejected": 0,
            "admitted": 0,
            "rejected_quality": 0,
            "invalidated": 0,
        }

    def _fresh(self, payload: dict[str, Any]) -> bool:
        return time.time() - float(payload.get("created_at", 0)) < self.ttl_s

    def _hit(self, kind: str, point_id: Any, payload: dict[str, Any], similarity: float) -> CacheHit:
        return CacheHit(
            kind=kind,
            point_id=str(point_id),
            answer=payload["answer"],
            citations=payload.get("citations", []),
            deps=payload.get("deps", []),
            similarity=similarity,
            cost_saved_usd=float(payload.get("cost_usd", 0.0)),
            groundedness=float(payload.get("groundedness", 0.0)),
            source_trace_id=payload.get("trace_id", ""),
            cached_query=payload.get("query", ""),
        )

    async def lookup_exact(self, question: str, prompt_version: str) -> CacheHit | None:
        records = await self.store.cache_exact(fingerprint(normalize_query(question)), prompt_version)
        for r in records:
            if r.payload and self._fresh(r.payload):
                self.stats["exact_hits"] += 1
                await self._touch(r.id, r.payload)
                return self._hit("exact", r.id, r.payload, 1.0)
        return None

    async def lookup_semantic(
        self, question: str, vector: list[float], prompt_version: str, retrieved_chunk_ids: list[str]
    ) -> tuple[CacheHit | None, str]:
        """Returns (hit, reason). Reason explains rejections for the trace."""
        points = await self.store.cache_semantic(vector, prompt_version, self.semantic_threshold)
        if not points:
            return None, "no candidate above threshold"
        p = points[0]
        payload = p.payload or {}
        if not self._fresh(payload):
            return None, "candidate expired"
        deps = set(payload.get("deps", []))
        if retrieved_chunk_ids and not deps.intersection(retrieved_chunk_ids[:3]):
            self.stats["semantic_rejected"] += 1
            return None, f"evidence mismatch (sim {p.score:.3f})"
        covered = content_terms(payload.get("query", "")) | content_terms(payload.get("answer", ""))
        novel = content_terms(question) - covered
        if novel:
            self.stats["semantic_rejected"] += 1
            return None, f"novel terms {sorted(novel)[:4]} (sim {p.score:.3f})"
        self.stats["semantic_hits"] += 1
        await self._touch(p.id, payload)
        return self._hit("semantic", p.id, payload, float(p.score)), "verified"

    async def _touch(self, point_id: Any, payload: dict[str, Any]) -> None:
        try:
            await self.store.cache_set_payload(
                point_id, {"hits": int(payload.get("hits", 0)) + 1, "last_hit_at": time.time()}
            )
        except Exception:
            pass

    async def admit(
        self,
        *,
        question: str,
        vector: list[float],
        prompt_version: str,
        answer: str,
        citations: list[dict[str, Any]],
        deps: list[str],
        groundedness: float,
        grounded: bool,
        abstained: bool,
        cost_usd: float,
        trace_id: str,
        model: str,
    ) -> tuple[bool, str]:
        if abstained:
            return False, "abstention not cached"
        if not grounded or groundedness < self.min_groundedness:
            self.stats["rejected_quality"] += 1
            return False, f"quality gate: groundedness {groundedness:.2f} < {self.min_groundedness}"
        if not deps:
            return False, "no provenance"
        qnorm = normalize_query(question)
        point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{prompt_version}:{qnorm}"))
        await self.store.cache_put(
            point_id,
            vector,
            {
                "query": question,
                "query_hash": fingerprint(qnorm),
                "prompt_version": prompt_version,
                "answer": answer,
                "citations": citations,
                "deps": deps,
                "groundedness": groundedness,
                "cost_usd": cost_usd,
                "trace_id": trace_id,
                "model": model,
                "created_at": time.time(),
                "hits": 0,
            },
        )
        self.stats["admitted"] += 1
        return True, "admitted"

    async def invalidate(self, chunk_ids: list[str]) -> int:
        removed = await self.store.cache_delete_by_deps(chunk_ids)
        self.stats["invalidated"] += removed
        return removed
