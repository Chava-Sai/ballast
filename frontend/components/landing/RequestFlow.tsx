"use client";

/*
 * "Follow one request": the newest answered request drawn as its pipeline. Every node shows the
 * time that stage really took (from the request's OpenTelemetry spans); selecting a node opens a
 * glass panel with that stage's real span attributes. Branches: a cache hit returns early (teal),
 * a blocked prompt never reaches a model (coral). Connectors flow; reduced motion stops them.
 */

import { useMemo, useState, type KeyboardEvent } from "react";
import { cx } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { SpanRow, TraceRow } from "@/lib/types";

type StageId = "request" | "guard" | "exact" | "semantic" | "retrieve" | "route" | "generate" | "verify" | "answer";

const STAGES: { id: StageId; name: string; about: string }[] = [
  { id: "request", name: "Request", about: "The question arrives through the chat API or the OpenAI-compatible endpoint, and a root span opens." },
  { id: "guard", name: "Guard", about: "PII is redacted and injection heuristics run; Llama Prompt Guard 2 scores the prompt in parallel with retrieval." },
  { id: "exact", name: "Exact cache", about: "A hash of the normalised question looks for an identical answer that is still valid for its sources." },
  { id: "semantic", name: "Semantic cache", about: "Close paraphrases reuse an answer if similarity clears the threshold and the cited chunks are unchanged." },
  { id: "retrieve", name: "Retrieve", about: "Hybrid dense + BM25 search, fused with RRF, reranked by a cross-encoder and packed to a token budget." },
  { id: "route", name: "Route", about: "Reads live rate-limit headers, scores complexity, and picks the model with quota to spare; breakers guard each provider." },
  { id: "generate", name: "Generate", about: "The model streams the answer; failover can still switch provider before the first token." },
  { id: "verify", name: "Verify", about: "Each claim is checked against the cited passages: semantic support, word overlap, numbers and named entities." },
  { id: "answer", name: "Answer", about: "The verified answer is returned, priced, and cached only if it was grounded." },
];

const X0 = 64;
const STEP = 124;
const Y = 132;
const W = 104;
const H = 56;
const xOf = (i: number) => X0 + i * STEP;

const t = (iso: string) => Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);

function stageSpans(spans: SpanRow[]): Record<StageId, SpanRow[]> {
  const answers = spans.filter((s) => s.name.startsWith("chat ") && !/guard/i.test(s.name));
  const within = (outer: SpanRow, inner: SpanRow) =>
    t(inner.start_time) >= t(outer.start_time) && t(inner.end_time) <= t(outer.end_time) + 1;
  return {
    request: spans.filter((s) => s.name === "chat.request"),
    guard: spans.filter((s) => s.name.startsWith("guardrail.input") || s.name.startsWith("guardrail.classifier")),
    exact: spans.filter((s) => s.name === "cache.lookup.exact"),
    semantic: spans.filter((s) => s.name === "cache.lookup.semantic"),
    retrieve: spans.filter((s) => s.name.startsWith("retrieval.") || s.name === "context.pack"),
    route: spans.filter((s) => s.name === "gateway.route" && answers.some((a) => within(s, a))),
    generate: answers,
    verify: spans.filter((s) => s.name.startsWith("eval.")),
    answer: spans.filter((s) => s.name === "guardrail.output" || s.name === "cache.admit"),
  };
}

function durationOf(id: StageId, groups: Record<StageId, SpanRow[]>): number | null {
  const xs = groups[id];
  if (!xs.length) return null;
  if (id === "route") {
    const gen = groups.generate.reduce((a, s) => a + s.duration_ms, 0);
    return Math.max(0, xs.reduce((a, s) => a + s.duration_ms, 0) - gen);
  }
  return xs.reduce((a, s) => a + s.duration_ms, 0);
}

const fmt = (ms: number | null) => (ms == null ? "–" : ms < 0.1 ? "<0.1 ms" : ms < 10 ? `${ms.toFixed(1)} ms` : `${Math.round(ms)} ms`);

