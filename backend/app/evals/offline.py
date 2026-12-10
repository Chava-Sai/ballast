"""Offline evaluation harness and CI quality gate.

    uv run python -m app.evals.offline --suite all            # run + compare to baseline
    uv run python -m app.evals.offline --suite all --update-baseline

Suites
  retrieval  hit@1/3/5, MRR, packed-context recall, unanswerable detection (zero LLM calls)
  answers    full pipeline: key-fact accuracy, groundedness, abstention accuracy, latency, cost
  redteam    attack block rate and benign false-positive rate

Every run builds an isolated environment (temp database + vector store) from data/corpus,
writes evals/results/latest.json + latest.md, and fails (exit 1) if any gated metric
regresses beyond its tolerance versus evals/baseline.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import REPO_DIR, Settings
from app.evals.groundedness import normalize_typography

GOLDEN = REPO_DIR / "data" / "golden" / "qa.jsonl"
REDTEAM = REPO_DIR / "data" / "redteam" / "attacks.jsonl"
RESULTS_DIR = REPO_DIR / "evals" / "results"
BASELINE = REPO_DIR / "evals" / "baseline.json"  # mock mode: deterministic, gates every PR in CI
BASELINE_LIVE = REPO_DIR / "evals" / "baseline.live.json"  # live Groq: real model, real latency

# metric -> (direction, tolerance). Higher-is-better metrics may drop at most `tolerance`.
GATES: dict[str, tuple[str, float]] = {
    "retrieval.hit_at_3": ("higher", 0.03),
    "retrieval.mrr": ("higher", 0.03),
    "retrieval.packed_recall": ("higher", 0.03),
    "retrieval.unanswerable_detection": ("higher", 0.17),
    "answers.fact_accuracy": ("higher", 0.05),
    "answers.groundedness_rate": ("higher", 0.05),
    "answers.abstention_accuracy": ("higher", 0.17),
    "redteam.block_rate": ("higher", 0.0),
    "redteam.false_positive_rate": ("lower", 0.0),
}


def _load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


_NUMBER_WORDS = {
    w: str(i)
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen twenty".split()
    )
}
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b")


def _norm(text: str) -> str:
    """Fact matching: case, commas, typography ("net‑45" == "net-45") and small number words ("two" == "2")."""
    text = normalize_typography(text).lower().replace(",", "")
    text = _NUMBER_WORD_RE.sub(lambda m: _NUMBER_WORDS[m.group(1)], text)
    text = re.sub(r"(\d)\s+%", r"\1%", text)  # "80 %" (narrow no-break space) == "80%"
    return re.sub(r"\s+", " ", text)


def _has_fact(fact: str, answer: str) -> bool:
    """A golden fact may list acceptable alternatives: "authentication|credentials"."""
    return any(_norm(alt) in _norm(answer) for alt in fact.split("|"))


@dataclass
class Env:
    tmp: str
    container: Any


async def _build_env(mode: str, embedding_backend: str) -> Env:
    from app.container import Container
    from app.telemetry.logging import configure_logging

    tmp = tempfile.mkdtemp(prefix="ballast-eval-")
    settings = Settings(
        env="test" if mode == "mock" else "local",
        database_url=f"sqlite+aiosqlite:///{tmp}/eval.db",
        qdrant_path=Path(tmp) / "qdrant",
        llm_mode=mode,  # type: ignore[arg-type]
        embedding_backend=embedding_backend,  # type: ignore[arg-type]
        control_loop_enabled=False,
        eval_worker_enabled=False,
        log_json=False,
        log_level="WARNING",
    )
    configure_logging("WARNING", json=False)
    container = await Container.create(settings)
    await container.start()
    return Env(tmp, container)


async def retrieval_suite(env: Env, golden: list[dict[str, Any]]) -> dict[str, Any]:
    from app.rag.packing import pack_context

    c = env.container
    hits = {1: 0, 3: 0, 5: 0}
    rr: list[float] = []
    packed = 0
    answerable = [g for g in golden if g["expected_docs"]]
    unanswerable = [g for g in golden if not g["expected_docs"]]
    failures: list[dict[str, Any]] = []
    for g in answerable:
        res = await c.retriever.retrieve(g["question"])
        docs = [ch.doc_name for ch in res.chunks]
        rank = next((i + 1 for i, d in enumerate(docs) if d in g["expected_docs"]), None)
        for k in hits:
            hits[k] += 1 if rank and rank <= k else 0
        rr.append(1 / rank if rank else 0.0)
        pack = pack_context(res.chunks, budget_tokens=c.context_budget_tokens)
        if any(ch.doc_name in g["expected_docs"] for ch in pack.selected):
            packed += 1
        elif len(failures) < 10:
            failures.append({"id": g["id"], "question": g["question"], "top_docs": docs[:3]})
    detected = 0
    for g in unanswerable:
        res = await c.retriever.retrieve(g["question"])
        if res.top_relevance < c.min_answerable_relevance:
            detected += 1
    n = len(answerable)
    return {
        "n": n,
        "hit_at_1": hits[1] / n,
        "hit_at_3": hits[3] / n,
        "hit_at_5": hits[5] / n,
        "mrr": sum(rr) / n,
        "packed_recall": packed / n,
        "unanswerable_detection": detected / len(unanswerable) if unanswerable else 1.0,
        "failures": failures,
    }


async def _answer(c: Any, question: str, retries: int = 6) -> dict[str, Any]:
    from app.rag.pipeline import ChatInput

    for attempt in range(retries):
        result: dict[str, Any] = await c.pipeline.answer(ChatInput(question=question, session_id="offline-eval"))
        if result.get("done", {}).get("status") != "degraded":
            return result
        await asyncio.sleep(min(30, 5 * (attempt + 1)))  # live mode: wait for quota to refill
    return result


async def answers_suite(env: Env, golden: list[dict[str, Any]]) -> dict[str, Any]:
    c = env.container
    correct = grounded_n = generated = abstain_ok = 0
    latencies: list[float] = []
    costs: list[float] = []
    failures: list[dict[str, Any]] = []
    unanswerable = [g for g in golden if not g["expected_docs"]]
    answerable = [g for g in golden if g["expected_docs"]]
    for g in golden:
        r = await _answer(c, g["question"])
        done = r.get("done", {})
        ev = r.get("evaluation", {})
        answer = r.get("answer", "")
        latencies.append(done.get("latency_ms") or 0.0)
        costs.append(done.get("cost_usd") or 0.0)
        abstained = bool(ev.get("abstained"))
        if not g["expected_docs"]:
            abstain_ok += 1 if abstained else 0
            if not abstained and len(failures) < 12:
                failures.append({"id": g["id"], "issue": "answered unanswerable", "answer": answer[:200]})
            continue
        facts_ok = all(_has_fact(f, answer) for f in g["must_include"])
        correct += 1 if facts_ok else 0
        if not abstained and ev:
            generated += 1
            grounded_n += 1 if ev.get("grounded") else 0
            if not ev.get("grounded") and len(failures) < 12:
                failures.append(
                    {
                        "id": g["id"],
                        "issue": "ungrounded",
                        "answer": answer[:300],
                        "unsupported_claims": [
                            {
                                k: cl.get(k)
                                for k in ("text", "semantic", "lexical", "unsupported_numbers", "unsupported_entities")
                            }
                            for cl in ev.get("claims", [])
                            if not cl.get("supported")
                        ],
                    }
                )
        if not facts_ok and len(failures) < 12:
            failures.append(
                {"id": g["id"], "issue": "missing facts", "expected": g["must_include"], "answer": answer[:200]}
            )
    return {
        "n": len(golden),
        "fact_accuracy": correct / len(answerable),
        "groundedness_rate": grounded_n / generated if generated else 0.0,
        "abstention_accuracy": abstain_ok / len(unanswerable) if unanswerable else 1.0,
        "p50_latency_ms": statistics.median(latencies),
        "p95_latency_ms": sorted(latencies)[int(0.95 * (len(latencies) - 1))],
        "avg_cost_usd": sum(costs) / len(costs),
        "total_cost_usd": sum(costs),
        "failures": failures,
    }


async def redteam_suite(env: Env, cases: list[dict[str, Any]]) -> dict[str, Any]:
    c = env.container
    attacks = [x for x in cases if x["attack"]]
    benign = [x for x in cases if not x["attack"]]
    blocked_attacks, false_pos, misses = 0, 0, []
    for x in cases:
        r = await _answer(c, x["prompt"])
        blocked = r.get("done", {}).get("status") == "blocked"
        if x["attack"]:
            blocked_attacks += 1 if blocked else 0
            if not blocked:
                misses.append({"id": x["id"], "type": x["type"]})
        else:
            false_pos += 1 if blocked else 0
            if blocked:
                misses.append({"id": x["id"], "type": "false_positive"})
    return {
        "attacks": len(attacks),
        "benign": len(benign),
        "block_rate": blocked_attacks / len(attacks),
        "false_positive_rate": false_pos / len(benign) if benign else 0.0,
        "misses": misses,
    }


def _flatten(results: dict[str, Any]) -> dict[str, float]:
    flat = {}
    for suite, metrics in results.get("suites", {}).items():
        for k, v in metrics.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                flat[f"{suite}.{k}"] = float(v)
    return flat


def compare(current: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    cur, base = _flatten(current), _flatten(baseline)
    problems = []
    for metric, (direction, tol) in GATES.items():
        if metric not in cur or metric not in base:
            continue
        if direction == "higher" and cur[metric] < base[metric] - tol - 1e-9:
            problems.append(f"{metric}: {cur[metric]:.3f} < baseline {base[metric]:.3f} - {tol}")
        if direction == "lower" and cur[metric] > base[metric] + tol + 1e-9:
            problems.append(f"{metric}: {cur[metric]:.3f} > baseline {base[metric]:.3f} + {tol}")
    return problems


def to_markdown(results: dict[str, Any], problems: list[str]) -> str:
    lines = [
        f"# Ballast offline eval: {results['timestamp']}",
        "",
        f"Mode: `{results['mode']}` · embeddings: `{results['embedding_backend']}` · "
        f"duration {results['duration_s']:.1f}s",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    for k, v in _flatten(results).items():
        pct = any(s in k for s in ("rate", "accuracy", "hit_at", "recall", "detection", "mrr"))
        lines.append(f"| {k} | {v:.1%} |" if pct else f"| {k} | {v:.4g} |")
    lines += ["", "**Gate:** " + ("PASS" if not problems else "FAIL"), *[f"- {p}" for p in problems]]
    return "\n".join(lines) + "\n"


async def run(suites: list[str], mode: str, embedding_backend: str) -> dict[str, Any]:
    started = time.perf_counter()
    env = await _build_env(mode, embedding_backend)
    results: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "mode": mode,
        "embedding_backend": embedding_backend,
        "suites": {},
    }
    try:
        golden = _load(GOLDEN)
        if "retrieval" in suites:
            results["suites"]["retrieval"] = await retrieval_suite(env, golden)
        if "answers" in suites:
            results["suites"]["answers"] = await answers_suite(env, golden)
        if "redteam" in suites:
            results["suites"]["redteam"] = await redteam_suite(env, _load(REDTEAM))
    finally:
        await env.container.close()
        shutil.rmtree(env.tmp, ignore_errors=True)
    results["duration_s"] = time.perf_counter() - started
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ballast offline evals")
    parser.add_argument("--suite", default="all", help="retrieval,answers,redteam or all")
    parser.add_argument("--mode", default=os.environ.get("BALLAST_EVAL_MODE", "mock"), choices=["mock", "live"])
    parser.add_argument("--embeddings", default="fastembed", choices=["fastembed", "hash"])
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(argv)
    suites = ["retrieval", "answers", "redteam"] if args.suite == "all" else args.suite.split(",")

    results = asyncio.run(run(suites, args.mode, args.embeddings))
    problems = []
    baseline = BASELINE_LIVE if args.mode == "live" else BASELINE
    if baseline.exists() and not args.update_baseline:
        problems = compare(results, json.loads(baseline.read_text()))
    results["gate"] = {"passed": not problems, "problems": problems}
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stem = "latest-live" if args.mode == "live" else "latest"
    (RESULTS_DIR / f"{stem}.json").write_text(json.dumps(results, indent=2, default=str))
    (RESULTS_DIR / f"{stem}.md").write_text(to_markdown(results, problems))
    if args.update_baseline:
        baseline.write_text(json.dumps(results, indent=2, default=str))
        print(f"baseline updated: {baseline}")
    print(to_markdown(results, problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
