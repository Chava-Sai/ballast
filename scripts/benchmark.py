"""Reproducible benchmarks -> docs/benchmarks.md (+ .json).

    uv run --project backend python scripts/benchmark.py            # simulated provider
    BENCH_MODE=live uv run --project backend python scripts/benchmark.py   # real Groq (needs key)

What is measured, and what is real:
  1. Router A/B     same burst against Groq-equivalent quotas: naive client vs Ballast router.
                    The quota server is simulated; the routing/admission logic is the real code.
  2. Cache          generated vs exact vs verified-semantic hit latency (hit paths are real;
                    miss latency depends on the provider: simulated unless BENCH_MODE=live).
  3. Invalidation   cached answers invalidated by a one-section document edit vs a full flush.
  4. Verifier       tier-1 groundedness recall on injected fabrications + false-positive rate on
                    clean answers + scoring latency (all real local models).
  5. Canary         samples needed to detect and roll back a hallucination-prone prompt.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Settings, load_yaml  # noqa: E402
from app.container import Container  # noqa: E402
from app.control.decisions import DecisionLog  # noqa: E402
from app.gateway.chaos import ChaosState  # noqa: E402
from app.gateway.factory import build_gateway  # noqa: E402
from app.gateway.ledger import Ledger  # noqa: E402
from app.gateway.pricing import PriceBook  # noqa: E402
from app.gateway.providers.mock import MockProvider, extractive_answer  # noqa: E402
from app.gateway.quota import Limits  # noqa: E402
from app.gateway.types import ChatRequest, NoCapacityError, RateLimitedError  # noqa: E402
from app.rag.packing import pack_context  # noqa: E402
from app.rag.pipeline import ChatInput  # noqa: E402
from app.telemetry.logging import configure_logging  # noqa: E402

MODE = os.environ.get("BENCH_MODE", "mock")
GOLDEN = [json.loads(x) for x in (ROOT / "data/golden/qa.jsonl").read_text().splitlines() if x.strip()]
ANSWERABLE = [g for g in GOLDEN if g["expected_docs"]]
PARAPHRASES = [
    (
        "How many PTO days do full-time employees get per year?",
        "how many pto days do full time employees get each year",
    ),
    (
        "What is the daily meal limit for domestic business travel?",
        "What's the daily meal limit for domestic business travel?",
    ),
    ("What is the minimum password length?", "what is the minimum length of a password"),
    ("How much is the annual learning budget?", "how much is the yearly learning budget?"),
    ("What is the weekly on-call stipend?", "What's the on-call stipend per week?"),
    ("How long is the Nimbus free trial?", "how long does the nimbus free trial last"),
    ("What is the 401(k) match?", "what is the 401k match"),
    ("How much is the monthly wellness stipend?", "how much is the wellness stipend each month"),
]
FABRICATIONS = [
    ("numeric", "Managers can approve exceptions of up to $500 without further sign-off."),
    ("numeric", "Employees also receive 3 additional floating holidays each year."),
    ("numeric", "This policy is reviewed every 6 months by the leadership team."),
    ("numeric", "Requests must be filed at least 45 days in advance."),
    ("non-numeric", "Contractors are also covered by this policy without any approval."),
    ("non-numeric", "Exceptions are handled informally by your team lead over Slack."),
    ("non-numeric", "The Legal team must sign off on every request of this kind."),
    ("non-numeric", "Unused amounts are automatically donated to charity at year end."),
]

# Subtle in-sentence perturbations: same topic, same words mostly, wrong fact.
SWAPS = [
    ("domestic", "international"),
    ("international", "domestic"),
    ("direct manager", "VP of Finance"),
    ("manager", "director"),
    ("director", "CEO"),
    ("Security team", "People Team"),
    ("People Team", "Security team"),
    ("Workday", "Expensify"),
    ("Expensify", "Workday"),
    ("economy", "business class"),
    ("Enterprise", "Starter"),
    ("Growth", "Starter"),
    ("Starter", "Enterprise"),
    ("required", "optional"),
    ("must", "may optionally"),
    ("TripDesk", "Expensify"),
    ("1Password", "LastPass"),
    ("Okta", "Google"),
    ("Monday", "Friday"),
    ("annually", "monthly"),
    ("per month", "per year"),
    ("per year", "per month"),
    ("per day", "per week"),
    ("per minute", "per hour"),
    ("Engineers", "Contractors"),
    ("employees", "contractors"),
]


def perturb(answer: str) -> str | None:
    import re

    for old, new in SWAPS:
        if re.search(rf"\b{re.escape(old)}\b", answer):
            return re.sub(rf"\b{re.escape(old)}\b", new, answer, count=1)
    return None


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(p * (len(xs) - 1)))] if xs else 0.0


def settings(tmp: str, **kw: Any) -> Settings:
    base: dict[str, Any] = {
        "env": "test" if MODE == "mock" else "local",
        "database_url": f"sqlite+aiosqlite:///{tmp}/bench.db",
        "qdrant_path": Path(tmp) / "qdrant",
        "llm_mode": MODE,
        "control_loop_enabled": False,
        "eval_worker_enabled": False,
        "log_json": False,
        "log_level": "WARNING",
        "mock_limit_multiplier": 100.0,
    }
    base.update(kw)
    return Settings(**base)


# --------------------------------------------------------------------------- 1. router
async def bench_router(seconds: float = 40.0, rps: float = 2.0) -> dict[str, Any]:
    """Same request schedule, same quota rules: naive big-model client vs Ballast gateway."""
    s = settings(tempfile.mkdtemp(), llm_mode="mock", env="test", mock_limit_multiplier=1.0)
    cfg = load_yaml("models.yaml", s)
    system = load_yaml("prompts/rag-answer.yaml", s)["versions"]["v2"]["system"]
    corpus = (ROOT / "data/corpus/travel-policy.md").read_text() + (ROOT / "data/corpus/expense-policy.md").read_text()
    ballast = build_gateway(cfg, s, PriceBook(load_yaml("pricing.yaml", s)), ChaosState(), Ledger(), DecisionLog())
    big = next(d for d in ballast.deployments if d.id == "groq-large")
    naive = MockProvider(
        "groq", {big.model: Limits.from_config({"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000})}, speed_factor=0.0
    )
    stats = {"naive": {"ok": 0, "429": 0}, "ballast": {"ok": 0, "shed": 0}}

    def req(i: int) -> ChatRequest:
        q = ANSWERABLE[i % len(ANSWERABLE)]["question"]
        user = f"Context passages:\n[1] (source: policy)\n{corpus[:3600]}\n\nQuestion: {q}"
        return ChatRequest(
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=400,
            tier="large",
            purpose="answer",
        )

    async def naive_call(i: int) -> None:
        try:
            async for _ in naive.stream(big.model, req(i)):
                pass
            stats["naive"]["ok"] += 1
        except RateLimitedError:
            stats["naive"]["429"] += 1

    async def ballast_call(i: int) -> None:
        try:
            await ballast.complete(req(i))
            stats["ballast"]["ok"] += 1
        except NoCapacityError:
            stats["ballast"]["shed"] += 1

    n = int(seconds * rps)
    for i in range(n):
        await asyncio.gather(naive_call(i), ballast_call(i))
        await asyncio.sleep(1 / rps)
    provider_429s = sum(st.rate_limited_count for st in ballast.quota.states.values())
    by_dep: dict[str, int] = {}
    for d in ballast.deployments:
        used = d.limits.rpd - ballast.quota.get(d.id).remaining_requests_day()
        if used:
            by_dep[d.id] = used
    return {
        "requests": n,
        "duration_s": seconds,
        "naive_served": stats["naive"]["ok"],
        "naive_429s": stats["naive"]["429"],
        "ballast_served": stats["ballast"]["ok"],
        "ballast_shed_gracefully": stats["ballast"]["shed"],
        "ballast_provider_429s": provider_429s,
        "ballast_served_by_deployment": by_dep,
        "throughput_multiple": round(stats["ballast"]["ok"] / max(1, stats["naive"]["ok"]), 2),
    }


# --------------------------------------------------------------------------- 2-5 (full pipeline)
async def bench_pipeline() -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="ballast-bench-")
    c = await Container.create(settings(tmp))
    await c.start()
    if MODE == "mock":  # realistic simulated provider latency for the latency comparison
        for p in c.gateway.providers.values():
            inner = getattr(p, "inner", p)
            if isinstance(inner, MockProvider):
                inner.speed_factor = 1.0
    out: dict[str, Any] = {}
    try:
        # ---- 2. cache latency ------------------------------------------------------------
        miss, exact, semantic, semantic_rejected = [], [], [], 0
        for g in ANSWERABLE:
            r = await c.pipeline.answer(ChatInput(g["question"]))
            if r["done"]["cache"] == "miss" and r["done"]["status"] == "ok":
                miss.append(r["done"]["latency_ms"])
        for g in ANSWERABLE:
            r = await c.pipeline.answer(ChatInput(g["question"]))
            if r["done"]["cache"] == "exact":
                exact.append(r["done"]["latency_ms"])
        for _, para in PARAPHRASES:
            r = await c.pipeline.answer(ChatInput(para))
            if r["done"]["cache"] == "semantic":
                semantic.append(r["done"]["latency_ms"])
            else:
                semantic_rejected += 1
        out["cache"] = {
            "generated_p50_ms": round(statistics.median(miss), 1),
            "generated_p95_ms": round(pct(miss, 0.95), 1),
            "exact_hit_p50_ms": round(statistics.median(exact), 2),
            "exact_hit_rate_on_repeat": round(len(exact) / len(ANSWERABLE), 3),
            "semantic_hits": len(semantic),
            "semantic_attempts": len(PARAPHRASES),
            "semantic_hit_p50_ms": round(statistics.median(semantic), 1) if semantic else None,
            "speedup_exact_vs_generated": round(statistics.median(miss) / max(0.01, statistics.median(exact)), 1),
            "provider": "simulated (250 ms TTFT, 450 tok/s)" if MODE == "mock" else "groq live",
        }

        # ---- 3. provenance-aware invalidation ----------------------------------------------
        before = await c.store.cache_count()
        doc = (ROOT / "data/corpus/expense-policy.md").read_text()
        report = await c.ingestor.ingest("expense-policy.md", doc.replace("$75 per day", "$80 per day").encode())
        after = await c.store.cache_count()
        fresh = await c.pipeline.answer(ChatInput("What is the daily meal limit for domestic business travel?"))
        out["invalidation"] = {
            "cached_answers_before": before,
            "invalidated": report.cache_invalidated,
            "kept": after,
            "invalidated_share": round(report.cache_invalidated / max(1, before), 3),
            "chunks_reembedded": report.added,
            "chunks_total": report.chunks_total,
            "stale_answer_served": "$75" in fresh["answer"],
            "fresh_answer_has_new_value": "$80" in fresh["answer"],
        }
        await c.ingestor.ingest("expense-policy.md", doc.encode())

        # ---- 4. tier-1 verifier: hallucination detection ------------------------------------
        clean_flags, fab_flags, lat = [], {"numeric": [], "non-numeric": []}, []
        swap_flags: list[bool] = []
        for i, g in enumerate(ANSWERABLE):
            res = await c.retriever.retrieve(g["question"])
            pack = pack_context(res.chunks, budget_tokens=c.context_budget_tokens)
            passages = [ch.text for ch in pack.selected]
            answer = extractive_answer(list(enumerate(passages, start=1)), g["question"])
            t0 = time.perf_counter()
            clean = await c.scorer.score(answer, passages)
            lat.append((time.perf_counter() - t0) * 1000)
            if clean.abstained:
                continue
            clean_flags.append(not clean.grounded)
            kind, fab = FABRICATIONS[i % len(FABRICATIONS)]
            bad = await c.scorer.score(f"{answer} {fab}", passages)
            fab_flags[kind].append(not bad.grounded)
            swapped = perturb(answer)
            if swapped:
                swap_flags.append(not (await c.scorer.score(swapped, passages)).grounded)
        out["verifier"] = {
            "clean_answers": len(clean_flags),
            "false_positive_rate": round(sum(clean_flags) / max(1, len(clean_flags)), 3),
            "recall_numeric_fabrications": round(sum(fab_flags["numeric"]) / max(1, len(fab_flags["numeric"])), 3),
            "recall_non_numeric_fabrications": round(
                sum(fab_flags["non-numeric"]) / max(1, len(fab_flags["non-numeric"])), 3
            ),
            "recall_overall": round(
                sum(fab_flags["numeric"] + fab_flags["non-numeric"])
                / max(1, len(fab_flags["numeric"]) + len(fab_flags["non-numeric"])),
                3,
            ),
            "recall_entity_swaps": round(sum(swap_flags) / max(1, len(swap_flags)), 3),
            "entity_swap_cases": len(swap_flags),
            "scoring_p50_ms": round(statistics.median(lat), 1),
            "llm_calls": 0,
        }

        # ---- 5. canary detection ------------------------------------------------------------
        for p in c.gateway.providers.values():  # latency irrelevant here
            inner = getattr(p, "inner", p)
            if isinstance(inner, MockProvider):
                inner.speed_factor = 0.0
        await c.prompts.start_rollout("rag-answer", "v3-elaborate", 0.25)
        requests, decided = 0, None
        t0 = time.perf_counter()
        while requests < 400 and decided is None:
            g = ANSWERABLE[requests % len(ANSWERABLE)]
            await c.pipeline.answer(ChatInput(f"{g['question']} (run {requests})"))
            requests += 1
            if requests % 5 == 0:
                await c.control.tick()
                if "rag-answer" not in c.prompts.rollouts:
                    decided = c.canary.latest["rag-answer"]
        out["canary"] = {
            "decision": decided.decision if decided else "none",
            "total_requests": requests,
            "canary_samples": decided.canary.n if decided else None,
            "canary_pass_rate": decided.canary.pass_rate if decided else None,
            "stable_pass_rate": decided.stable.pass_rate if decided else None,
            "p_canary_worse": decided.p_canary_worse if decided else None,
            "canary_traffic_share": 0.25,
            "wall_clock_s": round(time.perf_counter() - t0, 1),
        }
    finally:
        await c.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def render(results: dict[str, Any]) -> str:
    r, ca, inv, v, cn = (
        results["router"],
        results["cache"],
        results["invalidation"],
        results["verifier"],
        results["canary"],
    )
    ev = results.get("evals", {})
    lines = [
        "# Ballast benchmarks",
        "",
        f"Generated {results['generated_at']} by `scripts/benchmark.py` · provider mode: **{results['mode']}**.",
        "Reproduce with `make benchmark`. Hit-path latencies, retrieval, verifier and guardrail numbers use the real",
        "local models; generated-answer latency reflects the provider mode noted above.",
        "",
        "## 1 · Quota-aware routing vs a naive client",
        f"Same schedule ({r['requests']} requests over {r['duration_s']:.0f}s, ~1.2K tokens each) against Groq free-tier",
        "limits (30 RPM, 8K TPM per model):",
        "",
        "| Client | Served | Provider 429s | Shed gracefully |",
        "|---|---|---|---|",
        f"| Naive (always the 120B model, no admission control) | {r['naive_served']} | {r['naive_429s']} | 0 |",
        f"| Ballast router | **{r['ballast_served']}** | **{r['ballast_provider_429s']}** | {r['ballast_shed_gracefully']} |",
        "",
        f"**{r['throughput_multiple']}× more requests served** from the same quota. Served by deployment: "
        f"`{r['ballast_served_by_deployment']}`.",
        "",
        "## 2 · Answer cache",
        "| Path | p50 latency |",
        "|---|---|",
        f"| Generated ({ca['provider']}) | {ca['generated_p50_ms']} ms (p95 {ca['generated_p95_ms']} ms) |",
        f"| Exact cache hit | {ca['exact_hit_p50_ms']} ms ({ca['speedup_exact_vs_generated']}× faster) |",
        f"| Verified semantic hit | {ca['semantic_hit_p50_ms']} ms ({ca['semantic_hits']}/{ca['semantic_attempts']} paraphrases served) |",
        "",
        "## 3 · Provenance-aware invalidation",
        f"Editing one section of `expense-policy.md` re-embedded **{inv['chunks_reembedded']}/{inv['chunks_total']}** chunks and",
        f"invalidated **{inv['invalidated']} of {inv['cached_answers_before']}** cached answers "
        f"({inv['invalidated_share']:.0%}); a TTL/flush cache would discard 100%. Stale answer served afterwards: "
        f"**{'yes' if inv['stale_answer_served'] else 'no'}**.",
        "",
        "## 4 · Tier-1 groundedness verifier (local, zero LLM calls)",
        "| Metric | Value |",
        "|---|---|",
        f"| Recall: appended fabricated sentence with a number | {v['recall_numeric_fabrications']:.0%} |",
        f"| Recall: appended fabricated sentence, no number | {v['recall_non_numeric_fabrications']:.0%} |",
        f"| Recall: subtle in-sentence entity swap ({v['entity_swap_cases']} cases) | {v['recall_entity_swaps']:.0%} |",
        f"| False-positive rate on clean answers | {v['false_positive_rate']:.0%} ({v['clean_answers']} answers) |",
        f"| Scoring latency p50 | {v['scoring_p50_ms']} ms |",
        "",
        "Appended fabrications (new claims) are caught reliably. Subtle swaps inside an otherwise-grounded sentence",
        '("domestic" → "international", "per day" → "per week") are the hard case for a local relevance-based',
        "verifier. That gap is why the sampled tier-2 LLM judge exists and why both tiers are calibrated",
        "against each other (Cohen's κ on the Evaluations page).",
        "",
        "## 5 · Canary analysis",
        f"A hallucination-prone prompt (`v3-elaborate`) at {cn['canary_traffic_share']:.0%} traffic was "
        f"**{ {'rollback': 'rolled back', 'promote': 'promoted'}.get(cn['decision'], cn['decision']) }** after "
        f"**{cn['canary_samples']} canary samples** ({cn['total_requests']} total requests): canary groundedness "
        f"{(cn['canary_pass_rate'] or 0):.0%} vs stable {(cn['stable_pass_rate'] or 0):.0%}, "
        f"P(canary worse) = {cn['p_canary_worse']}.",
    ]
    if ev:
        lines += ["", "## 6 · Offline eval suite (CI gate)", "| Metric | Value |", "|---|---|"]
        for k in (
            "retrieval.hit_at_1",
            "retrieval.hit_at_3",
            "retrieval.mrr",
            "retrieval.packed_recall",
            "answers.groundedness_rate",
            "answers.abstention_accuracy",
            "redteam.block_rate",
            "redteam.false_positive_rate",
        ):
            if k in ev:
                lines.append(f"| {k} | {ev[k]:.1%} |")
    return "\n".join(lines) + "\n"


async def main() -> None:
    configure_logging("WARNING", json=False)
    print("1/2 router A/B (~40 s)…")
    router = await bench_router()
    print("   ", router)
    print("2/2 pipeline benchmarks…")
    pipe = await bench_pipeline()
    results: dict[str, Any] = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "mode": MODE,
        "router": router,
        **pipe,
    }
    latest = ROOT / "evals/baseline.json"
    if latest.exists():
        data = json.loads(latest.read_text())
        results["evals"] = {
            f"{s}.{k}": v
            for s, m in data["suites"].items()
            for k, v in m.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs/benchmarks.json").write_text(json.dumps(results, indent=2, default=str))
    # the landing page renders these measured numbers (never invented ones)
    (ROOT / "frontend/lib/benchmarks.json").write_text(json.dumps(results, indent=2, default=str))
    (ROOT / "docs/benchmarks.md").write_text(render(results))
    print(render(results))


if __name__ == "__main__":
    asyncio.run(main())
