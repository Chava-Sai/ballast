# Ballast

**Self-healing reliability for LLM apps.** A quota-aware LLM gateway built from scratch, grounded RAG
checked claim by claim, and a closed control loop that reroutes, rolls back and repairs on its own,
with every decision traced.

[![CI](https://github.com/Chava-Sai/ballast/actions/workflows/ci.yml/badge.svg)](https://github.com/Chava-Sai/ballast/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.13-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)
![Next.js](https://img.shields.io/badge/Next.js-16-black)
![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-gen__ai-6f42c1)
![Groq](https://img.shields.io/badge/LLM-Groq%20gpt--oss-f55036)

**[Live demo](https://ballast-llmops.vercel.app)** ·
**[Ask the assistant](https://ballast-llmops.vercel.app/chat)** ·
**[Control room](https://ballast-llmops.vercel.app/ops)** ·
[API health](https://ballast-api-947829320606.us-central1.run.app/readyz)

![The Ballast home page: requests flow from your app through the gateway to the cache, the 20B or 120B model, a fallback provider, or a block](docs/images/hero.gif)

## See it work

![A real question on the live demo: answered by Groq in under a second with a citation, every claim checked, then opened as an OpenTelemetry trace](docs/images/ask-and-trace.gif)

<sub>Recorded on the live demo: the question is answered by `gpt-oss-20b` on Groq in ~1 s for $0.00011, each
claim is checked against the passage it cites, and the request opens as a 19-span OpenTelemetry trace.</sub>

## Results

Every number below is reproducible from this repository; the source is linked in the last column.

| What | Result | How it was measured |
|---|---|---|
| Requests served on Groq's free tier | **4.0× more** than a plain client, **0** provider 429s (plain client: 70) | [benchmark](docs/benchmarks.md) |
| Provider silently tightens to 10 RPM / 100 RPD | Ballast takes **1** rate-limit error, a plain client **350** | [`test_stricter_quota.py`](backend/tests/test_stricter_quota.py) |
| Answer quality on real Groq models (54 questions) | **97.9%** key-fact accuracy, **97.9%** grounded, **100%** correct abstentions | [live eval](docs/evals.md) |
| Prompt-injection red team (15 attacks, 10 benign) | **100%** blocked, **0%** false positives | [live eval](docs/evals.md) |
| Answer cache | **1 ms** exact hits; a document edit invalidates **4%** of cached answers, not all | [benchmark](docs/benchmarks.md) |
| Bad prompt shipped as a canary | rolled back automatically after **11** requests | [benchmark](docs/benchmarks.md) |
| Fabricated numbers caught by the local verifier | **96%**, at **0** LLM calls and 0% false positives | [benchmark](docs/benchmarks.md) |
| Hosted demo latency, after a trace-led fix | re-rank **1,281 → 441 ms**, whole request **1.67 → 0.88 s** | [case study](docs/production-latency.md) |
| Cost | **$0.00012** per answer at list price; the public demo runs for **~$0.07 a month** | [shadow billing](docs/evals.md) |

## Follow one request

![The newest live request as a nine-stage pipeline: request, guard, exact cache, semantic cache, retrieve, route, generate, verify, answer, with the time each stage took and its OpenTelemetry attributes](docs/images/request-flow.png)

Every request is an OpenTelemetry trace with `gen_ai.*` attributes. The home page draws the newest live
request as its pipeline; selecting a stage shows the attributes that stage recorded (above: the router
chose `groq-small` after reading live rate-limit headers).

## What's inside

| | |
|---|---|
| **Quota-aware gateway** (no proxy library) | Reads Groq's `x-ratelimit-*` headers on every call, learns the limits the headers leave out from the first 429, routes by question complexity (20B vs 120B), circuit breakers and failover to any OpenAI-compatible provider |
| **Grounded RAG** | Hybrid dense + BM25 retrieval fused with RRF, cross-encoder re-ranking, token-budget packing, cited streaming answers |
| **Claim-level verification** | A local verifier checks every sentence against its sources on 100% of traffic at zero model cost; a sampled LLM judge calibrates it (Cohen's κ) |
| **Closed control loop** | SLOs with multi-window burn-rate alerts, Bayesian canary rollouts with automatic rollback, a degradation ladder, and a decision log with the evidence behind every action |
| **Provenance-aware cache** | Exact and semantic layers; each answer remembers the chunks it cited, so a document edit invalidates only the answers it affects, and ungrounded answers are never cached |
| **Guardrails** | PII redaction, injection heuristics plus Llama Prompt Guard 2, and quarantine for instructions hidden inside uploaded documents |
| **Observability and cost** | OpenTelemetry traces, Prometheus and Grafana, shadow billing per answer, per prompt version and per API key |
| **OpenAI-compatible API** | `/v1/chat/completions` with virtual keys, per-key rate limits and budgets, so any app can sit behind it |

## Screens

| Chat: cited answer and claim checks (live) | Trace waterfall and cost ledger (live) |
|---|---|
| ![Chat](docs/images/chat.png) | ![Trace](docs/images/trace.png) |
| **Control room overview** | **Costs and unit economics** |
| ![Overview](docs/images/overview.png) | ![Costs](docs/images/costs.png) |
| **Canary rollout and automatic rollback** | **SLOs and burn rates** |
| ![Prompts](docs/images/prompts.png) | ![SLOs](docs/images/slos.png) |
| **Decision log and fault injection** | **Evaluations and judge calibration** |
| ![Control](docs/images/control.png) | ![Evals](docs/images/evals.png) |
| **The control loop** | **Architecture, layer by layer** |
| ![Control loop](docs/images/control-loop.png) | ![Architecture](docs/images/architecture.png) |

<sub>Chat, trace and the request pipeline are captured on the live demo (Groq). Dashboards are from a local run
with simulated traffic, so their charts have enough history to show.</sub>

## Found in production

What the live deployment exposed that tests on a laptop did not, and how each was fixed (all covered by tests):

- **Re-ranking took 1.3 s on the hosted demo, 0.12 s locally.** Traces pointed at one stage; ONNX Runtime
  was sizing its thread pool from the host's CPUs on a 1-vCPU container. Sizing threads to the cgroup quota,
  re-ranking 12 candidates (quality unchanged) and warming models at startup made it **2.9× faster**.
  [Case study](docs/production-latency.md)
- **Traces on Cloud Run had no spans.** Cloud Run forwards a W3C `traceparent` marked not-sampled, and the
  default sampler obeyed it. Requests are now always recorded while still joining the caller's trace.
- **Groq's headers don't carry requests per minute.** They report requests per day and tokens per minute
  only, so a tighter per-minute limit is learned from the first 429, whose message names the limit.
- **Prompt Guard 2 was failing open.** Groq rejects streaming for classifier models; the gateway now learns
  per model whether streaming is supported and retries without it.
- **Real models write typography the simulator never did** (non-breaking hyphens, `【1】` citations,
  number words), which turned correct answers into misses. Normalising it moved measured fact accuracy
  from 89.6% to **97.9%**.
- **Prompt Guard flagged a benign question at 0.986.** Classifier-only verdicts now need very high
  confidence or a corroborating heuristic; borderline requests are answered and flagged for review.

## Architecture

```mermaid
flowchart LR
  UI[Next.js control room] -- SSE / REST --> API
  subgraph API[FastAPI]
    IN[Input guardrails] --> EC[Exact cache] --> RET[Hybrid retrieval + rerank] --> SC[Verified semantic cache]
    SC --> PK[Token-budget packing] --> PR[Prompt registry · canary split] --> GW[[Quota-aware gateway]]
    GW --> OG[Output guardrails] --> EV[Claim verifier] --> AD[Quality-gated cache admit]
    AD -.-> J[Sampled LLM judge]
  end
  GW --> G[(Groq gpt-oss 20B / 120B · Prompt Guard 2)]
  GW --> F[(OpenAI-compatible fallback)]
  CL[Control loop: SLO burn · canary · degradation · gaps] <--> API
  CL --> DL[(Decision log)]
  API --> S[(SQLite / Postgres · Qdrant · Redis)]
  API -- OTLP --> P[(Phoenix)]
  API -- /metrics --> M[(Prometheus → Grafana)]
```

**Stack:** Python 3.13, FastAPI, SQLAlchemy, httpx, Qdrant, fastembed (ONNX), OpenTelemetry, Prometheus,
Grafana · Next.js 16, React 19, Tailwind v4, React Three Fiber · Groq (gpt-oss-20b / 120b, Prompt Guard 2)
· Vercel and Google Cloud Run · GitHub Actions with an eval gate, pip-audit and an SBOM.

More: [architecture](docs/architecture.md) · [decision records](docs/adr/) · [design system](docs/design.md)

## Run it yourself

No Docker and no API key needed: without a key, Ballast runs on a simulator that reproduces Groq's quota
headers, 429s and prompt caching.

```bash
make setup       # Python and Node dependencies
make backend     # API on :8000, seeds the demo knowledge base
make frontend    # site on :3000, control room at /ops, assistant at /chat
```

Add a free key from [console.groq.com](https://console.groq.com/keys) to `.env` for real answers.
`make up` starts the full stack (Postgres, Qdrant, Redis, Prometheus, Grafana) with Docker Compose.

| Command | What it does |
|---|---|
| `make test` | 86 backend tests: router, quota, breakers, SLO math, canary statistics, cache invalidation, guardrails, API |
| `make eval` | Offline quality gate against the committed baseline (runs in CI) |
| `make eval-live` | The same suites against real Groq models |
| `make e2e` | 47 Playwright tests in Chrome, including an axe accessibility audit of all 11 pages |
| `make demo-canary` | Traffic plus a bad prompt canary: watch it get rolled back |
| `make demo-chaos` | Inject a Groq outage mid-traffic: watch the breaker open and traffic fail over |

## Cost to run

| Part | Plan | Per month |
|---|---|---|
| Model API (Groq) | Free tier, no card | $0 |
| Website (Vercel) | Hobby, no card | $0 |
| API (Google Cloud Run) | Free tier, scales to zero | $0 |
| Container image storage | Two newest images kept | ~$0.07 |

Usage and feedback without accounts: Vercel Web Analytics (cookie-free) for visitors, an anonymous daily
visitor id per question that never stores an address, and a rating panel (stars plus an optional comment,
PII redacted) that appears after a visitor's second answer. `scripts/usage_report.py` prints all three.

---

[Deployment guide](docs/deploy.md) · [Evaluations](docs/evals.md) · [Benchmarks](docs/benchmarks.md) ·
[Design notes and limitations](docs/limitations.md)
