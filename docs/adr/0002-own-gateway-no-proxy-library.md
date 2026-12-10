# ADR 0002: Build the LLM gateway on httpx instead of a proxy library

- Status: accepted
- Date: 2026-12-10

## Context
Proxy libraries such as LiteLLM give multi-provider routing quickly, but:
1. Quota-aware routing needs the raw `x-ratelimit-*` headers of *every* response (Groq: requests = per
   day, tokens = per minute) and per-attempt control over failover, which is awkward behind an abstraction.
2. The LiteLLM PyPI package was compromised twice in 2026 (March: 1.82.7/1.82.8 via a poisoned CI
   scanner; October: 1.107.0). A credential-stealing dependency in the component that holds every
   provider key is a worst-case blast radius.

## Decision
Implement a small OpenAI-compatible provider on httpx (`app/gateway/providers/openai_compat.py`) and our
own router (`app/gateway/router.py`), quota tracker, circuit breakers, and price book. Dependencies are
pinned with `uv.lock`; CI runs `pip-audit` and produces a CycloneDX SBOM.

## Consequences
- ~600 lines of focused, fully tested code we understand end to end; streaming failover before first token.
- New providers must be OpenAI-compatible (Groq, OpenRouter, Cerebras, Gemini compat, Ollama all are).
- We own retries/backoff semantics: 429s update quota state and never trip breakers; 5xx/transport
  errors do.
