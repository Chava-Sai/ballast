# Architecture

```mermaid
flowchart LR
    subgraph UI["Next.js Control Room"]
      chat[Chat + inspector] --- ops[Overview · Traces · Costs · SLOs · Prompts · Evals · Gaps · Decisions]
    end
    UI -- "SSE / REST" --> API

    subgraph API["FastAPI · app/"]
      direction TB
      G1[guardrail.input<br/>PII redaction · injection heuristics] --> C1[cache.lookup.exact]
      C1 --> R[retrieval.hybrid<br/>bge-small dense + BM25 · RRF] --> RR[retrieval.rerank<br/>MiniLM cross-encoder]
      RR --> C2[cache.lookup.semantic<br/>verify-before-serve]
      G1 -. concurrent .-> PG[Prompt Guard 2 classifier]
      C2 --> P[context.pack<br/>token budget] --> PV[prompt registry<br/>canary split] --> CX[complexity → tier]
      CX --> GW[[Gateway<br/>quota tracker · breakers · retries · fallback · shadow billing]]
      GW --> OUT[guardrail.output] --> EV[eval.groundedness tier-1] --> ADM[cache.admit quality-gated]
      ADM -. sampled, low priority .-> J[LLM judge tier-2]
    end

    GW --> Groq[(Groq<br/>gpt-oss-20b / 120b<br/>prompt-guard-2)]
    GW --> FB[(OpenAI-compatible fallback<br/>OpenRouter · Cerebras · Ollama)]
    GW --> MK[(Simulated provider<br/>offline · CI)]

    subgraph CTRL["Control loop · every 15 s"]
      SLO[SLO burn rates] --> DL[(Decision Log)]
      CAN[Canary analysis] --> DL
      DEG[Degradation ladder] --> DL
      GAP[Knowledge-gap clustering]
    end
    API <--> CTRL

    API --> DB[(SQL: traces · spans · ledger · evals · prompts · decisions)]
    API --> Q[(Qdrant: chunks + answer cache)]
    API --> KV[(KV: rate limits · budgets)]
    API -- OTLP --> PHX[(Phoenix / Tempo / Jaeger)]
    API -- /metrics --> PROM[(Prometheus → Grafana)]
```

## Request lifecycle
1. **Input guardrails:** PII is redacted before anything leaves for a provider; heuristic injection rules
   block obvious attacks instantly; Llama Prompt Guard 2 (separate Groq quota pool) runs *concurrently* with
   retrieval so it adds no latency on the happy path.
2. **Exact cache:** normalized question + prompt version.
3. **Hybrid retrieval:** dense (bge-small, 384-d) and BM25 sparse vectors fused with RRF in Qdrant, then
   cross-encoder reranking.
4. **Verified semantic cache:** see ADR 0005.
5. **Confidence gate:** if no passage clears a calibrated relevance floor, abstain without an LLM call.
6. **Context packing:** greedy by relevance under a token budget (8K TPM ceiling); duplicates removed.
7. **Prompt resolution:** stable or canary by deterministic hash split. The static system prompt goes first
   so Groq's prompt cache serves it (cached tokens skip rate limits and cost 50% less).
8. **Routing:** complexity score → tier; the router plans candidates by predicted quota fit and breaker
   state, streams from the first that accepts, and fails over before the first token.
9. **Output guardrails → tier-1 evaluation → cache admission → judge queue.**
10. The trace row, spans, ledger rows and eval rows are written asynchronously.

## Storage modes
| | Local (default) | Production (`deploy/docker-compose.yml`) |
|---|---|---|
| SQL | SQLite (WAL) | Postgres 17 |
| Vectors | Qdrant embedded (file) | Qdrant server |
| KV | in-memory | Redis |
| Models | ONNX via fastembed, cached in `backend/var/models` | baked into the image |

## Key modules
| Path | Responsibility |
|---|---|
| `app/gateway/router.py` | planning, admission, failover, streaming, ledger, gen_ai spans |
| `app/gateway/quota.py` | header parsing + sliding windows → `admit()` predictions |
| `app/gateway/breaker.py` | per-provider circuit breakers |
| `app/gateway/providers/mock.py` | simulated Groq: quota headers, 429s, prompt caching, extractive answers |
| `app/rag/pipeline.py` | the traced request pipeline |
| `app/cache/answer_cache.py` | provenance-aware, quality-gated, verified cache |
| `app/evals/groundedness.py` | tier-1 claim verifier |
| `app/control/*` | SLOs, canary, degradation, gaps, decision log, loop |
| `app/evals/offline.py` | offline suites + CI gate |

## Project layout

```
backend/app/
  gateway/    router, quota tracker, breakers, pricing, providers (Groq/OpenAI-compatible/simulated), keys
  rag/        chunking, embeddings, Qdrant store, retriever, packing, prompts registry, pipeline
  evals/      tier-1 verifier, LLM judge, calibration, worker, offline harness (CI gate)
  control/    SLO engine, canary controller, degradation ladder, gap detector, decision log, loop
  guardrails/ PII, injection (direct + indirect), policy
  cache/      provenance-aware answer cache
  telemetry/  OpenTelemetry tracing, Prometheus metrics, logging, content capture
backend/config/   models.yaml · pricing.yaml · slos.yaml · prompts/*.yaml
frontend/         Next.js: landing page, chat, knowledge base, 8 ops views, Playwright e2e/
data/             demo corpus · golden QA set · red-team set
deploy/           docker-compose, Prometheus, Grafana dashboard
docs/             architecture, ADRs, benchmarks
```
