from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import container, row_dict
from app.container import Container
from app.db.models import Chunk, Document
from app.db.session import session_scope

router = APIRouter(prefix="/api/documents", tags=["documents"])
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


class TextDocument(BaseModel):
    name: str = Field(pattern=r"^[\w\-. ]+\.(md|txt)$", max_length=200)
    content: str = Field(min_length=1, max_length=500_000)


@router.get("")
async def list_documents() -> list[dict[str, Any]]:
    async with session_scope() as session:
        docs = (await session.execute(select(Document).order_by(Document.name))).scalars().all()
        return [row_dict(d, {"content"}) for d in docs]


@router.get("/{document_id}")
async def get_document(document_id: str) -> dict[str, Any]:
    async with session_scope() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="document not found")
        chunks = (
            (await session.execute(select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.idx)))
            .scalars()
            .all()
        )
        return {**row_dict(doc), "chunks": [row_dict(ch) for ch in chunks]}


@router.post("")
async def upload(file: UploadFile = File(...), c: Container = Depends(container)) -> dict[str, Any]:
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file too large (max 5 MB)")
    try:
        report = await c.ingestor.ingest(file.filename or "upload.txt", data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return asdict(report)


@router.put("/text")
async def upsert_text(body: TextDocument, c: Container = Depends(container)) -> dict[str, Any]:
    """Create or replace a document from raw text (used by the in-app editor)."""
    report = await c.ingestor.ingest(body.name, body.content.encode())
    return asdict(report)


@router.delete("/{document_id}")
async def delete_document(document_id: str, c: Container = Depends(container)) -> dict[str, Any]:
    try:
        invalidated = await c.ingestor.delete(document_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="document not found") from exc
    return {"ok": True, "cache_invalidated": invalidated}
