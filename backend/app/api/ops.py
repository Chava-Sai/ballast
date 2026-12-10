"""Control Room APIs: KPIs, traces, costs, SLOs, evals, gaps, decisions, live state, chaos."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select

from app.api.deps import bucket_size, container, parse_window, percentile, require_admin, row_dict
from app.container import Container
from app.db.models import Decision, EvalResult, GapCluster, LLMCall, SpanRecord, Trace
from app.db.session import session_scope
from app.evals.calibration import cohens_kappa
from app.gateway.chaos import ProviderFaults

router = APIRouter(prefix="/api/ops", tags=["ops"])


def _since(window: str) -> datetime:
    return datetime.now(UTC) - parse_window(window)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- overview
@router.get("/overview")
async def overview(window: str = "1h", c: Container = Depends(container)) -> dict[str, Any]:
    delta = parse_window(window)
    since = datetime.now(UTC) - delta
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(
                    Trace.created_at,
                    Trace.status,
                    Trace.cache_status,
                    Trace.latency_ms,
                    Trace.ttft_ms,
                    Trace.cost_usd,
                    Trace.cost_saved_usd,
                    Trace.grounded,
                    Trace.abstained,
                    Trace.fallback_used,
                    Trace.feedback,
                    Trace.input_tokens,
                    Trace.cached_tokens,
                    Trace.output_tokens,
                    Trace.groundedness,
                )
                .where(Trace.created_at >= since, Trace.route == "chat")
                .order_by(Trace.created_at)
            )
        ).all()
        spend = (
            await session.execute(
                select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0), func.count(LLMCall.id)).where(
                    LLMCall.created_at >= since
                )
            )
        ).one()
        rate_limited = (
            await session.execute(
                select(func.count(LLMCall.id)).where(LLMCall.created_at >= since, LLMCall.status == "rate_limited")
            )
        ).scalar_one()

    n = len(rows)
    generated = [r for r in rows if r.cache_status == "miss" and r.grounded is not None and not r.abstained]
    hits = [r for r in rows if r.cache_status in ("exact", "semantic")]
    latencies = [r.latency_ms for r in rows if r.status != "blocked"]
    gen_lat = [r.latency_ms for r in rows if r.cache_status == "miss" and r.status == "ok"]
    hit_lat = [r.latency_ms for r in hits]
    ttfts = [r.ttft_ms for r in rows if r.ttft_ms]
    input_tokens = sum(r.input_tokens for r in rows)
    cached_tokens = sum(r.cached_tokens for r in rows)
    kpis = {
        "requests": n,
        "errors": sum(1 for r in rows if r.status == "error"),
        "degraded": sum(1 for r in rows if r.status == "degraded"),
        "blocked": sum(1 for r in rows if r.status == "blocked"),
        "cache_hit_rate": len(hits) / n if n else 0.0,
        "p50_latency_ms": percentile(latencies, 0.5),
        "p95_latency_ms": percentile(latencies, 0.95),
        "p95_generated_ms": percentile(gen_lat, 0.95),
        "p50_cache_hit_ms": percentile(hit_lat, 0.5),
        "avg_ttft_ms": sum(ttfts) / len(ttfts) if ttfts else None,
        "spend_usd": float(spend[0]),
        "llm_calls": int(spend[1]),
        "rate_limited_calls": int(rate_limited),
        "cost_saved_usd": sum(r.cost_saved_usd for r in rows),
        "groundedness_rate": sum(1 for r in generated if r.grounded) / len(generated) if generated else None,
        "avg_groundedness": (sum(r.groundedness or 0 for r in generated) / len(generated)) if generated else None,
        "abstain_rate": sum(1 for r in rows if r.abstained) / n if n else 0.0,
        "fallback_rate": sum(1 for r in rows if r.fallback_used) / n if n else 0.0,
        "feedback_up": sum(1 for r in rows if r.feedback == 1),
        "feedback_down": sum(1 for r in rows if r.feedback == -1),
        "prompt_cache_share": cached_tokens / input_tokens if input_tokens else 0.0,
        "tokens": {"input": input_tokens, "cached": cached_tokens, "output": sum(r.output_tokens for r in rows)},
    }

    step = bucket_size(delta)
    buckets: dict[datetime, list[Any]] = defaultdict(list)
    start = since.replace(microsecond=0)
    for r in rows:
        offset = int((_aware(r.created_at) - start).total_seconds() // step.total_seconds())
        buckets[start + step * offset].append(r)
    series = []
    t = start
    while t <= datetime.now(UTC):
        b = buckets.get(t, [])
        gen = [r for r in b if r.cache_status == "miss" and r.grounded is not None and not r.abstained]
        series.append(
            {
                "t": t.isoformat(),
                "requests": len(b),
                "errors": sum(1 for r in b if r.status in ("error", "degraded")),
                "cache_hits": sum(1 for r in b if r.cache_status != "miss"),
                "blocked": sum(1 for r in b if r.status == "blocked"),
                "p95_ms": percentile([r.latency_ms for r in b if r.status != "blocked"], 0.95),
                "cost_usd": sum(r.cost_usd for r in b),
                "groundedness_rate": (sum(1 for r in gen if r.grounded) / len(gen)) if gen else None,
            }
        )
        t += step
    return {"window": window, "kpis": kpis, "series": series, "bucket_seconds": step.total_seconds()}


@router.get("/live")
async def live(c: Container = Depends(container)) -> dict[str, Any]:
    """Real-time control-plane state: quotas, breakers, degradation, cache, workers, chaos."""
    return {
        "gateway": c.gateway.snapshot(),
        "degradation": c.degradation.snapshot(),
        "cache": {
            **c.cache.stats,
            "entries": await c.store.cache_count(),
            "semantic_threshold": c.cache.semantic_threshold,
        },
        "eval_worker": {
            **c.eval_worker.stats,
            "queue": c.eval_worker.queue.qsize(),
            "paused": c.eval_worker.paused,
            "sample_rate": c.eval_worker.sample_rate,
        },
        "chaos": c.chaos.snapshot(),
        "control_loop": {
            "ticks": c.control.ticks,
            "last_tick_at": c.control.last_tick_at,
            "last_duration_ms": round(c.control.last_duration_ms, 1),
            "interval_s": c.settings.control_loop_interval_s,
        },
        "rollouts": {
            name: {**vars(r), "analysis": c.canary.latest[name].to_dict() if name in c.canary.latest else None}
            for name, r in c.prompts.rollouts.items()
        },
        "mode": c.settings.effective_llm_mode,
        "price_version": c.pricing.current,
    }


# --------------------------------------------------------------------------- traces
@router.get("/traces")
async def traces(
    limit: int = Query(50, le=500),
    offset: int = 0,
    status: str | None = None,
    cache: str | None = None,
    prompt_version: str | None = None,
    grounded: bool | None = None,
    route: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    conds = []
    if status:
        conds.append(Trace.status == status)
    if cache:
        conds.append(Trace.cache_status == cache)
    if prompt_version:
        conds.append(Trace.prompt_version == prompt_version)
    if grounded is not None:
        conds.append(Trace.grounded.is_(grounded))
    if route:
        conds.append(Trace.route == route)
    if q:
        conds.append(or_(Trace.query_text.ilike(f"%{q}%"), Trace.id.like(f"{q}%")))
    async with session_scope() as session:
        stmt = select(Trace).where(and_(*conds)) if conds else select(Trace)
        total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        items = (await session.execute(stmt.order_by(Trace.created_at.desc()).limit(limit).offset(offset))).scalars()
        return {"total": total, "items": [row_dict(t, {"answer_text", "citations"}) for t in items]}


@router.get("/traces/{trace_id}")
async def trace_detail(trace_id: str, c: Container = Depends(container)) -> dict[str, Any]:
    await c.flush()
    async with session_scope() as session:
        trace = await session.get(Trace, trace_id)
        if trace is None:
            raise HTTPException(status_code=404, detail="trace not found")
        spans = (
            (
                await session.execute(
                    select(SpanRecord).where(SpanRecord.trace_id == trace_id).order_by(SpanRecord.start_time)
                )
            )
            .scalars()
            .all()
        )
        calls = (
            (await session.execute(select(LLMCall).where(LLMCall.trace_id == trace_id).order_by(LLMCall.created_at)))
            .scalars()
            .all()
        )
        evals = (await session.execute(select(EvalResult).where(EvalResult.trace_id == trace_id))).scalars().all()
        return {
            "trace": row_dict(trace),
            "spans": [row_dict(s) for s in spans],
            "llm_calls": [row_dict(x) for x in calls],
            "evals": [row_dict(e) for e in evals],
        }


# --------------------------------------------------------------------------- costs
@router.get("/costs")
async def costs(window: str = "24h", c: Container = Depends(container)) -> dict[str, Any]:
    delta = parse_window(window)
    since = datetime.now(UTC) - delta
    async with session_scope() as session:
        calls = (
            await session.execute(
                select(
                    LLMCall.created_at,
                    LLMCall.deployment,
                    LLMCall.model,
                    LLMCall.purpose,
                    LLMCall.status,
                    LLMCall.cost_usd,
                    LLMCall.input_tokens,
                    LLMCall.cached_tokens,
                    LLMCall.output_tokens,
                    LLMCall.prompt_version,
                    LLMCall.api_key_id,
                    LLMCall.price_version,
                ).where(LLMCall.created_at >= since)
            )
        ).all()
        trace_rows = (
            await session.execute(
                select(
                    Trace.cache_status,
                    Trace.grounded,
                    Trace.abstained,
                    Trace.cost_saved_usd,
                    Trace.cost_usd,
                    Trace.prompt_version,
                ).where(Trace.created_at >= since, Trace.route == "chat")
            )
        ).all()

    def group(key: str) -> list[dict[str, Any]]:
        acc: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"cost_usd": 0.0, "calls": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0}
        )
        for r in calls:
            k = getattr(r, key) or "-"
            a = acc[k]
            a["cost_usd"] += r.cost_usd
            a["calls"] += 1
            a["input_tokens"] += r.input_tokens
            a["cached_tokens"] += r.cached_tokens
            a["output_tokens"] += r.output_tokens
        return sorted(({"key": k, **v} for k, v in acc.items()), key=lambda x: -x["cost_usd"])

    total = sum(r.cost_usd for r in calls)
    answer_cost = sum(r.cost_usd for r in calls if r.purpose == "answer")
    grounded_answers = sum(1 for t in trace_rows if t.cache_status == "miss" and t.grounded and not t.abstained)
    served = sum(1 for t in trace_rows if t.grounded)
    saved = sum(t.cost_saved_usd for t in trace_rows)
    by_version: dict[str, dict[str, Any]] = defaultdict(lambda: {"cost_usd": 0.0, "answers": 0, "grounded": 0})
    for t in trace_rows:
        if t.cache_status == "miss" and not t.abstained and t.grounded is not None:
            v = by_version[t.prompt_version or "-"]
            v["cost_usd"] += t.cost_usd
            v["answers"] += 1
            v["grounded"] += 1 if t.grounded else 0
    for v in by_version.values():
        v["cost_per_grounded_answer"] = v["cost_usd"] / v["grounded"] if v["grounded"] else None
    hours = max(delta.total_seconds() / 3600, 1e-9)
    step = bucket_size(delta)
    series_acc: dict[datetime, float] = defaultdict(float)
    start = since.replace(microsecond=0)
    for r in calls:
        offset = int((_aware(r.created_at) - start).total_seconds() // step.total_seconds())
        series_acc[start + step * offset] += r.cost_usd
    series = []
    ts = start
    while ts <= datetime.now(UTC):
        series.append({"t": ts.isoformat(), "cost_usd": series_acc.get(ts, 0.0)})
        ts += step
    input_tokens = sum(r.input_tokens for r in calls)
    cached = sum(r.cached_tokens for r in calls)
    return {
        "window": window,
        "total_usd": total,
        "answer_usd": answer_cost,
        "overhead_usd": total - answer_cost,
        "cost_per_grounded_answer": answer_cost / grounded_answers if grounded_answers else None,
        "cost_per_served_answer": total / served if served else None,
        "cache_savings_usd": saved,
        "savings_ratio": saved / (saved + answer_cost) if (saved + answer_cost) else 0.0,
        "monthly_run_rate_usd": total / hours * 24 * 30,
        "prompt_cache_share": cached / input_tokens if input_tokens else 0.0,
        "prompt_cache_savings_usd": _prompt_cache_savings(c, list(calls)),
        "by_deployment": group("deployment"),
        "by_purpose": group("purpose"),
        "by_api_key": group("api_key_id"),
        "by_prompt_version": [{"key": k, **v} for k, v in by_version.items()],
        "series": series,
        "price_version": c.pricing.current,
        "price_source": c.pricing.sources.get(c.pricing.current, ""),
        "price_versions": list(c.pricing.versions),
        "note": "Shadow billing at list price; free-tier usage is actually $0.",
    }


def _prompt_cache_savings(c: Container, calls: list[Any]) -> float:
    saved = 0.0
    for r in calls:
        price = c.pricing.price(r.model, r.price_version or None) if r.price_version in c.pricing.versions else None
        if price and price.cached_input is not None:
            saved += r.cached_tokens * (price.input - price.cached_input) / 1e6
    return saved


# --------------------------------------------------------------------------- SLOs
@router.get("/slos")
async def slos(c: Container = Depends(container)) -> dict[str, Any]:
    async with session_scope() as session:
        statuses = await c.slo.evaluate(session)
        window_min = c.slo.scaled(c.slo.compliance_min)
        since = datetime.now(UTC) - timedelta(minutes=min(window_min, 24 * 60))
        rows = (
            await session.execute(
                select(
                    Trace.created_at,
                    Trace.status,
                    Trace.latency_ms,
                    Trace.cache_status,
                    Trace.grounded,
                    Trace.abstained,
                    Trace.cost_usd,
                )
                .where(Trace.created_at >= since, Trace.route == "chat")
                .order_by(Trace.created_at)
            )
        ).all()
    # SLI history in 40 buckets across the (compressed) compliance window
    n_buckets = 40
    span_s = max(60.0, (datetime.now(UTC) - since).total_seconds())
    step = span_s / n_buckets
    history: dict[str, list[dict[str, Any]]] = {s.name: [] for s in c.slo.slos}
    for i in range(n_buckets):
        lo = since + timedelta(seconds=i * step)
        hi = lo + timedelta(seconds=step)
        b = [r for r in rows if lo <= _aware(r.created_at) < hi]
        for spec in c.slo.slos:
            if spec.sli == "availability":
                tot, good = len(b), sum(1 for r in b if r.status not in ("error", "degraded"))
            elif spec.sli == "latency":
                bb = [r for r in b if r.status != "blocked"]
                tot, good = len(bb), sum(1 for r in bb if r.latency_ms <= (spec.threshold_ms or 4000))
            elif spec.sli == "groundedness":
                bb = [r for r in b if r.cache_status == "miss" and r.grounded is not None and not r.abstained]
                tot, good = len(bb), sum(1 for r in bb if r.grounded)
            else:
                bb = [r for r in b if r.status == "ok"]
                tot, good = len(bb), sum(1 for r in bb if r.cost_usd <= (spec.threshold_usd or 0.002))
            history[spec.name].append({"t": lo.isoformat(), "sli": good / tot if tot else None, "total": tot})
    return {
        "time_compression": c.slo.compression,
        "compliance_window_min": round(window_min, 1),
        "slos": [{**s.to_dict(), "history": history[s.name]} for s in statuses],
    }


# --------------------------------------------------------------------------- evals
@router.get("/evals")
async def evals(window: str = "24h", c: Container = Depends(container)) -> dict[str, Any]:
    since = _since(window)
    async with session_scope() as session:
        results = (
            (
                await session.execute(
                    select(EvalResult).where(EvalResult.created_at >= since).order_by(EvalResult.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        versions = (
            await session.execute(
                select(
                    Trace.prompt_version,
                    func.count(Trace.id),
                    func.sum(case((Trace.grounded.is_(True), 1), else_=0)),
                    func.avg(Trace.groundedness),
                )
                .where(
                    Trace.created_at >= since,
                    Trace.cache_status == "miss",
                    Trace.grounded.is_not(None),
                    Trace.abstained.is_(False),
                    Trace.route == "chat",
                )
                .group_by(Trace.prompt_version)
            )
        ).all()
    local = {r.trace_id: r for r in results if r.evaluator == "local_support"}
    judged = [r for r in results if r.evaluator == "llm_judge"]
    pairs = [(local[j.trace_id].passed, j.passed) for j in judged if j.trace_id in local]
    agreement = cohens_kappa(pairs)
    hist = [0] * 10
    for r in local.values():
        hist[min(9, int(r.score * 10))] += 1
    unsupported_examples = []
    for r in list(local.values())[:200]:
        for claim in r.details.get("claims", []):
            if not claim.get("supported"):
                unsupported_examples.append(
                    {
                        "trace_id": r.trace_id,
                        "claim": claim.get("text"),
                        "unsupported_numbers": claim.get("unsupported_numbers"),
                        "semantic": claim.get("semantic"),
                        "lexical": claim.get("lexical"),
                    }
                )
    return {
        "window": window,
        "local": {
            "n": len(local),
            "pass_rate": (sum(r.passed for r in local.values()) / len(local)) if local else None,
            "histogram": [{"bucket": f"{i / 10:.1f}-{(i + 1) / 10:.1f}", "count": h} for i, h in enumerate(hist)],
        },
        "judge": {
            "n": len(judged),
            "pass_rate": (sum(j.passed for j in judged) / len(judged)) if judged else None,
            "avg_groundedness": (sum(j.details.get("groundedness", 0) for j in judged) / len(judged))
            if judged
            else None,
            "recent": [{"trace_id": j.trace_id, "created_at": j.created_at, **j.details} for j in judged[:15]],
        },
        "calibration": asdict(agreement),
        "by_prompt_version": [
            {
                "version": v or "-",
                "answers": n,
                "grounded": int(g or 0),
                "pass_rate": (int(g or 0) / n) if n else None,
                "avg_groundedness": float(avg) if avg is not None else None,
            }
            for v, n, g, avg in versions
        ],
        "unsupported_claims": unsupported_examples[:20],
        "worker": {**c.eval_worker.stats, "queue": c.eval_worker.queue.qsize(), "paused": c.eval_worker.paused},
    }


# --------------------------------------------------------------------------- gaps & decisions
@router.get("/gaps")
async def gaps(refresh: bool = False, c: Container = Depends(container)) -> list[dict[str, Any]]:
    async with session_scope() as session:
        if refresh:
            await c.gaps.run(session)
            await session.flush()
        clusters = (await session.execute(select(GapCluster).order_by(GapCluster.size.desc()))).scalars().all()
        return [row_dict(g) for g in clusters]


@router.get("/decisions")
async def decisions(limit: int = Query(100, le=500), kind: str | None = None) -> list[dict[str, Any]]:
    async with session_scope() as session:
        stmt = select(Decision)
        if kind:
            stmt = stmt.where(Decision.kind.like(f"{kind}%"))
        rows = (await session.execute(stmt.order_by(Decision.created_at.desc()).limit(limit))).scalars()
        return [row_dict(d) for d in rows]


# --------------------------------------------------------------------------- operator actions
class ChaosBody(BaseModel):
    provider: str
    error_rate: float = Field(default=0.0, ge=0, le=1)
    extra_latency_ms: int = Field(default=0, ge=0, le=30_000)
    outage: bool = False
    force_rate_limit: bool = False


@router.post("/chaos", dependencies=[Depends(require_admin)])
async def set_chaos(body: ChaosBody, c: Container = Depends(container)) -> dict[str, Any]:
    if not c.settings.enable_chaos:
        raise HTTPException(status_code=403, detail="chaos endpoints disabled")
    if body.provider not in c.gateway.providers:
        raise HTTPException(status_code=404, detail=f"unknown provider {body.provider}")
    c.chaos.providers[body.provider] = ProviderFaults(
        body.error_rate, body.extra_latency_ms, body.outage, body.force_rate_limit
    )
    await c.decisions.record(
        "chaos.inject",
        f"Fault injection on '{body.provider}': {body.model_dump()}",
        body.model_dump(),
        severity="warning",
        actor="operator",
    )
    return c.chaos.snapshot()


@router.delete("/chaos", dependencies=[Depends(require_admin)])
async def clear_chaos(c: Container = Depends(container)) -> dict[str, Any]:
    c.chaos.reset()
    await c.decisions.record("chaos.clear", "All fault injection cleared", actor="operator")
    return {}


class DegradationBody(BaseModel):
    level: int | None = Field(default=None, ge=0, le=3)


@router.post("/degradation", dependencies=[Depends(require_admin)])
async def set_degradation(body: DegradationBody, c: Container = Depends(container)) -> dict[str, Any]:
    c.degradation.override = body.level
    await c.degradation.evaluate(force=True)  # operator actions apply immediately (no hysteresis)
    return c.degradation.snapshot()


@router.post("/cache/clear", dependencies=[Depends(require_admin)])
async def clear_cache(c: Container = Depends(container)) -> dict[str, Any]:
    await c.store.cache_clear()
    await c.decisions.record("cache.clear", "Answer cache cleared by operator", actor="operator")
    return {"ok": True}


@router.post("/control/tick", dependencies=[Depends(require_admin)])
async def control_tick(c: Container = Depends(container)) -> dict[str, Any]:
    """Run one control-loop iteration immediately (demos, tests)."""
    await c.control.tick()
    return {"ticks": c.control.ticks}
