"""OpenTelemetry tracing.

Every request produces one trace with a child span per pipeline stage. Spans are exported to:
  * the local SQL span store (powers the Control Room waterfall), always;
  * any OTLP/HTTP backend (Arize Phoenix, Jaeger, Grafana Tempo, ...) when configured.

LLM spans follow the OpenTelemetry GenAI semantic conventions (`gen_ai.*`). Those conventions
are still in *Development* status, so attribute names are centralised here (see ADR 0003).
"""

from __future__ import annotations

import asyncio
import queue
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased
from opentelemetry.trace import Span, Status, StatusCode

from app.telemetry.logging import get_logger

log = get_logger(__name__)

# GenAI semantic convention attribute names (centralised: the spec is still evolving).
GEN_AI_OPERATION = "gen_ai.operation.name"
GEN_AI_PROVIDER = "gen_ai.provider.name"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_RESPONSE_MODEL = "gen_ai.response.model"
GEN_AI_MAX_TOKENS = "gen_ai.request.max_tokens"
GEN_AI_TEMPERATURE = "gen_ai.request.temperature"
GEN_AI_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
GEN_AI_CACHED_TOKENS = "gen_ai.usage.cache_read.input_tokens"
GEN_AI_FINISH_REASONS = "gen_ai.response.finish_reasons"

_tracer_provider: TracerProvider | None = None


class QueueSpanExporter(SpanExporter):
    """Hands finished spans to an asyncio drainer that bulk-inserts them into SQL.

    The OTel batch processor exports from a worker thread; the database layer is async,
    so we bridge with a thread-safe queue instead of opening a second sync engine.
    """

    def __init__(self, maxsize: int = 50_000) -> None:
        self.queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=maxsize)
        self.dropped = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            try:
                self.queue.put_nowait(_span_to_row(span))
            except queue.Full:
                self.dropped += 1
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def _ns_to_dt(ns: int | None) -> datetime:
    return datetime.fromtimestamp((ns or 0) / 1e9, tz=UTC)


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def _span_to_row(span: ReadableSpan) -> dict[str, Any]:
    ctx = span.get_span_context()
    parent = span.parent
    start, end = span.start_time or 0, span.end_time or 0
    return {
        "span_id": format(ctx.span_id, "016x") if ctx else "",
        "trace_id": format(ctx.trace_id, "032x") if ctx else "",
        "parent_id": format(parent.span_id, "016x") if parent else None,
        "name": span.name,
        "start_time": _ns_to_dt(start),
        "end_time": _ns_to_dt(end),
        "duration_ms": max(0.0, (end - start) / 1e6),
        "status": "error" if span.status.status_code == StatusCode.ERROR else "ok",
        "attributes": {k: _jsonable(v) for k, v in (span.attributes or {}).items()},
        "events": [
            {
                "name": e.name,
                "time": _ns_to_dt(e.timestamp).isoformat(),
                "attributes": {k: _jsonable(v) for k, v in (e.attributes or {}).items()},
            }
            for e in span.events
        ],
    }


_queue_exporter: QueueSpanExporter | None = None


def setup_tracing(service_name: str, otlp_endpoint: str | None) -> QueueSpanExporter:
    """Configure the global tracer provider (idempotent). Returns the SQL queue exporter.

    The SQL exporter only enqueues a row, so it runs synchronously as each span ends. A batch
    processor would add a worker thread, and on hosts that throttle CPU between requests (Cloud Run)
    that thread starves and spans never reach the store; the asyncio drainer has no such problem.
    """
    global _tracer_provider, _queue_exporter
    if _tracer_provider is not None and _queue_exporter is not None:
        return _queue_exporter
    # Record every request, even when an upstream proxy marks it unsampled. Cloud Run's front end sends
    # a W3C `traceparent` that is often flagged not-sampled; the default parent-based sampler would then
    # make every span non-recording (valid trace id, nothing exported) and the trace store stays empty.
    # Requests still join the caller's trace id, so they correlate with the platform's own traces.
    sampler = ParentBased(root=ALWAYS_ON, remote_parent_not_sampled=ALWAYS_ON)
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}), sampler=sampler)
    exporter = QueueSpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    if otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint)))
        log.info("otlp_export_enabled", endpoint=otlp_endpoint)
    trace.set_tracer_provider(provider)
    _tracer_provider = provider
    _queue_exporter = exporter
    return exporter


def force_flush() -> None:
    if _tracer_provider is not None:
        _tracer_provider.force_flush()


def get_tracer() -> trace.Tracer:
    return trace.get_tracer("ballast")


def trace_id_of(span: Span) -> str:
    return format(span.get_span_context().trace_id, "032x")


def mark_error(span: Span, exc: BaseException) -> None:
    span.record_exception(exc)
    span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))


async def drain_spans_forever(exporter: QueueSpanExporter, interval_s: float = 1.0) -> None:
    """Background task: move exported spans from the queue into the SQL span store."""
    while True:
        await drain_spans_once(exporter)
        await asyncio.sleep(interval_s)


async def drain_spans_once(exporter: QueueSpanExporter, max_batch: int = 2000) -> int:
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    from app.db.models import SpanRecord
    from app.db.session import session_scope

    rows: list[dict[str, Any]] = []
    while len(rows) < max_batch:
        try:
            rows.append(exporter.queue.get_nowait())
        except queue.Empty:
            break
    if not rows:
        return 0
    try:
        async with session_scope() as session:
            dialect = session.bind.dialect.name if session.bind else ""
            if dialect == "sqlite":
                await session.execute(sqlite_insert(SpanRecord).values(rows).on_conflict_do_nothing())
            elif dialect == "postgresql":
                from sqlalchemy.dialects.postgresql import insert as pg_insert

                await session.execute(pg_insert(SpanRecord).values(rows).on_conflict_do_nothing())
            else:
                session.add_all([SpanRecord(**r) for r in rows])
    except Exception as exc:  # never let telemetry take down the app
        log.warning("span_drain_failed", error=str(exc), count=len(rows))
    return len(rows)
