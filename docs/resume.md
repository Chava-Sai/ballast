# Resume & interview kit

## One-line project title
**Ballast: Self-Healing LLM Reliability Platform** · Python, FastAPI, OpenTelemetry, Qdrant, ONNX, Groq,
Next.js, three.js / React Three Fiber, Playwright, Docker, GitHub Actions
Live demo: https://ballast-llmops.vercel.app · Code: https://github.com/Chava-Sai/ballast

## Resume bullets (every number is reproducible with `make benchmark`, `make eval` or `make eval-live`)

- Built **Ballast**, a production LLMOps platform for a RAG assistant that evaluates every answer and
  fixes itself: SLO burn-rate alerts, Bayesian canary rollouts and circuit breakers **automatically rolled
  back a regressing prompt after 11 requests**, with every decision logged with its evidence.
- Engineered a **quota-aware LLM gateway from scratch** (no proxy library) that reads provider rate-limit
  headers to route before failing: **4× more requests than a standard client on Groq's free tier with 0
  rate-limit errors**, and **1 error instead of 350** when the provider tightens its limits.
- Shipped grounded RAG (hybrid dense + BM25 retrieval, cross-encoder re-ranking) with a **claim-level
  verifier on 100% of traffic at zero model cost**: **97.9% key-fact accuracy** on real models, **96% of
  fabricated numbers caught**, **100% of prompt-injection attacks blocked** with 0% false positives.
- Traced every request with **OpenTelemetry** and used the traces to fix a production-only bottleneck
  (ONNX thread oversubscription on a 1-vCPU container), cutting re-rank latency **2.9×** (1,281 → 441 ms)
  and end-to-end latency **48%**; deployed on Vercel and Cloud Run for **~$0.07/month** with an eval-gated
  CI (86 backend and 47 end-to-end tests).

Optional, depending on the role:
- *(Backend / infra)* Designed a **provenance-aware semantic cache**: answers remember the chunks they
  cite, so a document edit invalidates **4% of cached answers instead of 100%**; exact hits return in
  **~1 ms**, and ungrounded answers are never cached.
- *(Frontend)* Built the product site and control room in **Next.js 16 / React 19**: interactive diagrams
  driven by live trace data, a **3D split-flap board in React Three Fiber**, and an axe-core WCAG 2.1 AA
  audit of every page in CI.

## Portfolio

**Card:** *Ballast: an AI app that fixes itself.* A reliability layer for LLM apps: a quota-aware gateway,
answers fact-checked claim by claim, and a control loop that reroutes, rolls back and repairs on its own.
Live on Groq's free tier for about $0.07 a month.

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
