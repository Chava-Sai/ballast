"""OpenAI-compatible chat-completions provider (Groq, OpenRouter, Cerebras, Gemini-compat, Ollama).

Implemented directly on httpx rather than through a proxy library: we need raw access to
rate-limit headers on every response, and fewer dependencies means a smaller supply-chain
attack surface (see ADR 0002).
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Iterable
from typing import Any

import httpx

from app.gateway.providers.base import StreamEvent
from app.gateway.quota import parse_rate_headers
from app.gateway.types import ChatRequest, ProviderError, ProviderResponse, RateLimitedError, Usage


class _RetryWithout(Exception):
    """Internal signal: retry once after dropping unsupported optional fields."""


def _usage(raw: dict[str, Any] | None) -> Usage | None:
    if not raw:
        return None
    details = raw.get("prompt_tokens_details") or {}
    return Usage(
        input_tokens=int(raw.get("prompt_tokens") or 0),
        output_tokens=int(raw.get("completion_tokens") or 0),
        cached_tokens=int(details.get("cached_tokens") or 0),
    )


# Optional request fields a provider may not implement. If a provider rejects one with a 400 that names
# it, we drop it for that provider and retry once ("capability negotiation"), instead of failing over.
OPTIONAL_FIELDS = ("stream_options", "reasoning_effort", "response_format", "include_reasoning")

# Some models reject streaming outright (Groq: "text classification models do not support streaming",
# e.g. Llama Prompt Guard 2). Streaming is negotiated per model, not per provider.
_NO_STREAM_HINTS = ("not support streaming", "streaming is not supported", "does not support stream")


class OpenAICompatProvider:
    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: str | None,
        timeout_s: float = 60.0,
        max_tokens_field: str = "max_tokens",
        non_streaming_models: Iterable[str] = (),
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.max_tokens_field = max_tokens_field
        self.unsupported: set[str] = set()
        # models known (from config, or learned from a 400) to reject streaming
        self.no_stream: set[str] = set(non_streaming_models)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_models(self) -> list[str] | None:
        try:
            resp = await self._client.get(f"{self.base_url}/models")
            resp.raise_for_status()
            return [m["id"] for m in resp.json().get("data", [])]
        except Exception:
            return None

    def _payload(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None, stream: bool = True
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": req.messages,
            self.max_tokens_field: req.max_tokens,
            "temperature": req.temperature,
        }
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        if req.response_format:
            payload["response_format"] = req.response_format
        if extra:
            payload.update(extra)
        for key in self.unsupported:
            payload.pop(key, None)
        return payload

    def _negotiate(self, status: int, body: str, payload: dict[str, Any]) -> bool:
        """On a 400 naming a capability we used, stop using it (per provider, or per model for
        streaming). True => retry once without it."""
        if status != 400:
            return False
        lowered = body.lower()
        if payload.get("stream") and any(h in lowered for h in _NO_STREAM_HINTS):
            self.no_stream.add(payload["model"])
            return True
        dropped = [f for f in OPTIONAL_FIELDS if f in payload and f in body and f not in self.unsupported]
        self.unsupported.update(dropped)
        return bool(dropped)

    def _raise_for(self, status: int, body: str, payload: dict[str, Any], rate: Any) -> None:
        if status == 429:
            raise RateLimitedError(f"429 from {self.name}: {body}", status=429, rate=rate)
        if self._negotiate(status, body, payload):
            raise _RetryWithout()
        retryable = status >= 500 or status in (408, 409)
        raise ProviderError(f"{status} from {self.name}: {body}", status=status, retryable=retryable, rate=rate)

    async def stream(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None = None
    ) -> AsyncIterator[StreamEvent]:
        # Each negotiation round can drop one capability; a request needs at most a couple.
        for _ in range(len(OPTIONAL_FIELDS) + 2):
            once = self._complete_once if model in self.no_stream else self._stream_once
            try:
                async for event in once(model, req, extra):
                    yield event
                return
            except _RetryWithout:
                continue
        raise ProviderError(f"capability negotiation with {self.name} did not converge", status=400)

    async def _complete_once(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None
    ) -> AsyncIterator[StreamEvent]:
        """Non-streaming request, surfaced through the same event protocol (one delta, then done)."""
        payload = self._payload(model, req, extra, stream=False)
        payload.pop("stream", None)
        payload.pop("stream_options", None)
        started = time.perf_counter()
        try:
            resp = await self._client.post(f"{self.base_url}/chat/completions", json=payload)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderError(f"transport error from {self.name}: {exc!r}", status=None) from exc
        rate = parse_rate_headers(resp.headers)
        if resp.status_code != 200:
            self._raise_for(resp.status_code, resp.text[:500], payload, rate)
        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        usage = _usage(data.get("usage")) or _usage((data.get("x_groq") or {}).get("usage"))
        if usage is None:
            from app.gateway.tokens import count_message_tokens, count_tokens

            usage = Usage(input_tokens=count_message_tokens(req.messages), output_tokens=count_tokens(content))
        latency = (time.perf_counter() - started) * 1000
        if content:
            yield ("delta", content)
        yield (
            "done",
            ProviderResponse(
                content=content,
                usage=usage,
                model=data.get("model", model),
                finish_reason=choice.get("finish_reason"),
                http_status=200,
                rate=rate,
                latency_ms=latency,
                ttft_ms=latency,
            ),
        )

    async def _stream_once(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None
    ) -> AsyncIterator[StreamEvent]:
        payload = self._payload(model, req, extra)

        started = time.perf_counter()
        ttft: float | None = None
        parts: list[str] = []
        usage: Usage | None = None
        finish: str | None = None
        resp_model = model
        try:
            async with self._client.stream("POST", f"{self.base_url}/chat/completions", json=payload) as resp:
                rate = parse_rate_headers(resp.headers)
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", "replace")[:500]
                    self._raise_for(resp.status_code, body, payload, rate)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        raise ProviderError(f"stream error from {self.name}: {chunk['error']}", status=502)
                    resp_model = chunk.get("model", resp_model)
                    usage = _usage(chunk.get("usage")) or _usage((chunk.get("x_groq") or {}).get("usage")) or usage
                    for choice in chunk.get("choices") or []:
                        delta = (choice.get("delta") or {}).get("content")
                        if delta:
                            if ttft is None:
                                ttft = (time.perf_counter() - started) * 1000
                            parts.append(delta)
                            yield ("delta", delta)
                        if choice.get("finish_reason"):
                            finish = choice["finish_reason"]
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderError(f"transport error from {self.name}: {exc!r}", status=None) from exc

        content = "".join(parts)
        if usage is None:  # provider omitted usage: estimate so billing/quota stay sane
            from app.gateway.tokens import count_message_tokens, count_tokens

            usage = Usage(input_tokens=count_message_tokens(req.messages), output_tokens=count_tokens(content))
        yield (
            "done",
            ProviderResponse(
                content=content,
                usage=usage,
                model=resp_model,
                finish_reason=finish,
                http_status=200,
                rate=rate,
                latency_ms=(time.perf_counter() - started) * 1000,
                ttft_ms=ttft,
            ),
        )
