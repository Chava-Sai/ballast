"""Prometheus metrics (scraped at /metrics; dashboards provisioned in deploy/grafana)."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4, 6, 8, 12, 20)

REQUESTS = Counter("ballast_requests_total", "User-facing requests", ["route", "status", "cache", "prompt_version"])
REQUEST_LATENCY = Histogram(
    "ballast_request_latency_seconds", "End-to-end request latency", ["route", "cache"], buckets=LATENCY_BUCKETS
)
TTFT = Histogram("ballast_ttft_seconds", "Time to first token", ["deployment"], buckets=LATENCY_BUCKETS)
STAGE_LATENCY = Histogram("ballast_stage_latency_seconds", "Pipeline stage latency", ["stage"], buckets=LATENCY_BUCKETS)
LLM_CALLS = Counter("ballast_llm_calls_total", "Provider calls", ["deployment", "purpose", "status"])
TOKENS = Counter("ballast_tokens_total", "Tokens processed", ["deployment", "kind"])  # input|cached|output
COST = Counter("ballast_cost_usd_total", "Shadow-billed spend in USD", ["deployment", "purpose"])
CACHE_SAVINGS = Counter("ballast_cache_savings_usd_total", "Spend avoided by cache hits")
QUOTA_REMAINING = Gauge("ballast_quota_remaining_ratio", "Remaining provider quota (0-1)", ["deployment", "window"])
BREAKER_STATE = Gauge("ballast_breaker_state", "0=closed 1=half_open 2=open", ["provider"])
GROUNDEDNESS = Histogram(
    "ballast_groundedness_score", "Tier-1 groundedness score", buckets=(0.1, 0.3, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
)
GUARDRAIL_BLOCKS = Counter("ballast_guardrail_blocks_total", "Blocked requests", ["reason"])
DECISIONS = Counter("ballast_control_decisions_total", "Automated control actions", ["kind"])
DEGRADATION_LEVEL = Gauge("ballast_degradation_level", "Current degradation ladder level")
SLO_BUDGET_REMAINING = Gauge("ballast_slo_error_budget_remaining", "Error budget remaining (0-1)", ["slo"])
SLO_BURN_RATE = Gauge("ballast_slo_burn_rate", "Burn rate over the short alert window", ["slo", "window"])
