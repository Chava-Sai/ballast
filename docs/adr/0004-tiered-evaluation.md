# ADR 0004: Tiered evaluation: a free local verifier on 100%, a quota-aware LLM judge on a sample

- Status: accepted
- Date: 2026-12-10

## Context
LLM-as-judge on every answer would double request volume on a 1K requests/day tier, and judge-based
SLOs can give false precision when the judge itself is miscalibrated.

## Decision
- **Tier 1 (every answer, zero quota):** split the answer into claims; for each claim compute
  cross-encoder support (ms-marco MiniLM, ONNX), lexical support, numeric consistency (every number must
  appear in context) and citation validity. Groundedness = share of supported claims.
- **Tier 2 (sampled, ~35%):** LLM judge via the gateway as *low-priority* traffic; the router only admits it
  when tokens-per-minute headroom > 35% and the daily reserve is intact; it is paused at degradation L2+.
- **Calibration:** Cohen's κ between tier-1 and tier-2 verdicts on the same answers, shown in the UI.
- Abstentions are honest answers (not hallucinations) and feed knowledge-gap detection instead.

## Consequences
- Quality SLOs and canary decisions run on 100% of traffic at no provider cost.
- Known limitation, measured in `docs/benchmarks.md`: non-numeric fabrications are harder for the local
  verifier than numeric ones; the judge sample and κ make that gap visible instead of hidden.
