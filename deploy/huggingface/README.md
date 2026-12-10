---
title: Ballast API
colorFrom: gray
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
short_description: Self-healing reliability for LLM apps (API backend)
---

# Ballast API

Backend of [Ballast](https://github.com/Chava-Sai/ballast): a quota-aware LLM gateway on Groq's free
tier, claim-level answer verification, and a control loop that rolls back, reroutes and repairs on its own.

- Health: `/readyz` · Live state: `/api/ops/live` · Traces: `/api/ops/traces`
- OpenAI-compatible endpoint: `/v1/chat/completions` (virtual API keys)

The control room UI is deployed separately; see the GitHub repository. Storage is ephemeral on Spaces:
the demo corpus is re-indexed on every restart.