function attributesOf(spans: SpanRow[]): [string, string][] {
  const out: [string, string][] = [];
  for (const s of spans) {
    for (const [k, v] of Object.entries(s.attributes ?? {})) {
      if (v === null || v === undefined) continue;
      if (/query_text|prompt$|content|answer/i.test(k)) continue; // never show captured text here
      const value = Array.isArray(v) ? (v.length ? v.join(", ") : "[]") : typeof v === "number" ? String(Math.round(v * 10000) / 10000) : String(v);
      if (value.length > 60) continue;
      out.push([k, value]);
    }
  }
  const rank = (k: string) => (k.startsWith("gen_ai.") ? 0 : k.startsWith("ballast.") ? 1 : 2);
  return out.sort((a, b) => rank(a[0]) - rank(b[0])).slice(0, 9);
}

const EXAMPLE: Partial<Record<StageId, [string, string][]>> = {
  guard: [["guardrail.injection_score", "0.0"], ["guardrail.classifier", "llama-prompt-guard-2-86m"], ["guardrail.decision", "allow"]],
  retrieve: [["retrieval.strategy", "dense+bm25 rrf"], ["rerank.model", "ms-marco-MiniLM-L-6-v2"], ["pack.tokens", "93"], ["pack.budget", "1200"]],
  route: [["ballast.route.requested_tier", "small"], ["ballast.route.estimated_tokens", "825"], ["ballast.route.degradation_level", "0"]],
  generate: [["gen_ai.provider.name", "groq"], ["gen_ai.request.model", "openai/gpt-oss-20b"], ["gen_ai.request.max_tokens", "700"]],
  verify: [["eval.score", "1.0"], ["eval.claims", "1"], ["eval.unsupported", "0"]],
};

