# ADR 0003: OpenTelemetry with GenAI semantic conventions, plus a local span store

- Status: accepted
- Date: 2026-12-10

## Context
We want vendor-neutral tracing that works with Phoenix, Jaeger, Tempo or Datadog, and a built-in
Control Room that works with zero extra infrastructure. The OTel GenAI semantic conventions
(`gen_ai.*`) are the emerging standard but, as of late 2026, are still marked *Development*.

## Decision
- Instrument with the OpenTelemetry SDK. One trace per request; one span per stage.
- LLM spans use `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`,
  `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, …
  All attribute names are centralised in `app/telemetry/tracing.py`, so a spec rename is a one-line change.
- Export to (a) a SQL span store via an in-process queue (powers the waterfall UI) and (b) any OTLP/HTTP
  endpoint when `BALLAST_OTLP_ENDPOINT` is set (e.g. Arize Phoenix in `docker compose --profile phoenix`).
- Prompts/answers are correlated by SHA-256 hash; text is stored only per `content_capture`
  (`none | redacted | full`, default `redacted` with PII removed).

## Consequences
- No vendor lock-in; Phoenix/Langfuse/Grafana Tempo can consume the same spans.
- Request summary rows (`traces` table) are written by the pipeline itself for cheap aggregation;
  spans carry the detail.
