"""Document ingestion with incremental re-indexing and provenance-aware cache invalidation.

Chunk ids are uuid5(document name, content hash, occurrence). Re-uploading a document
therefore keeps ids of unchanged chunks stable: only new chunks are embedded, only removed
chunks are deleted, and only cached answers grounded on removed chunks are invalidated.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select

from app.cache.answer_cache import AnswerCache
from app.control.decisions import DecisionLog
from app.db.models import Chunk, Document
from app.db.session import session_scope
from app.guardrails.injection import scan_document_chunk
from app.rag.chunking import ChunkDraft, chunk_text, extract_text
from app.rag.embeddings import Models
from app.rag.store import VectorStore
from app.telemetry.logging import get_logger
from app.telemetry.tracing import get_tracer

log = get_logger(__name__)
SUPPORTED = (".md", ".markdown", ".txt", ".pdf")


@dataclass
class IngestReport:
    document_id: str
    name: str
    version: int
    status: str  # created | updated | unchanged
    chunks_total: int = 0
    added: int = 0
    removed: int = 0
    unchanged: int = 0
    quarantined: int = 0
    cache_invalidated: int = 0
    quarantine_details: list[dict[str, Any]] = field(default_factory=list)


def _chunk_ids(name: str, drafts: list[ChunkDraft]) -> list[str]:
    seen: Counter[str] = Counter()
    ids = []
    for d in drafts:
        seen[d.content_hash] += 1
        ids.append(str(uuid.uuid5(uuid.NAMESPACE_URL, f"{name}:{d.content_hash}:{seen[d.content_hash]}")))
    return ids


def _title(name: str, text: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return Path(name).stem.replace("-", " ").title()


class Ingestor:
    def __init__(self, models: Models, store: VectorStore, cache: AnswerCache, decisions: DecisionLog) -> None:
        self.models = models
        self.store = store
        self.cache = cache
        self.decisions = decisions

    async def ingest(self, name: str, data: bytes, source: str = "upload") -> IngestReport:
        if not name.lower().endswith(SUPPORTED):
            raise ValueError(f"unsupported file type: {name} (supported: {', '.join(SUPPORTED)})")
        tracer = get_tracer()
        with tracer.start_as_current_span("ingest.document") as span:
            text = extract_text(name, data).strip()
            if not text:
                raise ValueError(f"no extractable text in {name}")
            doc_hash = hashlib.sha256(text.encode()).hexdigest()
            title = _title(name, text)
            drafts = chunk_text(text)
            ids = _chunk_ids(name, drafts)
            span.set_attributes({"document.name": name, "document.chunks": len(drafts)})

            async with session_scope() as session:
                doc = (await session.execute(select(Document).where(Document.name == name))).scalar_one_or_none()
                if doc and doc.content_hash == doc_hash:
                    if not doc.content:  # backfill rows created before raw text was stored
                        doc.content = text
                    return IngestReport(
                        doc.id,
                        name,
                        doc.version,
                        "unchanged",
                        doc.chunk_count,
                        unchanged=doc.chunk_count,
                        quarantined=doc.quarantined_chunks,
                    )
                old_ids: set[str] = set()
                if doc:
                    old_ids = set(
                        (await session.execute(select(Chunk.id).where(Chunk.document_id == doc.id))).scalars()
                    )
                else:
                    doc = Document(name=name, source=source, content_hash=doc_hash, version=0)
                    session.add(doc)
                    await session.flush()
                doc_id = doc.id
                prev_version = doc.version

            new_ids = set(ids)
            added_idx = [i for i, cid in enumerate(ids) if cid not in old_ids]
            removed = sorted(old_ids - new_ids)

            # Indirect prompt-injection scan on every new chunk.
            verdicts = {i: scan_document_chunk(drafts[i].text) for i in added_idx}
            quarantine_details = [
                {"chunk_index": drafts[i].idx, "heading": drafts[i].heading, "rules": v.rules, "score": v.score}
                for i, v in verdicts.items()
                if v.flagged
            ]

            embed_texts = [f"{title} > {drafts[i].heading}\n{drafts[i].text}" for i in added_idx]
            dense = await self.models.embed_documents(embed_texts) if embed_texts else []
            sparse = await self.models.sparse_documents(embed_texts) if embed_texts else []
            await self.store.upsert_chunks(
                [ids[i] for i in added_idx],
                dense,
                sparse,
                [
                    {
                        "chunk_id": ids[i],
                        "document_id": doc_id,
                        "doc_name": name,
                        "title": title,
                        "heading": drafts[i].heading,
                        "text": drafts[i].text,
                        "content_hash": drafts[i].content_hash,
                        "token_count": drafts[i].token_count,
                        "quarantined": verdicts[i].flagged,
                    }
                    for i in added_idx
                ],
            )
            await self.store.delete_chunks(removed)

            async with session_scope() as session:
                if removed:
                    await session.execute(delete(Chunk).where(Chunk.id.in_(removed)))
                session.add_all(
                    [
                        Chunk(
                            id=ids[i],
                            document_id=doc_id,
                            idx=drafts[i].idx,
                            heading=drafts[i].heading,
                            text=drafts[i].text,
                            content_hash=drafts[i].content_hash,
                            token_count=drafts[i].token_count,
                            quarantined=verdicts[i].flagged,
                            injection_findings=verdicts[i].rules,
                        )
                        for i in added_idx
                    ]
                )
                # keep chunk order indexes current for unchanged chunks
                for i, cid in enumerate(ids):
                    if cid in old_ids:
                        ch = await session.get(Chunk, cid)
                        if ch is not None:
                            ch.idx = drafts[i].idx
                doc = await session.get(Document, doc_id)
                assert doc is not None
                doc.content_hash = doc_hash
                doc.content = text
                doc.version = prev_version + 1
                doc.chunk_count = len(ids)
                doc.token_count = sum(d.token_count for d in drafts)
                doc.updated_at = datetime.now(UTC)
                await session.flush()
                quarantined_rows = await session.execute(
                    select(Chunk.id).where(Chunk.document_id == doc_id, Chunk.quarantined)
                )
                doc.quarantined_chunks = len(quarantined_rows.scalars().all())
                version, quarantined_total = doc.version, doc.quarantined_chunks

            invalidated = await self.cache.invalidate(removed) if removed else 0
            report = IngestReport(
                document_id=doc_id,
                name=name,
                version=version,
                status="created" if prev_version == 0 else "updated",
                chunks_total=len(ids),
                added=len(added_idx),
                removed=len(removed),
                unchanged=len(ids) - len(added_idx),
                quarantined=quarantined_total,
                cache_invalidated=invalidated,
                quarantine_details=quarantine_details,
            )
            span.set_attributes({k: v for k, v in asdict(report).items() if isinstance(v, (int, str))})

        if report.status == "updated":
            await self.decisions.record(
                "cache.invalidate",
                f"{name} v{version}: {report.removed} chunks changed -> invalidated {invalidated} cached answers "
                f"(kept {report.unchanged} unchanged chunks and their answers)",
                {
                    "document": name,
                    "version": version,
                    "removed_chunks": report.removed,
                    "invalidated_answers": invalidated,
                },
            )
        if quarantine_details:
            await self.decisions.record(
                "guardrail.quarantine",
                f"Quarantined {len(quarantine_details)} chunk(s) in {name}: possible indirect prompt injection",
                {"document": name, "findings": quarantine_details},
                severity="warning",
            )
        log.info("ingested", **{k: v for k, v in asdict(report).items() if k != "quarantine_details"})
        return report

    async def delete(self, document_id: str) -> int:
        async with session_scope() as session:
            doc = await session.get(Document, document_id)
            if doc is None:
                raise KeyError(document_id)
            chunk_ids = list(
                (await session.execute(select(Chunk.id).where(Chunk.document_id == document_id))).scalars()
            )
            await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
            await session.delete(doc)
            name = doc.name
        await self.store.delete_chunks(chunk_ids)
        invalidated = await self.cache.invalidate(chunk_ids)
        await self.decisions.record(
            "cache.invalidate",
            f"Deleted {name}: invalidated {invalidated} cached answers",
            {"document": name, "invalidated_answers": invalidated},
            actor="user",
        )
        return invalidated

    async def seed(self, corpus_dir: Path) -> list[IngestReport]:
        reports: list[IngestReport] = []
        if not corpus_dir.exists():
            return reports
        for path in sorted(corpus_dir.iterdir()):
            if path.suffix.lower() in SUPPORTED:
                reports.append(await self.ingest(path.name, path.read_bytes(), source="seed"))
        return reports
