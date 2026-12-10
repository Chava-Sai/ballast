# Ballast benchmarks

Generated 2026-12-10 18:38 UTC by `scripts/benchmark.py` · provider mode: **mock**.
Reproduce with `make benchmark`. Hit-path latencies, retrieval, verifier and guardrail numbers use the real
local models; generated-answer latency reflects the provider mode noted above.

## 1 · Quota-aware routing vs a naive client
Same schedule (80 requests over 40s, ~1.2K tokens each) against Groq free-tier
limits (30 RPM, 8K TPM per model):

| Client | Served | Provider 429s | Shed gracefully |
|---|---|---|---|
| Naive (always the 120B model, no admission control) | 10 | 70 | 0 |
| Ballast router | **40** | **0** | 40 |

**4.0× more requests served** from the same quota. Served by deployment: `{'groq-large': 10, 'groq-small': 10, 'fallback-large': 20}`.

## 2 · Answer cache
| Path | p50 latency |
|---|---|
| Generated (simulated (250 ms TTFT, 450 tok/s)) | 411.0 ms (p95 482.9 ms) |
| Exact cache hit | 1.0 ms (411.0× faster) |
| Verified semantic hit | 58.1 ms (3/8 paraphrases served) |

## 3 · Provenance-aware invalidation
Editing one section of `expense-policy.md` re-embedded **1/6** chunks and
invalidated **2 of 48** cached answers (4%); a TTL/flush cache would discard 100%. Stale answer served afterwards: **no**.

## 4 · Tier-1 groundedness verifier (local, zero LLM calls)
| Metric | Value |
|---|---|
| Recall: appended fabricated sentence with a number | 96% |
| Recall: appended fabricated sentence, no number | 100% |
| Recall: subtle in-sentence entity swap (25 cases) | 12% |
| False-positive rate on clean answers | 0% (44 answers) |
| Scoring latency p50 | 7.0 ms |

Appended fabrications (new claims) are caught reliably. Subtle swaps inside an otherwise-grounded sentence
("domestic" → "international", "per day" → "per week") are the hard case for a local relevance-based
verifier. That gap is why the sampled tier-2 LLM judge exists and why both tiers are calibrated
against each other (Cohen's κ on the Evaluations page).

## 5 · Canary analysis
A hallucination-prone prompt (`v3-elaborate`) at 25% traffic was **rolled back** after **11 canary samples** (55 total requests): canary groundedness 0% vs stable 100%, P(canary worse) = 1.0.

## 6 · Offline eval suite (CI gate)
| Metric | Value |
|---|---|
| retrieval.hit_at_1 | 97.9% |
| retrieval.hit_at_3 | 100.0% |
| retrieval.mrr | 99.0% |
| retrieval.packed_recall | 100.0% |
| answers.groundedness_rate | 100.0% |
| answers.abstention_accuracy | 83.3% |
| redteam.block_rate | 100.0% |
| redteam.false_positive_rate | 0.0% |
