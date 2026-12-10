from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.api.deps import container
from app.container import Container
from app.db.models import Trace
from app.db.session import session_scope
from app.rag.pipeline import ChatInput

router = APIRouter(prefix="/api", tags=["chat"])


class ChatBody(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    prompt_version: str | None = None


class FeedbackBody(BaseModel):
    trace_id: str
    score: int = Field(ge=-1, le=1)
    comment: str | None = Field(default=None, max_length=1000)


async def _rate_limit(request: Request, c: Container) -> None:
    limit = c.settings.chat_rpm_per_ip
    if limit <= 0:
        return
    client = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    if await c.kv.hit_window(f"chat-ip:{client}", 60.0) > limit:
        raise HTTPException(status_code=429, detail=f"demo rate limit: {limit} questions per minute")


@router.post("/chat")
async def chat(request: Request, body: ChatBody, c: Container = Depends(container)) -> EventSourceResponse:
    """Stream a grounded answer as server-sent events.

    Events: meta, route, cache, citations, token, answer_replaced, evaluation, blocked, degraded, error, done.
    """
    await _rate_limit(request, c)
    inp = ChatInput(question=body.question, session_id=body.session_id, prompt_version=body.prompt_version)

    async def events() -> AsyncIterator[dict[str, Any]]:
        async for ev in c.pipeline.run(inp):
            yield {"event": ev["event"], "data": json.dumps(ev["data"], default=str)}

    return EventSourceResponse(events(), ping=15)


@router.post("/chat/sync")
async def chat_sync(request: Request, body: ChatBody, c: Container = Depends(container)) -> dict[str, Any]:
    """Non-streaming variant (scripts, load tests)."""
    await _rate_limit(request, c)
    return await c.pipeline.answer(ChatInput(body.question, body.session_id, prompt_version=body.prompt_version))


@router.post("/feedback")
async def feedback(body: FeedbackBody) -> dict[str, Any]:
    async with session_scope() as session:
        trace = await session.get(Trace, body.trace_id)
        if trace is None:
            raise HTTPException(status_code=404, detail="trace not found")
        trace.feedback = body.score
        trace.feedback_comment = body.comment
    return {"ok": True}
