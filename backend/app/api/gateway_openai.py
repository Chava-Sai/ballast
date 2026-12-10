"""OpenAI-compatible endpoint: put any app behind the Ballast gateway.

Clients authenticate with a Ballast virtual key and get quota-aware routing, fallback,
shadow billing, per-key budgets, and full tracing, with no code change beyond base_url.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.api.deps import container
from app.container import Container
from app.db.models import Trace
from app.db.session import session_scope
from app.gateway.types import ChatRequest, GatewayResult, NoCapacityError
from app.guardrails.pii import redact
from app.telemetry import metrics
from app.telemetry.content import capture, fingerprint
from app.telemetry.tracing import get_tracer, trace_id_of

router = APIRouter(prefix="/v1", tags=["openai-compatible"])


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class CompletionBody(BaseModel):
    model: str = Field(default="auto", description="auto | small | large | <deployment id>")
    messages: list[Message] = Field(min_length=1)
    max_tokens: int | None = Field(default=None, ge=1, le=4096)
    temperature: float = Field(default=0.2, ge=0, le=2)
    stream: bool = False


def _resolve(c: Container, model: str) -> dict[str, Any]:
    if model in ("auto", "small"):
        return {"tier": "small"}
    if model == "large":
        return {"tier": "large"}
    ids = {d.id for d in c.gateway.deployments}
    if model in ids:
        return {"deployment": model}
    by_model = [d.id for d in c.gateway.deployments if d.model == model]
    if by_model:
        return {"deployment": by_model[0]}
    raise HTTPException(status_code=404, detail=f"unknown model '{model}'")


@router.get("/models")
async def models(c: Container = Depends(container)) -> dict[str, Any]:
    data = [{"id": alias, "object": "model", "owned_by": "ballast"} for alias in ("auto", "small", "large")]
    data += [
        {"id": d.id, "object": "model", "owned_by": d.provider, "upstream": d.model}
        for d in c.gateway.deployments
        if d.tier != "guard"
    ]
    return {"object": "list", "data": data}


@router.post("/chat/completions", response_model=None)
async def completions(
    body: CompletionBody, c: Container = Depends(container), authorization: str | None = Header(default=None)
) -> JSONResponse | EventSourceResponse:
    raw_key = authorization.split(" ", 1)[1] if authorization and " " in authorization else None
    check = await c.keys.authenticate(raw_key)
    if not check.ok:
        raise HTTPException(status_code=check.status, detail=check.reason)
    assert check.key is not None
    key_id = check.key.id
    target = _resolve(c, body.model)
    # PII never leaves for the provider.
    messages = [{"role": m.role, "content": redact(m.content)[0]} for m in body.messages]
    max_tokens = min(body.max_tokens or c.gateway.policy.max_output_tokens, 4096)
    req_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())

    async def run(emit_delta: Any) -> GatewayResult:
        tracer = get_tracer()
        started = time.perf_counter()
        with tracer.start_as_current_span("gateway.request") as span:
            trace_id = trace_id_of(span)
            req = ChatRequest(
                messages=messages,
                max_tokens=max_tokens,
                temperature=body.temperature,
                purpose="gateway",
                trace_id=trace_id,
                api_key_id=key_id,
                **target,
            )
            status, result, error = "ok", None, None
            try:
                async for kind, payload in c.gateway.stream(req):
                    if kind == "delta":
                        await emit_delta(payload)
                    elif kind == "done":
                        result = payload
            except NoCapacityError as exc:
                status, error = "degraded", exc
            latency = (time.perf_counter() - started) * 1000
            async with session_scope() as session:
                session.add(
                    Trace(
                        id=trace_id,
                        route="gateway",
                        api_key_id=key_id,
                        status=status,
                        error_type="no_capacity" if error else None,
                        latency_ms=latency,
                        query_hash=fingerprint(messages[-1]["content"]),
                        query_text=capture(messages[-1]["content"]),
                        answer_text=capture(result.content) if result else "",
                        provider=result.provider if result else None,
                        model=result.model if result else None,
                        deployment=result.deployment if result else None,
                        input_tokens=result.usage.input_tokens if result else 0,
                        cached_tokens=result.usage.cached_tokens if result else 0,
                        output_tokens=result.usage.output_tokens if result else 0,
                        cost_usd=result.cost_usd if result else 0.0,
                        fallback_used=bool(result and result.fallback_used),
                    )
                )
            metrics.REQUESTS.labels("gateway", status, "miss", "-").inc()
            if result:
                await c.keys.add_spend(key_id, result.cost_usd)
            if error:
                raise HTTPException(status_code=429, detail=str(error))
            assert result is not None
            return result

    if not body.stream:

        async def _noop(_: str) -> None:
            return None

        result = await run(_noop)
        return JSONResponse(
            {
                "id": req_id,
                "object": "chat.completion",
                "created": created,
                "model": result.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": result.content},
                        "finish_reason": result.finish_reason or "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": result.usage.input_tokens,
                    "completion_tokens": result.usage.output_tokens,
                    "total_tokens": result.usage.total,
                    "prompt_tokens_details": {"cached_tokens": result.usage.cached_tokens},
                },
                "ballast": {
                    "deployment": result.deployment,
                    "cost_usd": result.cost_usd,
                    "fallback_used": result.fallback_used,
                },
            }
        )

    async def stream() -> AsyncIterator[dict[str, Any]]:
        import asyncio

        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def emit(delta: str) -> None:
            await queue.put(
                {
                    "id": req_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": body.model,
                    "choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": None}],
                }
            )

        async def worker() -> None:
            try:
                result = await run(emit)
                await queue.put(
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": result.model,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": result.finish_reason or "stop"}],
                        "usage": {
                            "prompt_tokens": result.usage.input_tokens,
                            "completion_tokens": result.usage.output_tokens,
                            "total_tokens": result.usage.total,
                        },
                    }
                )
            except HTTPException as exc:
                await queue.put({"error": {"message": exc.detail, "type": "capacity"}})
            finally:
                await queue.put(None)

        task = asyncio.create_task(worker())
        c.track(task)
        while (item := await queue.get()) is not None:
            yield {"data": json.dumps(item)}
        yield {"data": "[DONE]"}

    return EventSourceResponse(stream())
