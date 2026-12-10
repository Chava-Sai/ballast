# ADR 0001: A closed-loop control plane instead of passive dashboards

- Status: accepted
- Date: 2026-12-10

## Context
Most LLMOps stacks stop at observability: traces, token counts and eval scores land in a dashboard, and a
human decides what to do. On a free tier (Groq: 30 RPM, 1K RPD, 8K TPM per model) the failure modes are
fast and frequent: quota exhaustion, provider blips, a prompt change that quietly increases hallucination.
Waiting for a human means users see errors or wrong answers in the meantime.

## Decision
Ballast runs a control loop (`app/control/loop.py`, every 15 s) that turns signals into actions:

| Signal | Decision | Action |
|---|---|---|
| Live quota headroom, breaker state | degradation ladder L0–L3 | downgrade tier, pause judge, relax semantic threshold, cache-only |
| Groundedness/error rate per prompt arm | Bayesian canary analysis | step traffic up, promote, or roll back |
| SLI error rates over two windows | multi-window burn-rate alert | page/ticket decision recorded |
| Document change (content hashes) | provenance diff | invalidate only dependent cached answers |
| Abstentions + weak retrieval | clustering | knowledge-gap report |

Every action is written to an append-only **Decision Log** with its evidence, so automation stays auditable.

## Consequences
- Fast, consistent remediation; humans review decisions instead of making them under pressure.
- Thresholds (burn rates, canary confidence, ladder cut-offs) must be tuned; they live in YAML and code
  constants with tests (`tests/test_control.py`, `tests/test_api.py`).
- Operators can always override (manual degradation level, manual promote/rollback); overrides are logged.
