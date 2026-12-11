# Resume & interview kit

## One-line project title
**Ballast: Self-Healing LLM Reliability Platform** · Python, FastAPI, OpenTelemetry, Qdrant, ONNX, Groq,
Next.js, three.js / React Three Fiber, Playwright, Docker, GitHub Actions
Live demo: https://ballast-llmops.vercel.app · Code: https://github.com/Chava-Sai/ballast

## Resume bullets (pick 3–4; every number is reproducible with `make benchmark` / `make eval`)

- Built a **closed-loop LLMOps control plane** for a RAG assistant that evaluates every answer and acts
  automatically. It runs SLO burn-rate alerting, Bayesian canary analysis and a 4-level degradation ladder,
  and **auto-rolled back a hallucination-prone prompt within ~10 canary samples**, with every action written
  to an auditable decision log.
- Engineered a **quota-aware LLM gateway from scratch** (httpx; no proxy library after LiteLLM's 2026
  PyPI compromises). It parses Groq rate-limit headers to predict capacity before each call, routes by
  query complexity, and fails over through per-provider circuit breakers. Under free-tier limits it
  **served 4× more requests than a naive client with 0 provider 429s (vs 70)**.
- Designed a **provenance-aware, quality-gated semantic cache**. Cached answers track the content hashes
  of the chunks they cite, so a document edit invalidated **4% of cached answers instead of 100%**. Cache
  hits return in **~1.6 ms (≈250× faster)**, and ungrounded answers are never admitted.
- Implemented **tiered, zero-quota evaluation**. A local claim-level groundedness verifier (cross-encoder +
  numeric/entity consistency, ~7 ms/answer) runs on 100% of traffic and catches **96–100% of injected
  fabrications at 0% false positives**. A sampled LLM judge runs only when quota headroom exists, and
  Cohen's κ calibrates the two tiers.
- Instrumented the pipeline with **OpenTelemetry GenAI semantic conventions** (per-stage spans, token and
  cost attributes), Prometheus metrics with a Grafana dashboard, and **shadow billing** against versioned
  price tables (cost per *grounded* answer, per prompt version, per API key).
- Shipped a **CI quality gate**: 86 backend tests plus offline retrieval, answer and red-team suites against a
  committed baseline. Results: hit@3 100%, MRR 0.99, 100% block rate on 15 prompt-injection attacks with
  0% false positives, plus pip-audit and an SBOM. Also includes **indirect prompt-injection quarantine**
  for uploaded documents.
- *(Frontend-leaning roles)* Designed the operator UI as a **live 3D split-flap departure board**: React
  Three Fiber with a custom GLSL flap shader and 350 flap cells (1,050 instanced quads) rendered on demand. Each row is a real
  request; clicking it opens the request's OpenTelemetry trace. An accessible HTML fallback covers phones,
  reduced motion and no-WebGL browsers, and **47 Playwright tests** (including an axe-core WCAG 2.1 AA audit of every
  page) run in a real browser.
- **Verified on real Groq models** (gpt-oss-20b/120b, free tier): 97.9% key-fact accuracy, 97.9%
  grounded, 100% of injection attacks blocked with 0% false positives, p50 496 ms, $0.00012 per answer.
- **Found and fixed a production-only bottleneck from traces:** on the 1-vCPU hosted demo the
  cross-encoder re-rank took 1.3 s per request (0.12 s locally). Diagnosed ONNX Runtime thread
  oversubscription under the container's CPU quota; sizing threads to the cgroup quota, re-ranking
  12 candidates (golden-set quality unchanged) and warming models at startup cut re-ranking **2.9×**
  (1,281 → 441 ms) and end-to-end latency **48%** (1.67 → 0.88 s).
  The first live run exposed what the simulator could not: Groq rejects streaming for Prompt Guard 2 (the
  classifier was silently failing open), real-model typography broke exact-match checks, and Prompt Guard
  over-flagged a benign prompt at 0.9857. I fixed each with tests, including per-model streaming negotiation
  in the gateway and a corroboration policy for classifier verdicts.

## Shorter variant (2 bullets)
- Built Ballast, a self-healing LLM platform: a quota-aware gateway (4× throughput, 0 rate-limit errors
  on Groq's free tier), a provenance-aware semantic cache (≈250× faster hits; edits invalidate 4% instead
  of 100%), and a control loop that auto-rolls back regressing prompts via Bayesian canary analysis.
- Added OpenTelemetry GenAI tracing, shadow billing, SLO burn-rate alerting, tiered evals (local verifier
  on 100% of traffic plus a quota-aware LLM judge) and a CI eval gate (hit@3 100%, 100% injection block rate).

## Talking points for interviews
1. **Why build the gateway yourself?** We needed raw rate-limit headers and per-attempt control.
   Separately, LiteLLM shipped two compromised PyPI releases in 2026. A credential stealer sitting in the
   component that holds every API key is the worst possible blast radius. *(ADR 0002)*
2. **How do you know a prompt change is bad before users complain?** Every answer gets a free tier-1
   groundedness score. The canary arm's pass rate is compared with stable using Beta posteriors, and the
   rollout rolls back when P(canary worse by > 5 pts) ≥ 0.9. *(ADR 0001, `control/canary.py`)*
3. **Isn't the local verifier weaker than an LLM judge?** Yes, and that's measured. It catches appended
   fabrications reliably (96–100%), but subtle in-sentence swaps are harder (12% caught, e.g. "domestic" →
   "international" when both words appear in the evidence). That's exactly why the judge samples
   traffic and κ tracks agreement. *(benchmarks §4, ADR 0004)*
4. **Semantic caching is dangerous. How did you make it safe?** Four layers: quality gate, provenance
   invalidation, verify-before-serve (evidence overlap plus a novel-term guard), and prompt-version keys.
   *(ADR 0005)*
5. **What happens when Groq goes down?** The breaker opens after 3 failures and traffic fails over before
   the first token. The degradation ladder sheds background work, cache-only mode keeps serving verified
   answers, and the availability SLO burn alert fires. Try it in the Chaos panel.
6. **What would you do next?** NLI-based entailment for the verifier, a learned router trained on
   judge-labelled traffic, per-tenant SLOs, and moving span storage to ClickHouse at scale.
