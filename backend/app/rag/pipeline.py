"""The grounded-answer pipeline: one traced request from question to evaluated answer.

    guardrail.input ─┬─ cache.exact ─ retrieval (hybrid+rerank) ─ cache.semantic(verified)
                     └─ prompt-guard classifier (concurrent)
    ─ confidence gate ─ context.pack ─ prompt.resolve(canary split) ─ complexity ─ gateway.route
    ─ chat <model> (streamed) ─ guardrail.output ─ eval.groundedness ─ cache.admit ─ judge queue

The pipeline runs as its own task and streams events through a queue, so a client
disconnect never loses the trace, the evaluation, or the cache write.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from opentelemetry.trace import Status, StatusCode

from app.db.models import EvalResult, Trace
from app.db.session import session_scope
from app.evals.groundedness import GroundednessReport, normalize_citations
from app.evals.worker import JudgeJob
from app.gateway.complexity import score_complexity
from app.gateway.tokens import count_message_tokens
from app.gateway.types import ChatRequest, GatewayResult, NoCapacityError, ProviderError
from app.guardrails.policy import BLOCK_MESSAGE, check_input, check_output, classifier_decision, classify_injection
from app.rag.packing import pack_context, render_passages
from app.rag.retriever import RetrievalResult
from app.telemetry import metrics
from app.telemetry.content import capture, fingerprint
from app.telemetry.logging import get_logger
from app.telemetry.tracing import get_tracer, mark_error, trace_id_of

if TYPE_CHECKING:
    from app.container import Container

log = get_logger(__name__)

PROMPT_NAME = "rag-answer"
# Shown when retrieval finds nothing relevant (off-topic questions like the weather): the LLM is
# skipped, so the reply says what Ballast covers and offers a question that works.
ABSTAIN_TEXT = (
    "I only answer from the Acme handbook and product docs (Acme is a made-up demo company), "
    "so I can't help with the question you asked. Try: 'How many PTO days do I get?'"
)
CAPACITY_TEXT = (
    "Ballast is at capacity right now: provider quota is exhausted and no cached answer matches "
    "this question. Please retry in a minute."
)


@dataclass
class ChatInput:
    question: str
    session_id: str | None = None
    api_key_id: str | None = None
    prompt_version: str | None = None


@dataclass
class _State:
    trace: dict[str, Any] = field(default_factory=dict)
    answer: str = ""
    local_eval: GroundednessReport | None = None


class ChatPipeline:
    def __init__(self, c: Container) -> None:
        self.c = c

    async def run(self, inp: ChatInput) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        task = asyncio.create_task(self._execute(inp, queue))
        self.c.track(task)
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event

    async def answer(self, inp: ChatInput) -> dict[str, Any]:
        """Non-streaming helper (offline evals, simulator)."""
        result: dict[str, Any] = {"answer": "", "events": []}
        async for ev in self.run(inp):
            result["events"].append(ev["event"])
            if ev["event"] == "token":
                result["answer"] += ev["data"]["text"]
            elif ev["event"] == "answer_replaced":
                result["answer"] = ev["data"]["text"]
            elif ev["event"] in ("done", "meta", "citations", "evaluation"):
                result[ev["event"]] = ev["data"]
        return result

    # ------------------------------------------------------------------------------------
    async def _execute(self, inp: ChatInput, q: asyncio.Queue[dict[str, Any] | None]) -> None:
        c = self.c
        tracer = get_tracer()
        started = time.perf_counter()
        st = _State()

        def emit(event: str, data: dict[str, Any]) -> None:
            q.put_nowait({"event": event, "data": data})

        question = inp.question.strip()
        with tracer.start_as_current_span("chat.request") as root:
            trace_id = trace_id_of(root)
            st.trace.update(
                id=trace_id,
                route="chat",
                session_id=inp.session_id,
                api_key_id=inp.api_key_id,
                query_hash=fingerprint(question),
                query_text=capture(question),
                status="ok",
                degradation_level=c.gateway.policy.degradation_level,
                guardrail_flags=[],
            )
            root.set_attributes({"ballast.query_hash": st.trace["query_hash"], "ballast.route": "chat"})
            emit("meta", {"trace_id": trace_id, "mode": c.gateway.mode})
            guard_task: asyncio.Task[float | None] | None = None
            try:
                # 1. input guardrails ------------------------------------------------------
                with tracer.start_as_current_span("guardrail.input") as span:
                    iv = check_input(question)
                    span.set_attributes(
                        {
                            "guardrail.pii": iv.pii_kinds,
                            "guardrail.injection_score": iv.heuristic_score,
                            "guardrail.rules": iv.rules,
                            "guardrail.blocked": iv.blocked,
                        }
                    )
                if iv.pii_kinds:
                    st.trace["guardrail_flags"].append(f"pii_redacted:{','.join(iv.pii_kinds)}")
                if iv.blocked:
                    await self._block(st, emit, iv.reason, "injection_heuristic")
                    return
                if c.guard_enabled:
                    guard_task = asyncio.create_task(classify_injection(c.gateway, question, trace_id))
                q_llm = iv.text_for_llm

                # 2. prompt version (canary split) -----------------------------------------
                template, is_canary = c.prompts.resolve(PROMPT_NAME, trace_id, inp.prompt_version)
                st.trace.update(prompt_version=template.version, canary=is_canary)
                root.set_attributes({"ballast.prompt_version": template.version, "ballast.canary": is_canary})

                # 3. exact cache ------------------------------------------------------------
                with tracer.start_as_current_span("cache.lookup.exact") as span:
                    hit = await c.cache.lookup_exact(question, template.version)
                    span.set_attribute("cache.hit", hit is not None)
                if hit:
                    if guard_task:
                        guard_task.cancel()
                    await self._serve_cached(st, emit, hit)
                    return

                # 4. retrieval ----------------------------------------------------------------
                q_retrieval = re.sub(r"\[(EMAIL|PHONE|SSN|CREDIT_CARD|IP_ADDRESS|SECRET)\]", " ", q_llm)
                retrieval: RetrievalResult = await c.retriever.retrieve(q_retrieval)
                st.trace["retrieval_top_score"] = round(retrieval.top_relevance, 5)

                # 5. semantic cache, verified against fresh evidence ------------------------
                with tracer.start_as_current_span("cache.lookup.semantic") as span:
                    shit, reason = await c.cache.lookup_semantic(
                        question, retrieval.query_vector, template.version, [ch.chunk_id for ch in retrieval.chunks]
                    )
                    span.set_attributes(
                        {
                            "cache.hit": shit is not None,
                            "cache.reason": reason,
                            "cache.threshold": c.cache.semantic_threshold,
                        }
                    )
                if shit:
                    if guard_task:
                        guard_task.cancel()
                    await self._serve_cached(st, emit, shit)
                    return

                # 6. prompt-guard classifier verdict (ran concurrently with retrieval) -------
                if guard_task:
                    with tracer.start_as_current_span("guardrail.classifier") as span:
                        score = await guard_task
                        span.set_attributes(
                            {
                                "guardrail.classifier": "llama-prompt-guard-2-86m",
                                "guardrail.score": -1.0 if score is None else score,
                            }
                        )
                        decision = classifier_decision(
                            score, iv.heuristic_score, c.guard_threshold, c.guard_block_alone
                        )
                        span.set_attribute("guardrail.decision", decision)
                    if decision == "block":
                        await self._block(
                            st, emit, f"prompt guard classifier score {score:.2f}", "injection_classifier"
                        )
                        return
                    if decision == "suspect":
                        st.trace["guardrail_flags"].append(f"injection_suspect:{score:.2f}")

                # 7. degradation level 3: cache-only ------------------------------------------
                if c.gateway.policy.degradation_level >= 3:
                    await self._capacity(st, emit, "degradation level 3 (cache-only mode)")
                    return

                # 8. confidence gate + packing -----------------------------------------------
                with tracer.start_as_current_span("context.pack") as span:
                    pack = pack_context(retrieval.chunks, budget_tokens=c.context_budget_tokens)
                    span.set_attributes(
                        {
                            "pack.selected": len(pack.selected),
                            "pack.tokens": pack.tokens,
                            "pack.budget": c.context_budget_tokens,
                            "pack.dropped": [f"{cid[:8]}:{why}" for cid, why in pack.dropped] or ["-"],
                        }
                    )
                st.trace.update(n_context_chunks=len(pack.selected), context_tokens=pack.tokens)
                citations = [
                    {
                        "index": i,
                        "chunk_id": ch.chunk_id,
                        "document_id": ch.document_id,
                        "doc_name": ch.doc_name,
                        "heading": ch.heading,
                        "relevance": round(ch.relevance, 4),
                        "snippet": ch.text[:280],
                    }
                    for i, ch in enumerate(pack.selected, start=1)
                ]
                st.trace["citations"] = [{k: v for k, v in cit.items() if k != "snippet"} for cit in citations]
                if retrieval.top_relevance < c.min_answerable_relevance:
                    with tracer.start_as_current_span("confidence.gate") as span:
                        span.set_attributes(
                            {
                                "gate.top_relevance": retrieval.top_relevance,
                                "gate.threshold": c.min_answerable_relevance,
                                "gate.action": "abstain",
                            }
                        )
                    await self._abstain(st, emit)
                    return
                emit("citations", {"citations": citations})

                # 9. routing decision + generation --------------------------------------------
                distinct_docs = len({ch.document_id for ch in pack.selected[:4]})
                cx = score_complexity(q_llm, distinct_docs, c.gateway.policy.complexity_threshold)
                messages = template.render(render_passages(pack.selected), q_llm)
                st.trace["complexity"] = cx.score
                root.set_attributes({"ballast.complexity": cx.score, "ballast.tier": cx.tier})
                req = ChatRequest(
                    messages=messages,
                    max_tokens=c.gateway.policy.max_output_tokens,
                    temperature=0.1,
                    tier=cx.tier,  # type: ignore[arg-type]
                    purpose="answer",
                    trace_id=trace_id,
                    api_key_id=inp.api_key_id,
                    prompt_version=template.version,
                    estimated_input_tokens=count_message_tokens(messages),
                )
                result: GatewayResult | None = None
                parts: list[str] = []
                try:
                    async for kind, payload in c.gateway.stream(req):
                        if kind == "route":
                            emit("route", {**payload, "tier": cx.tier, "complexity": cx.score})
                        elif kind == "delta":
                            if not parts:
                                st.trace["ttft_ms"] = (time.perf_counter() - started) * 1000
                            parts.append(payload)
                            emit("token", {"text": payload})
                        elif kind == "done":
                            result = payload
                except NoCapacityError as exc:
                    st.trace["attempts"] = len([a for a in exc.attempts if a.outcome != "skipped"])
                    await self._capacity(st, emit, str(exc))
                    return
                assert result is not None
                st.trace.update(
                    provider=result.provider,
                    model=result.model,
                    deployment=result.deployment,
                    input_tokens=result.usage.input_tokens,
                    cached_tokens=result.usage.cached_tokens,
                    output_tokens=result.usage.output_tokens,
                    cost_usd=result.cost_usd,
                    attempts=len([a for a in result.attempts if a.outcome != "skipped"]),
                    fallback_used=result.fallback_used,
                )

                # 10. output guardrail --------------------------------------------------------
                with tracer.start_as_current_span("guardrail.output") as span:
                    ov = check_output(result.content, template.system)
                    span.set_attributes({"guardrail.pii": ov.pii_kinds, "guardrail.leak": ov.leaked_system_prompt})
                answer = normalize_citations(ov.text)
                if ov.leaked_system_prompt:
                    answer = BLOCK_MESSAGE
                    st.trace["guardrail_flags"].append("system_prompt_leak")
                if ov.pii_kinds:
                    st.trace["guardrail_flags"].append(f"output_pii:{','.join(ov.pii_kinds)}")
                if answer != result.content:
                    reason = "output guardrail" if answer != normalize_citations(result.content) else "citation format"
                    emit("answer_replaced", {"text": answer, "reason": reason})
                st.answer = answer

                # 11. tier-1 groundedness ------------------------------------------------------
                with tracer.start_as_current_span("eval.groundedness") as span:
                    t0 = time.perf_counter()
                    report = await c.scorer.score(
                        answer,
                        # headings are part of what the model saw ("## Error E1001: Source Authentication Failed")
                        [f"{ch.heading}\n{ch.text}" if ch.heading else ch.text for ch in pack.selected],
                        question=question,
                    )
                    span.set_attributes(
                        {
                            "eval.score": report.score,
                            "eval.grounded": report.grounded,
                            "eval.abstained": report.abstained,
                            "eval.claims": len(report.claims),
                            "eval.unsupported": report.unsupported,
                        }
                    )
                    metrics.STAGE_LATENCY.labels("eval").observe(time.perf_counter() - t0)
                st.local_eval = report
                st.trace.update(groundedness=report.score, grounded=report.grounded, abstained=report.abstained)
                metrics.GROUNDEDNESS.observe(report.score)
                emit(
                    "evaluation",
                    {
                        "groundedness": report.score,
                        "grounded": report.grounded,
                        "abstained": report.abstained,
                        "citation_valid": report.citation_valid,
                        "claims": [
                            {
                                "text": v.text,
                                "supported": v.supported,
                                "semantic": v.semantic,
                                "lexical": v.lexical,
                                "unsupported_numbers": v.unsupported_numbers,
                                "passage": v.best_passage,
                            }
                            for v in report.claims
                        ],
                    },
                )

                # 12. quality-gated cache admission --------------------------------------------
                with tracer.start_as_current_span("cache.admit") as span:
                    admitted, why = await c.cache.admit(
                        question=question,
                        vector=retrieval.query_vector,
                        prompt_version=template.version,
                        answer=answer,
                        citations=citations,
                        deps=[ch.chunk_id for ch in pack.selected],
                        groundedness=report.score,
                        grounded=report.grounded,
                        abstained=report.abstained,
                        cost_usd=result.cost_usd,
                        trace_id=trace_id,
                        model=result.model,
                    )
                    span.set_attributes({"cache.admitted": admitted, "cache.reason": why})

                # 13. sampled LLM judge (background, low priority) -------------------------------
                if not report.abstained:
                    c.eval_worker.maybe_enqueue(
                        JudgeJob(trace_id, q_llm, answer, render_passages(pack.selected), report.grounded)
                    )
                st.trace["answer_text"] = capture(answer)
            except (ProviderError, Exception) as exc:
                mark_error(root, exc)
                st.trace.update(status="error", error_type=type(exc).__name__)
                log.exception("pipeline_failed", trace_id=trace_id)
                emit(
                    "error",
                    {
                        "message": "Something went wrong while answering. The trace has the details.",
                        "type": type(exc).__name__,
                    },
                )
            finally:
                if guard_task and not guard_task.done():
                    guard_task.cancel()
                latency = (time.perf_counter() - started) * 1000
                st.trace["latency_ms"] = latency
                root.set_attributes(
                    {
                        "ballast.status": st.trace["status"],
                        "ballast.latency_ms": latency,
                        "ballast.cache": st.trace.get("cache_status", "miss"),
                        "ballast.cost_usd": st.trace.get("cost_usd", 0.0),
                    }
                )
                if st.trace["status"] == "error":
                    root.set_status(Status(StatusCode.ERROR))
                emit(
                    "done",
                    {
                        "trace_id": trace_id,
                        "status": st.trace["status"],
                        "latency_ms": round(latency, 1),
                        "ttft_ms": st.trace.get("ttft_ms"),
                        "model": st.trace.get("model"),
                        "deployment": st.trace.get("deployment"),
                        "prompt_version": st.trace.get("prompt_version"),
                        "canary": st.trace.get("canary", False),
                        "cache": st.trace.get("cache_status", "miss"),
                        "cost_usd": st.trace.get("cost_usd", 0.0),
                        "cost_saved_usd": st.trace.get("cost_saved_usd", 0.0),
                        "input_tokens": st.trace.get("input_tokens", 0),
                        "cached_tokens": st.trace.get("cached_tokens", 0),
                        "output_tokens": st.trace.get("output_tokens", 0),
                        "fallback_used": st.trace.get("fallback_used", False),
                        "groundedness": st.trace.get("groundedness"),
                        "degradation_level": st.trace["degradation_level"],
                    },
                )
                await self._persist(st)
                q.put_nowait(None)

    # ------------------------------------------------------------------------------------
    async def _stream_text(self, emit: Any, text: str) -> None:
        words = text.split(" ")
        for i in range(0, len(words), 6):
            emit("token", {"text": " ".join(words[i : i + 6]) + (" " if i + 6 < len(words) else "")})

    async def _serve_cached(self, st: _State, emit: Any, hit: Any) -> None:
        emit(
            "cache",
            {
                "kind": hit.kind,
                "similarity": round(hit.similarity, 4),
                "cached_query": hit.cached_query,
                "source_trace_id": hit.source_trace_id,
                "cost_saved_usd": hit.cost_saved_usd,
            },
        )
        emit("citations", {"citations": hit.citations})
        await self._stream_text(emit, hit.answer)
        st.answer = hit.answer
        metrics.CACHE_SAVINGS.inc(hit.cost_saved_usd)
        st.trace.update(
            cache_status=hit.kind,
            cost_saved_usd=hit.cost_saved_usd,
            groundedness=hit.groundedness,
            grounded=True,
            answer_text=capture(hit.answer),
            citations=[{k: v for k, v in c.items() if k != "snippet"} for c in hit.citations],
        )

    async def _block(self, st: _State, emit: Any, reason: str, flag: str) -> None:
        metrics.GUARDRAIL_BLOCKS.labels(flag).inc()
        st.trace["status"] = "blocked"
        st.trace["guardrail_flags"].append(flag)
        st.answer = BLOCK_MESSAGE
        st.trace["answer_text"] = BLOCK_MESSAGE
        emit("blocked", {"reason": reason})
        await self._stream_text(emit, BLOCK_MESSAGE)

    async def _abstain(self, st: _State, emit: Any) -> None:
        st.trace.update(abstained=True, groundedness=1.0, grounded=True, answer_text=ABSTAIN_TEXT)
        st.answer = ABSTAIN_TEXT
        emit("citations", {"citations": []})
        emit(
            "evaluation",
            {
                "groundedness": 1.0,
                "grounded": True,
                "abstained": True,
                "citation_valid": True,
                "claims": [],
                "note": "confidence gate: no relevant evidence, LLM call skipped",
            },
        )
        await self._stream_text(emit, ABSTAIN_TEXT)

    async def _capacity(self, st: _State, emit: Any, reason: str) -> None:
        st.trace.update(status="degraded", error_type="no_capacity", answer_text=CAPACITY_TEXT)
        st.answer = CAPACITY_TEXT
        emit("degraded", {"reason": reason})
        await self._stream_text(emit, CAPACITY_TEXT)

    async def _persist(self, st: _State) -> None:
        t = st.trace
        metrics.REQUESTS.labels(
            "chat", t["status"], t.get("cache_status", "miss"), t.get("prompt_version") or "-"
        ).inc()
        metrics.REQUEST_LATENCY.labels("chat", t.get("cache_status", "miss")).observe(t["latency_ms"] / 1000)
        try:
            async with session_scope() as session:
                session.add(Trace(**{k: v for k, v in t.items() if k in Trace.__table__.columns}))
                if st.local_eval is not None and not st.local_eval.abstained:
                    session.add(
                        EvalResult(
                            trace_id=t["id"],
                            evaluator="local_support",
                            score=st.local_eval.score,
                            passed=st.local_eval.grounded,
                            details=st.local_eval.to_dict(),
                        )
                    )
        except Exception as exc:
            log.warning("trace_persist_failed", error=str(exc), trace_id=t.get("id"))
