"""Provider interface: every backend speaks one streaming contract."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from app.gateway.types import ChatRequest, ProviderResponse

# Stream events: ("delta", str) for content tokens, then exactly one ("done", ProviderResponse).
StreamEvent = tuple[str, Any]


class Provider(Protocol):
    name: str

    def stream(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None = None
    ) -> AsyncIterator[StreamEvent]: ...

    async def list_models(self) -> list[str] | None: ...

    async def aclose(self) -> None: ...


async def collect(stream: AsyncIterator[StreamEvent]) -> ProviderResponse:
    final: ProviderResponse | None = None
    async for kind, payload in stream:
        if kind == "done":
            final = payload
    if final is None:
        raise RuntimeError("provider stream ended without a final response")
    return final
