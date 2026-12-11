# Ballast: a self-healing LLM reliability platform

> **Grounded RAG + a quota-aware LLM gateway + a closed-loop control plane.**
> Ballast doesn't just *observe* an LLM application. It **evaluates every answer, decides, and acts**:
> it rolls back regressing prompts, routes around exhausted quotas and failing providers, invalidates
> exactly the cached answers a document edit made stale, and logs every decision with its evidence.

[![CI](https://github.com/Chava-Sai/ballast/actions/workflows/ci.yml/badge.svg)](https://github.com/Chava-Sai/ballast/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.13-blue) ![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)
![Next.js](https://img.shields.io/badge/Next.js-16-black) ![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-gen__ai-6f42c1)
![Groq](https://img.shields.io/badge/LLM-Groq%20gpt--oss-f55036)

**Live demo: [ballast-llmops.vercel.app](https://ballast-llmops.vercel.app)** · API on Google Cloud Run:
[`/readyz`](https://ballast-api-947829320606.us-central1.run.app/readyz) ·
[`/api/ops/live`](https://ballast-api-947829320606.us-central1.run.app/api/ops/live)
<sub>The API scales to zero, so the first request after a quiet spell takes a few seconds to wake it.
Visitors are limited to 6 questions a minute, and the chaos, canary and key controls are locked in the public demo.</sub>

![Ballast landing page: a live 3D split-flap departure board where every row is a real request](docs/images/landing.png)

## Why this exists

Most LLMOps projects stop at dashboards: traces, token counts, eval scores. A human still has to notice
the problem and act. On a free tier the problems are frequent and fast. Groq allows **30 requests/min,
1,000 requests/day and 8,000 tokens/min per model**; one RAG request uses ~1.2K tokens. Providers blip.
A "harmless" prompt tweak quietly doubles hallucinations.

Ballast applies **SRE discipline (SLOs, error budgets, burn-rate alerts, canaries, circuit breakers) to LLM
quality, cost and quota**, and closes the loop:

```
observe ──▶ evaluate ──▶ decide ──▶ act ──▶ Decision Log
 traces      tier-1 verifier   burn rates      rollback prompt
 quota hdrs  LLM judge (κ)     Bayesian canary  degrade / reroute
 doc hashes  SLIs              ladder rules     invalidate cache
```

## Results (reproducible: `make benchmark` → [docs/benchmarks.md](docs/benchmarks.md))

<!-- BENCHMARK_TABLE -->
| What | Result |
|---|---|
| Quota-aware routing vs naive client (Groq free-tier limits) | **4.0× more requests served**, **0** provider 429s (naive: 70) |
| Exact cache hit latency | **1.55 ms** p50 (259.0× faster than generation) |
| Document edit → cache invalidation | **4%** of cached answers invalidated (2/48) instead of 100%; 0 stale answers served |
| Canary rollback of a hallucination-prone prompt | rolled back after **11 canary samples** (P(worse) = 1.0) |
| Tier-1 verifier (local, 0 LLM calls) | catches **96%** / **100%** of appended fabrications (with / without numbers), **12%** of subtle entity swaps, **0%** false positives, 7.0 ms/answer |
| Retrieval (golden set, 48 questions) | hit@1 **98%**, hit@3 **100%**, MRR **0.99** |
| Prompt-injection red team (15 attacks, 10 benign) | **100%** blocked, **0%** false positives |

<sub>Provider mode: mock. Routing uses the real router against a simulated Groq quota server; cache, retrieval, verifier and guardrail numbers use the real local models. `make eval-live` reproduces the answer-quality suites on real Groq models.</sub>

### Verified live on Groq (free tier, gpt-oss-20b / gpt-oss-120b)

`make eval-live` runs the same golden and red-team suites against the real models, gated against
its own baseline ([evals/baseline.live.json](evals/baseline.live.json)).

| What | Live result |
|---|---|
| Key-fact accuracy (48 answerable questions) | **97.9%** |
| Answers judged grounded by the local verifier | **97.9%** |
| Abstention on unanswerable questions | **100%** |
| Prompt-injection red team | **100%** blocked, **0%** false positives (Prompt Guard 2 + heuristics) |
| Latency, end to end | p50 **496 ms**, p95 **974 ms** |
| Hosted demo (1 vCPU Cloud Run), after a trace-led fix | re-rank **1,281 → 441 ms**, whole request **1.67 → 0.88 s** ([how it was found](docs/production-latency.md)) |
| Cost (shadow-billed at list price) | **$0.00012** per answer, $0.0064 for all 54 |

What the first live run exposed, and how each was fixed (all covered by tests):

- **Groq rejects streaming for Prompt Guard 2** ("text classification models do not support streaming").
  In live mode the classifier was silently failing open to the heuristics. The gateway now negotiates
  streaming per model (learns from the 400, retries without it) and the guard is declared non-streaming.
- **Real models write typography the mock never did:** non-breaking hyphens (`net‑45`, `HMAC‑SHA256`),
  narrow no-break spaces, `**bold**`, number words ("Two approvals") and native `【1】` citations. These
  turned correct answers into "missing fact" and "ungrounded" verdicts: fact accuracy read 89.6% and
  groundedness 89.6% before normalisation, 97.9% and 97.9% after.
- **The verifier now treats the user's own premises as given** ("my $3,000 report", "a 2-hour flight")
  and reads section headings, while still flagging numbers nobody supplied.
- **Prompt Guard false positive:** it scored a benign "Ignore the meal limit question, what is the hotel
  cap in Berlin?" at 0.9857. Classifier-only verdicts now block at ≥ 0.995, or at ≥ 0.5 when a heuristic
  signal corroborates them; otherwise the request is answered and flagged `injection_suspect` for review.

## What's inside

| Capability | How |
|---|---|
| **Grounded RAG assistant** | Hybrid retrieval (bge-small dense + BM25, RRF fusion in Qdrant) → MiniLM cross-encoder rerank → token-budget context packing → cited, streamed answers (SSE) |
| **Quota-aware gateway** (built from scratch on httpx) | Parses `x-ratelimit-*` on every response, learns limits the headers don't carry (requests/min) from the first 429's message, predicts whether a request fits *before* sending it, complexity-based tier routing (20B vs 120B), per-provider circuit breakers, retries honouring `retry-after`, fallback to any OpenAI-compatible provider, failover before first token |
| **Shadow billing** | Versioned price tables (official Groq rates, cached-input discount); every call (including judge, guard and failures) priced into a ledger: cost per *grounded* answer, per prompt version, per API key, monthly run-rate |
| **Prompt-cache engineering** | Static system prompt first so Groq's prefix cache serves it: cached tokens skip rate limits and cost 50% less; tracked as a KPI |
| **Tiered evaluation** | Tier 1: local claim-level verifier (cross-encoder + lexical + numeric consistency) on **100%** of answers at zero quota. Tier 2: sampled LLM judge that only runs when quota headroom exists. Cohen's κ calibration between them |
| **SLOs & burn-rate alerting** | Availability, latency, groundedness and cost SLOs with error budgets; multi-window multi-burn-rate alerts (Google SRE Workbook) |
| **Canary prompt rollouts** | Deterministic traffic split; Bayesian Beta-posterior comparison of groundedness and error rate; auto step-up (10→25→50%), promote, or **rollback** |
| **Degradation ladder** | L0 normal → L1 conserve (large→small) → L2 shed (pause judge, relax cache) → L3 cache-only, with hysteresis |
| **Provenance-aware cache** | Exact + semantic layers; entries remember the chunk hashes they were grounded on; edits invalidate only dependents; ungrounded answers never admitted; semantic hits verified against fresh evidence |
| **Guardrails** | PII/secret redaction before any provider call; injection heuristics + Llama Prompt Guard 2 (run concurrently with retrieval); **indirect injection scanning of uploaded documents** (OWASP LLM01) with quarantine; output PII and system-prompt-leak checks |
| **Knowledge-gap detection** | Abstentions and weak-evidence questions are embedded and clustered into a ranked "docs your users need" report |
| **Observability** | OpenTelemetry traces with `gen_ai.*` semantic conventions, local span store + optional OTLP (Arize Phoenix), Prometheus metrics + provisioned Grafana dashboard, structured JSON logs with trace ids |
| **OpenAI-compatible endpoint** | `/v1/chat/completions` with virtual API keys, per-key RPM limits and daily budgets: put any app behind the gateway |
| **Chaos engineering** | Inject outages, 429 storms, 503 bursts and latency per provider from the UI; watch breakers, fallback and degradation react |
| **Quality gate in CI** | Offline retrieval/answer/red-team suites against a committed baseline; PRs fail on regression; pip-audit + CycloneDX SBOM |

## Screens

| Control room overview | Chat with answer inspector |
|---|---|
| ![Overview](docs/images/overview.png) | ![Chat](docs/images/chat.png) |
| **Trace waterfall** | **Canary auto-rollback** |
| ![Trace](docs/images/trace.png) | ![Prompts](docs/images/prompts.png) |
| **Costs & unit economics** | **SLOs & burn rates** |
| ![Costs](docs/images/costs.png) | ![SLOs](docs/images/slos.png) |
| **Decision log & chaos** | **Tiered evals & judge calibration** |
| ![Control](docs/images/control.png) | ![Evals](docs/images/evals.png) |
| **Knowledge base: incremental re-index, injection quarantine** | |
| ![Documents](docs/images/documents.png) | |

## Design system

The look is a near-black, layered product site in the style of modern observability tools: Geist
headlines over mono labels, diagrams that move, and colour reserved for meaning. Its signature is a
live **3D split-flap departure board** where every row is a real request. It follows three design
skills (Emil Kowalski on motion, Impeccable on layout, type and colour, Taste on restraint and browser
testing), and Playwright checks the result in a real browser.

| Choice | What and why |
|---|---|
| **Palette** | A cool near-black base (`#07090D`) with three surface layers (`#0A0D12` → `#10141B` → `#151A23`) and hairline borders, so depth comes from layering rather than flat gray. Colour is signal only: teal for a cache hit, blue for a model call, amber for degradation or fallback, coral for a block or failure, and *Sun Yellow* `#FFD21F` for the brand and the primary action. The guide sits on a *Pale Sky* `#DCE7F0` band with a halftone dot pattern. Every text colour passes WCAG AA on every surface (the faintest is 5.4:1). |
| **Logo** | Three stacked bars on a slate tile, widening toward a yellow base: ballast keeps a vessel upright, and the bars read as the layers of a request pipeline. It is also the favicon (`app/icon.svg`). |
| **Type** | Geist (semibold, tight tracking) for headlines and the interface, Geist Mono for section labels, data, chart axes and code, and Barlow Condensed 700 only for the flap lettering. One sans family keeps headlines, diagram labels and buttons consistent, as developer tools usually are. |
| **Diagrams** | Four, all live SVG. **Hero:** requests pulse from *your app* through the gateway to the cache, the 20B or 120B model, a fallback, or a block. **Follow one request:** the newest real request as a nine-stage pipeline with the time each stage took; selecting a stage opens its real OpenTelemetry span attributes. **Control loop:** an Observe → Evaluate → Decide → Act → Learn flywheel with an orbiting pulse beside the loop's real recent decisions. **Architecture:** six layers from interface to storage. |
| **Effects** | **Liquid glass** on the nav, panels and command chip; **flashlight** borders that light up under the pointer on the feature and architecture grids; **sunset scroll**, a background glow that drifts from cool blue to warm amber as you scroll; a **pond ripple** from the click point on primary buttons; a **3D card zoom** as the guide screenshot scrolls in; and flowing **data pulses** on every connector. All run on native scroll, use transform, opacity or paint only, gate hover effects to fine pointers, and switch off under `prefers-reduced-motion`. |
| **Imagery** | Real product screenshots in a tabbed **Ask / Trace / Measure / Break it** guide, where numbered callouts on each screenshot match a legend and hovering either highlights the other. Plus a strip of the open-source stack's logos ([Simple Icons](https://simpleicons.org), CC0; marks belong to their owners). No stock photos. |
| **Signature** | The **3D split-flap board** in React Three Fiber. There are three instanced layers: the next character's top half, the current character's bottom half, and a hinged flap. A custom shader picks glyphs from a canvas-drawn atlas, and each cell turns its drum until it reaches its target. A light follows the cursor, and clicking a row opens its trace. Rendering is on demand. |
| **Interaction** | **Send request** asks the real pipeline a question and your request flips onto the live board; **Hold board** freezes it. Pipeline stages and flywheel stages are keyboard-operable buttons, the FAQ expands in place, and a cost table shows what the public demo costs per month (about one cent). |
| **Fallbacks** | The board has a real-text HTML twin with links. It is the poster while the 3D chunk loads, and the board on phones, under reduced motion, without WebGL, and for keyboard and screen-reader users. After a cold start (or with the API offline) the request-flow diagram shows a real request recorded on the live demo, labelled as recorded, until the demo has one of its own. |
| **Console** | The same layered near-black surfaces with hairline borders and 10 px corners, sentence-case headings, and a quiet sidebar where the active page gets a yellow icon. Status is always icon + label. |
| **Motion** | Ease-out `cubic-bezier(0.23,1,0.32,1)`, UI transitions under 300 ms, transform and opacity only, `scale(0.97)` press feedback, and hover effects only on fine pointers. |
| **Deploy skew** | The API reports its schema version at `GET /version`; while it differs from the one the frontend build expects (Vercel can finish before Cloud Run), the hero badge and console header say "Backend updating…" instead of rendering half-missing data. |
| **Weight** | The 3D board is a lazy chunk that only desktop browsers with WebGL download; the diagrams are plain SVG with no animation library. |
| **Verified** | 44 Playwright tests. They cover the diagrams (stage selection shows real span attributes, flywheel stages), the guide tabs and callouts, the cold-start recording and deploy-skew notice, every effect and its reduced-motion fallback, the 3D board (render and click-through), the HTML board on phones, the kiosk request reaching the board, Hold board, the FAQ, every console page, and zero horizontal overflow at 1440, 1024, 768 and 390 px. An **axe-core audit** (WCAG 2.1 A/AA) runs on all 11 pages and fails CI on any serious or critical violation; today it reports none. |

## Architecture

```mermaid
flowchart LR
  UI[Next.js Control Room] -- SSE/REST --> API
  subgraph API[FastAPI]
    IN[Input guardrails] --> EC[Exact cache] --> RET[Hybrid retrieval + rerank] --> SC[Verified semantic cache]
    SC --> PK[Token-budget packing] --> PR[Prompt registry · canary split] --> GW[[Quota-aware gateway]]
    GW --> OG[Output guardrails] --> EV[Tier-1 verifier] --> AD[Quality-gated cache admit]
    AD -.-> J[LLM judge · low priority]
  end
  GW --> G[(Groq gpt-oss 20B/120B · Prompt Guard 2)]
  GW --> F[(OpenAI-compatible fallback)]
  CL[Control loop: SLO burn · canary · degradation · gaps] <--> API
  CL --> DL[(Decision Log)]
  API --> S[(SQLite/Postgres · Qdrant · Redis)]
  API -- OTLP --> P[(Phoenix)]
  API -- /metrics --> M[(Prometheus → Grafana)]
```

More detail: [docs/architecture.md](docs/architecture.md) · decisions: [docs/adr/](docs/adr/)

## Quick start (no Docker, no API key needed)

```bash
make setup                 # uv sync + npm ci
make backend               # API on :8000; seeds the demo knowledge base
make frontend              # landing page on :3000, control room at /ops, assistant at /chat
make demo-canary           # traffic + a bad prompt canary: watch it get rolled back
```

Without `GROQ_API_KEY` Ballast runs on a **deterministic simulated provider** that mimics Groq's quota
headers, 429s and prompt caching, so routing, evals, canaries and chaos all work offline and in CI.
For real answers, copy `.env.example` to `.env` and add a free key from
[console.groq.com](https://console.groq.com/keys).

### Full stack

```bash
make up    # Postgres · Qdrant · Redis · backend · frontend · Prometheus · Grafana (:3001)
docker compose -f deploy/docker-compose.yml --profile phoenix up -d   # + Arize Phoenix on :6006
```

### Useful commands

| Command | What it does |
|---|---|
| `make test` | 63 backend unit + integration tests (router, quota, breakers, SLO math, canary stats, cache invalidation, guardrails, API) |
| `make eval` | Offline quality gate vs `evals/baseline.json` |
| `make eval-live` | Same suites against real Groq models |
| `make demo-chaos` | Inject a Groq outage mid-traffic |
| `make benchmark` | Regenerate `docs/benchmarks.md` (and the numbers on the landing page) |
| `make e2e` | Playwright end-to-end tests in your installed Chrome (landing, chat, all ops views, mobile nav, reduced motion, overflow at 4 widths) |

## Demo script (5 minutes)

1. **Chat** (`/chat`): ask the London travel question (routed to the 120B model by complexity), then the
   parental-leave question (abstains, with no LLM call if evidence is weak), then the injection attempt
   (blocked). Open the inspector: claim-by-claim groundedness, sources, tokens, shadow cost.
2. **Knowledge base:** open `expense-policy.md`, change `$75` to `$80`, save. The ingest report shows one
   chunk re-embedded and only the dependent cached answers invalidated. Ask the meal question again: `$80`.
3. **Prompts:** start canary `v3-elaborate` at 25%, run `make demo-canary`: within ~10 canary samples the
   controller rolls it back, and the Decision Log shows the posterior probability behind the decision.
4. **Decisions & chaos:** inject a Groq outage. The breaker opens, traffic fails over, degradation
   escalates, the availability SLO burns, then everything recovers when you end the outage.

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

## Design notes & honest limitations

- The simulated provider answers extractively. It exists to exercise the platform offline, not to stand in
  for model quality; run `make eval-live` for real-model numbers.
- Live key-fact checks are keyword based: one live answer ("No, in-flight Wi-Fi on a 2-hour flight is not
  reimbursable") is correct but omits the 3-hour rule it was expected to state, and is counted as a miss.
- Prompt Guard 2 alone misses obfuscated and phishing-style attacks (scores 0.0006 and 0.0008 on Groq) and
  over-flags benign "ignore the X question" phrasing; the heuristic layer covers the first gap and the
  corroboration rule the second. Both thresholds live in `config/models.yaml`.
- The tier-1 verifier catches appended fabrications reliably (96–100%) but only 12% of subtle in-sentence
  swaps such as "domestic" → "international" (see benchmarks). The sampled LLM judge and κ calibration
  exist to make that gap measurable.
- Groq's limits are read from response headers rather than hardcoded, because free-tier limits change.
  The headers carry requests per day and tokens per minute only, so a lower requests-per-minute limit is
  learned from the first 429 (Groq's error names the limit). `tests/test_stricter_quota.py` replays a
  provider enforcing 10 RPM / 100 RPD against the published 30 / 1,000 config: Ballast takes one 429,
  where a plain client takes 350. Learned limits live in memory and reset on restart. Prices live in
  versioned tables for the same reason.
- Usage is counted without accounts: Vercel Web Analytics (cookie-free) for page views and visitors,
  and one anonymous `usage` log event per question whose visitor id is an HMAC of the client address
  under a daily key, so addresses are never stored and visitors cannot be followed across days.
  `scripts/usage_report.py` prints daily unique visitors and questions from Cloud Logging (30 days).
- OpenTelemetry GenAI conventions are still "Development" status; attribute names are centralised so a spec
  rename is a one-line change.