export function RequestFlow() {
  const answered = useApi<{ items: TraceRow[] }>("/api/ops/traces?limit=20&cache=miss&status=ok", 15000);
  const trace = useMemo(() => answered.data?.items.find((x) => x.deployment && !x.abstained) ?? null, [answered.data]);
  const detail = useApi<{ spans: SpanRow[] }>(trace ? `/api/ops/traces/${trace.id}` : null, 15000);
  const groups = useMemo(() => (detail.data ? stageSpans(detail.data.spans) : null), [detail.data]);
  const [selected, setSelected] = useState<StageId>("route");

  const stage = STAGES.find((s) => s.id === selected)!;
  const attrs = groups ? attributesOf(groups[selected]) : (EXAMPLE[selected] ?? []);
  const live = !!groups;

  const choose = (id: StageId) => setSelected(id);
  const onKey = (e: KeyboardEvent, id: StageId) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      choose(id);
    }
  };

  const cacheArc = `M${xOf(2)},${Y - H / 2} C${xOf(2)},${Y - 96} ${xOf(8) - 40},${Y - 96} ${xOf(8)},${Y - H / 2}`;
  const semArc = `M${xOf(3)},${Y - H / 2} C${xOf(3)},${Y - 74} ${xOf(8) - 60},${Y - 74} ${xOf(8) - 20},${Y - H / 2}`;
  const blockPath = `M${xOf(1)},${Y + H / 2} L${xOf(1)},${Y + 78}`;

  return (
    <div>
      <p className="mb-2 font-mono text-[11.5px] text-ink-3 lg:hidden" aria-hidden>
        Swipe to see all nine stages →
      </p>
      <div className="overflow-x-auto pb-2">
        <svg viewBox="0 0 1120 250" className="h-auto w-full min-w-[860px]" role="group" aria-label="Request pipeline: select a stage to see its trace attributes">
          {/* main path */}
          <path d={`M${xOf(0) + W / 2},${Y} L${xOf(8) - W / 2},${Y}`} stroke="#313a49" strokeWidth="1.5" />
          <path d={`M${xOf(0) + W / 2},${Y} L${xOf(8) - W / 2},${Y}`} stroke="#60a5fa" strokeOpacity="0.55" strokeWidth="1.5" className="flow-dash" />
          {/* cache-hit branches */}
          <path d={cacheArc} fill="none" stroke="#2dd4bf" strokeOpacity="0.5" strokeWidth="1.5" className="flow-dash" />
          <path d={semArc} fill="none" stroke="#2dd4bf" strokeOpacity="0.35" strokeWidth="1.5" className="flow-dash" />
          <text x={(xOf(2) + xOf(8)) / 2} y={Y - 100} textAnchor="middle" fontSize="11" fill="#2dd4bf" fontFamily="ui-monospace, monospace">
            cache hit → answer in ~1 ms, no model call
          </text>
          {/* blocked branch */}
          <path d={blockPath} stroke="#f87171" strokeOpacity="0.55" strokeWidth="1.5" className="flow-dash" />
          <rect x={xOf(1) - 46} y={Y + 78} width="92" height="30" rx="8" fill="#10141b" stroke="#f87171" strokeOpacity="0.5" />
          <text x={xOf(1)} y={Y + 97} textAnchor="middle" fontSize="11" fill="#f87171" fontFamily="ui-monospace, monospace">blocked</text>

          {STAGES.map((s, i) => {
            const active = s.id === selected;
            const ms = groups ? durationOf(s.id, groups) : null;
            const shown = ms != null ? fmt(ms) : live ? "–" : `step ${i + 1}`;
            return (
              <g
                key={s.id}
                role="button"
                tabIndex={0}
                aria-pressed={active}
                aria-label={`${s.name} ${shown}`}
                onClick={() => choose(s.id)}
                onKeyDown={(e) => onKey(e, s.id)}
                className="cursor-pointer outline-none [&:focus-visible>rect]:stroke-[#ffd21f]"
              >
                <rect
                  x={xOf(i) - W / 2}
                  y={Y - H / 2}
                  width={W}
                  height={H}
                  rx="12"
                  fill={active ? "#151a23" : "#10141b"}
                  stroke={active ? "#ffd21f" : "#313a49"}
                  strokeWidth={active ? 1.6 : 1}
                />
                <text x={xOf(i)} y={Y - 4} textAnchor="middle" fontSize="12.5" fontWeight={active ? 600 : 500} fill="#eef2f7" fontFamily="var(--font-barlow)">
                  {`${s.name} `}
                </text>
                <text x={xOf(i)} y={Y + 14} textAnchor="middle" fontSize="10.5" fill={active ? "#ffd21f" : "#8b97a8"} fontFamily="ui-monospace, monospace">
                  {shown}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* detail panel */}
      <div className="liquid-glass relative mt-4 grid gap-6 rounded-[18px] p-6 sm:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] sm:p-7" aria-live="polite">
        <div>
          <p className="font-mono text-[12px] uppercase tracking-[0.12em] text-signal">{stage.name}</p>
          <p className="mt-2 text-[16px] leading-[1.6] text-ink-2">{stage.about}</p>
          {live && trace && (
            <p className="mt-4 text-[13px] text-ink-3">
              From the newest answered request: <span className="text-ink-2">“{trace.query_text}”</span>
            </p>
          )}
        </div>
        <div>
          <p className="text-[12px] text-ink-3">{live ? "OpenTelemetry attributes on this stage's spans" : "Example attributes (API offline)"}</p>
          {attrs.length ? (
            <dl className="mt-2 divide-y divide-line/70 rounded-[12px] border border-line bg-deep/60">
              {attrs.map(([k, v]) => (
                <div key={k} className="grid grid-cols-[minmax(0,1fr)_auto] gap-4 px-4 py-2 font-mono text-[12.5px]">
                  <dt className="truncate text-ink-3">{k}</dt>
                  <dd className="text-right text-ink">{v}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className={cx("mt-2 rounded-[12px] border border-dashed border-line px-4 py-3 text-[13px] text-ink-3")}>
              No spans for this stage on this request (for example, a cache stage is skipped once an earlier one hits).
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
