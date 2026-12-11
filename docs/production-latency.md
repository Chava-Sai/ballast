# Finding a production bottleneck with tracing

The hosted demo runs on one Cloud Run instance with **1 vCPU**. After deploying, the request-flow
diagram on the home page (built from each request's OpenTelemetry spans) showed one stage dwarfing
the rest: `retrieval.rerank`, the cross-encoder that re-orders retrieved passages, took longer than
the model call.

## Diagnosis

Profiling the same stage locally (a harness over 24 golden questions, the real corpus and
the real candidates) showed the work itself is small:

| Local, one ONNX thread | p50 | hit@3 | MRR |
|---|---|---|---|
| 20 candidates, batch 32 (production config) | 119 ms | 1.000 | 0.979 |
| 20 candidates, batch 4 | 96 ms | 1.000 | 0.979 |
| 12 candidates, batch 4 | 60 ms | 1.000 | 0.979 |

Query–passage pairs are short (median 65 tokens, max 124), so 20 of them are a few hundred
milliseconds of CPU at most. Production took about ten times longer. The cause was overhead, not
compute: ONNX Runtime sizes its thread pool from the host's CPU count, and on a 1-vCPU quota those
threads spin against a single CPU and get throttled. The re-ranker also loaded lazily, so the
first question after every deploy or cold start paid for the model load.

## Fix (commit `c71f036`)

- ONNX threads default to the container's cgroup CPU quota (`available_cpus()`), overridable with
  `BALLAST_ONNX_THREADS`; the Cloud Run deploy pins it to 1 to match `--cpu 1`. `/readyz` reports it.
- Re-rank 12 candidates instead of 20, in batches of 4 (less padding). On the full golden set every
  retrieval, answer and red-team metric is unchanged (hit@3 100%, MRR 0.990, eval gate PASS).
- Warm every model at startup.
- The rerank span now records the model, candidate count and thread count.

## Result on the live demo

Six real questions on the live API before and after, same instance size (medians of the five warm
requests; the first request is listed separately):

| Live, 1 vCPU | Before | After | Change |
|---|---|---|---|
| Re-rank stage | 1,281 ms | 441 ms | **2.9× faster** |
| Whole request (guard, retrieval, generation, verification) | 1.67 s | 0.88 s | **−48%** |
| First request after a deploy | 4.06 s | 1.10 s | **−73%** |

Re-ranking is still slower than on a laptop (one shared vCPU against a desktop core), but it no
longer dominates the request. The answer verifier uses the same cross-encoder and benefits from the
same thread setting.
