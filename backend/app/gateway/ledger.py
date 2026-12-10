"""Asynchronous cost ledger: every provider call (including failures) becomes an LLMCall row.

Writes are queued and flushed in the background so billing never adds latency to requests.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from app.telemetry.logging import get_logger

log = get_logger(__name__)


@dataclass
class LedgerEntry:
    purpose: str
    provider: str
    deployment: str
    model: str
    status: str
    http_status: int | None = None
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    price_version: str = ""
    latency_ms: float = 0.0
    trace_id: str | None = None
    api_key_id: str | None = None
    prompt_version: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class Ledger:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[LedgerEntry] = asyncio.Queue(maxsize=100_000)

    async def record(self, entry: LedgerEntry) -> None:
        try:
            self.queue.put_nowait(entry)
        except asyncio.QueueFull:
            log.warning("ledger_queue_full")

    async def flush(self) -> int:
        from app.db.models import LLMCall
        from app.db.session import session_scope

        entries: list[LedgerEntry] = []
        while not self.queue.empty() and len(entries) < 1000:
            entries.append(self.queue.get_nowait())
        if not entries:
            return 0
        try:
            async with session_scope() as session:
                session.add_all([LLMCall(**asdict(e)) for e in entries])
        except Exception as exc:
            log.warning("ledger_flush_failed", error=str(exc), count=len(entries))
        return len(entries)

    async def run_forever(self, interval_s: float = 1.0) -> None:
        while True:
            await self.flush()
            await asyncio.sleep(interval_s)
