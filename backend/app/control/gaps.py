"""Knowledge-gap detection: turn "I don't know" into a content roadmap.

Questions the system abstained on, or answered with weak retrieval evidence, are embedded
and clustered. Each cluster becomes a gap report ("14 questions about parental leave: no
document covers it") ranked by demand. That is LLMOps output aimed at the product team.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

import numpy as np
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.answer_cache import content_terms
from app.db.models import GapCluster, Trace
from app.rag.embeddings import Models

_LABEL_STOP = frozenset(
    "if can much many need does per also i'd i'm there any some our new day days week get have has".split()
)


class GapDetector:
    def __init__(
        self, models: Models, weak_relevance: float = 0.05, similarity: float = 0.8, lookback_days: int = 7
    ) -> None:
        self.models = models
        self.weak_relevance = weak_relevance
        self.similarity = similarity
        self.lookback_days = lookback_days

    async def run(self, session: AsyncSession) -> list[GapCluster]:
        since = datetime.now(UTC) - timedelta(days=self.lookback_days)
        rows = (
            await session.execute(
                select(Trace.query_text, Trace.query_hash, Trace.retrieval_top_score, Trace.created_at)
                .where(
                    Trace.created_at >= since,
                    Trace.route == "chat",
                    Trace.status.in_(["ok", "degraded"]),
                    or_(Trace.abstained.is_(True), Trace.retrieval_top_score < self.weak_relevance),
                )
                .order_by(Trace.created_at)
                .limit(1000)
            )
        ).all()
        questions: list[tuple[str, float, datetime]] = []
        counts: Counter[str] = Counter()
        first_text: dict[str, tuple[str, float, datetime]] = {}
        for text, qhash, score, created in rows:
            if not text:
                continue
            counts[qhash] += 1
            first_text.setdefault(qhash, (text, score or 0.0, created))
        for text, score, created in first_text.values():
            questions.append((text, score, created))
        await session.execute(delete(GapCluster))
        if not questions:
            return []

        vecs = np.array(await self.models.embed_documents([q for q, _, _ in questions]), dtype=np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
        weights = [counts[k] for k in first_text]

        # Leader clustering on cosine similarity (small n; deterministic and explainable).
        centroids: list[np.ndarray] = []
        members: list[list[int]] = []
        for i, v in enumerate(vecs):
            if centroids:
                sims = np.array([float(v @ c) for c in centroids])
                j = int(sims.argmax())
                if sims[j] >= self.similarity:
                    members[j].append(i)
                    c = vecs[members[j]].mean(axis=0)
                    centroids[j] = c / (np.linalg.norm(c) + 1e-9)
                    continue
            centroids.append(v.copy())
            members.append([i])

        clusters = []
        for c, idxs in zip(centroids, members, strict=True):
            size = sum(weights[i] for i in idxs)
            terms: Counter[str] = Counter()
            for i in idxs:
                terms.update(content_terms(questions[i][0]))
            keywords = [t for t, _ in terms.most_common(8) if t not in _LABEL_STOP][:4]
            rep = max(idxs, key=lambda i: float(vecs[i] @ c))
            clusters.append(
                GapCluster(
                    label=" / ".join(keywords[:3]) or questions[rep][0][:60],
                    size=size,
                    keywords=keywords,
                    examples=[questions[i][0] for i in sorted(idxs, key=lambda i: -float(vecs[i] @ c))[:5]],
                    avg_retrieval_score=float(np.mean([questions[i][1] for i in idxs])),
                    first_seen=min(questions[i][2] for i in idxs),
                    last_seen=max(questions[i][2] for i in idxs),
                )
            )
        clusters.sort(key=lambda g: -g.size)
        session.add_all(clusters)
        return clusters
