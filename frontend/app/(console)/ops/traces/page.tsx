"use client";

import { CheckCircle2, CircleSlash, Database, Search, Shield, X, XCircle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Badge, Card, cx, Empty, ErrorNote, KV, PageHeader, Segmented, StatusBadge } from "@/components/ui";
import { fmtMs, fmtPct, fmtUsd, timeAgo, useApi } from "@/lib/api";
import type { EvalRow, LLMCallRow, SpanRow, TraceRow } from "@/lib/types";

const FILTERS = [
  { value: "all", label: "All" },
  { value: "ungrounded", label: "Ungrounded" },
  { value: "cache", label: "Cache hits" },
  { value: "blocked", label: "Blocked" },
  { value: "error", label: "Errors" },
  { value: "gateway", label: "Gateway API" },
] as const;
type Filter = (typeof FILTERS)[number]["value"];

const FILTER_QUERY: Record<Filter, string> = {
  all: "",
  ungrounded: "&grounded=false",
  cache: "&cache=exact",
  blocked: "&status=blocked",
  error: "&status=degraded",
  gateway: "&route=gateway",
};

function TraceStatus({ t }: { t: TraceRow }) {
  if (t.status === "blocked") return <Badge><Shield className="h-3 w-3" /> blocked</Badge>;
  if (t.status === "error" || t.status === "degraded") return <StatusBadge status="critical" label={t.status} />;
  if (t.cache_status !== "miss") return <Badge><Database className="h-3 w-3" /> {t.cache_status}</Badge>;
  if (t.abstained) return <Badge><CircleSlash className="h-3 w-3" /> abstained</Badge>;
  if (t.grounded === false) return <Badge><XCircle className="h-3 w-3 text-crit-ink" /> ungrounded</Badge>;
  if (t.grounded) return <Badge><CheckCircle2 className="h-3 w-3 text-good-ink" /> grounded</Badge>;
  return <Badge>{t.status}</Badge>;
}

export default function TracesPage() {
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const { data, error } = useApi<{ total: number; items: TraceRow[] }>(
    `/api/ops/traces?limit=100${FILTER_QUERY[filter]}${q ? `&q=${encodeURIComponent(q)}` : ""}`,
    5000,
  );

  useEffect(() => {
    const read = () => {
      const id = window.location.hash.replace(/^#/, "");
      setSelected(id || null);
    };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);

  const open = (id: string | null) => {
    window.history.replaceState(null, "", id ? `#${id}` : window.location.pathname);
    setSelected(id);
  };

  return (
    <div>
      <PageHeader
        title="Traces"
        subtitle="One OpenTelemetry trace per request with a span per pipeline stage (gen_ai.* semantic conventions). Click a row for the waterfall."
      >
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-3" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search question or trace id"
            aria-label="Search traces"
            className="w-64 rounded-[8px] border border-line bg-surface py-1.5 pl-8 pr-3 text-sm outline-none placeholder:text-ink-3 focus:border-signal"
          />
        </div>
        <Segmented label="Filter" value={filter} options={[...FILTERS]} onChange={setFilter} />
      </PageHeader>
      <ErrorNote error={error} />
      <div className="grid gap-4">
        <Card title={`${data?.total ?? 0} traces`} className="min-w-0">
          {data && data.items.length === 0 ? (
            <Empty>No traces match. Ask something in Chat or run the traffic simulator.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-ink-2">
                  <tr className="border-b border-line">
                    <th className="py-2 pr-3 font-medium">When</th>
                    <th className="py-2 pr-3 font-medium">Question</th>
                    <th className="py-2 pr-3 font-medium">Outcome</th>
                    <th className="py-2 pr-3 font-medium">Deployment</th>
                    <th className="py-2 pr-3 text-right font-medium">Latency</th>
                    <th className="py-2 pr-3 text-right font-medium">Cost</th>
                    <th className="py-2 font-medium">Prompt</th>
                  </tr>
                </thead>
                <tbody className="tabular">
                  {data?.items.map((t) => (
                    <tr
                      key={t.id}
                      onClick={() => open(t.id)}
                      className={cx(
                        "cursor-pointer border-b border-line hover:bg-surface-2",
                        selected === t.id && "bg-surface-2",
                      )}
                    >
                      <td className="whitespace-nowrap py-2 pr-3 text-ink-2">{timeAgo(t.created_at)}</td>
                      <td className="max-w-80 truncate py-2 pr-3 text-ink" title={t.query_text}>
                        {t.query_text || <span className="text-ink-3">(not captured)</span>}
                      </td>
                      <td className="py-2 pr-3">
                        <TraceStatus t={t} />
                      </td>
                      <td className="whitespace-nowrap py-2 pr-3 text-ink-2">
                        {t.deployment ?? "–"}
                        {t.fallback_used && <span className="ml-1 text-ink-3">(fallback)</span>}
                      </td>
                      <td className="py-2 pr-3 text-right text-ink">{fmtMs(t.latency_ms)}</td>
                      <td className="py-2 pr-3 text-right text-ink">{fmtUsd(t.cost_usd)}</td>
                      <td className="py-2 text-ink-2">
                        {t.prompt_version ?? "–"}
                        {t.canary && <span className="ml-1 text-ink">canary</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
        {selected && (
          <>
            <div className="fade-in fixed inset-0 z-40 bg-black/55" onClick={() => open(null)} aria-hidden />
            <aside
              aria-label="Trace detail"
              className="drawer-in fixed inset-y-2 right-2 z-50 border border-line bg-surface w-[calc(100%-1rem)] max-w-4xl overflow-y-auto rounded-[10px] p-4 sm:p-5"
            >
              <TraceDetail id={selected} onClose={() => open(null)} />
            </aside>
          </>
        )}
      </div>
    </div>
  );
}

const KIND_COLORS: { match: RegExp; label: string; color: string }[] = [
  { match: /^chat |^gateway\./, label: "LLM / gateway", color: "#338ced" },
  { match: /^retrieval|^context|^confidence/, label: "Retrieval", color: "#00a888" },
  { match: /^guardrail/, label: "Guardrails", color: "#9887ef" },
  { match: /^cache/, label: "Cache", color: "#d28e05" },
  { match: /^eval/, label: "Evaluation", color: "#e24d8b" },
];
const kindOf = (name: string) => KIND_COLORS.find((k) => k.match.test(name)) ?? { label: "Request / HTTP", color: "#8b97a5" };

interface Detail {
  trace: TraceRow;
  spans: SpanRow[];
  llm_calls: LLMCallRow[];
  evals: EvalRow[];
}

function TraceDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const { data, error } = useApi<Detail>(`/api/ops/traces/${id}`);
  const [spanId, setSpanId] = useState<string | null>(null);

  const rows = useMemo(() => {
    if (!data?.spans.length) return [];
    const byId = new Map(data.spans.map((s) => [s.span_id, s]));
    const depth = (s: SpanRow): number => {
      let d = 0;
      let cur = s;
      while (cur.parent_id && byId.has(cur.parent_id) && d < 12) {
        cur = byId.get(cur.parent_id)!;
        d += 1;
      }
      return d;
    };
    const t0 = Math.min(...data.spans.map((s) => Date.parse(s.start_time)));
    const t1 = Math.max(...data.spans.map((s) => Date.parse(s.end_time)));
    const total = Math.max(1, t1 - t0);
    return data.spans
      .filter((s) => !s.name.startsWith("fastapi."))
      .map((s) => ({
        span: s,
        depth: depth(s),
        left: ((Date.parse(s.start_time) - t0) / total) * 100,
        width: Math.max(0.6, (s.duration_ms / total) * 100),
      }));
  }, [data]);

  if (error) return <Card title="Trace"><p className="text-xs text-crit-ink">{error}</p></Card>;
  if (!data) return <Card title="Trace"><p className="text-xs text-ink-2">Loading…</p></Card>;
  const t = data.trace;
  const local = data.evals.find((e) => e.evaluator === "local_support");
  const judge = data.evals.find((e) => e.evaluator === "llm_judge");
  const claims = (local?.details.claims ?? []) as {
    text: string;
    supported: boolean;
    unsupported_numbers: string[];
    unsupported_entities?: string[];
  }[];
  const sel = rows.find((r) => r.span.span_id === spanId)?.span;

  return (
    <div className="min-w-0 space-y-4">
      <Card
        title={<span className="font-mono text-xs text-ink-2">trace {t.id}</span>}
        subtitle={t.query_text}
        action={
          <button onClick={onClose} aria-label="Close" className="rounded p-1 text-ink-2 hover:bg-surface-3 hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        }
      >
        <div className="mb-3 flex flex-wrap gap-1.5">
          <TraceStatus t={t} />
          {t.deployment && <Badge>{t.deployment}</Badge>}
          {t.prompt_version && <Badge tone={t.canary ? "accent" : "neutral"}>prompt {t.prompt_version}{t.canary ? " · canary" : ""}</Badge>}
          {t.complexity != null && <Badge>complexity {t.complexity.toFixed(2)}</Badge>}
          {t.fallback_used && <Badge tone="outline">fallback after {t.attempts} attempts</Badge>}
          {t.guardrail_flags.map((f) => <Badge key={f} tone="outline">{f}</Badge>)}
          <Badge>L{t.degradation_level}</Badge>
        </div>
        <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-2">
          {KIND_COLORS.concat([{ match: /x/, label: "Request / HTTP", color: "#8b97a5" }]).map((k) => (
            <span key={k.label} className="inline-flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-[8px]" style={{ background: k.color }} /> {k.label}
            </span>
          ))}
        </div>
        <div className="space-y-[3px]" role="list" aria-label="Span waterfall">
          {rows.map(({ span, depth, left, width }) => {
            const kind = kindOf(span.name);
            return (
              <button
                key={span.span_id}
                role="listitem"
                onClick={() => setSpanId(span.span_id)}
                title={`${span.name}: ${fmtMs(span.duration_ms)}`}
                className={cx(
                  "grid w-full grid-cols-[minmax(0,210px)_minmax(0,1fr)_64px] items-center gap-2 rounded px-1 py-0.5 text-left text-[11px] hover:bg-surface-2",
                  spanId === span.span_id && "bg-surface-3",
                )}
              >
                <span className="truncate text-ink" style={{ paddingLeft: depth * 10 }}>
                  {span.status === "error" && <XCircle className="mr-1 inline h-3 w-3 text-crit-ink" />}
                  {span.name}
                </span>
                <span className="relative h-3.5">
                  <span
                    className="absolute top-0 h-full rounded-[8px]"
                    style={{ left: `${left}%`, width: `${width}%`, background: kind.color }}
                  />
                </span>
                <span className="tabular text-right text-ink-2">{fmtMs(span.duration_ms)}</span>
              </button>
            );
          })}
        </div>
      </Card>
      {sel && (
        <Card title={`Span · ${sel.name}`} subtitle={`${fmtMs(sel.duration_ms)} · ${sel.status}`}>
          <div className="max-h-72 overflow-y-auto">
            {Object.entries(sel.attributes).map(([k, v]) => (
              <KV key={k} k={k} v={<span className="font-mono text-[11px]">{Array.isArray(v) ? v.join(", ") : String(v)}</span>} />
            ))}
            {sel.events.map((e, i) => (
              <KV key={i} k={`event · ${e.name}`} v={JSON.stringify(e.attributes)} />
            ))}
          </div>
        </Card>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Cost ledger" subtitle="Every provider call, including failures and guard/judge calls">
          {data.llm_calls.length === 0 ? (
            <p className="text-xs text-ink-2">No provider calls (cache hit, gate, or block).</p>
          ) : (
            <table className="w-full text-xs tabular">
              <tbody>
                {data.llm_calls.map((c) => (
                  <tr key={c.id} className="border-b border-line">
                    <td className="py-1.5 pr-2 text-ink">{c.purpose}</td>
                    <td className="py-1.5 pr-2 text-ink-2">{c.deployment}</td>
                    <td className="py-1.5 pr-2 text-ink-2">{c.status}</td>
                    <td className="py-1.5 pr-2 text-right text-ink-2">
                      {c.input_tokens}/{c.cached_tokens}/{c.output_tokens}
                    </td>
                    <td className="py-1.5 text-right text-ink">{fmtUsd(c.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title="Evaluations" subtitle="Tier-1 local verifier and (sampled) tier-2 LLM judge">
          <KV k="Local groundedness" v={local ? `${fmtPct(local.score, 0)} ${local.passed ? "pass" : "fail"}` : "–"} />
          <KV
            k="LLM judge"
            v={judge ? `${String(judge.details.groundedness)}/5 · ${judge.passed ? "pass" : "fail"}` : "not sampled"}
          />
          {judge && <p className="mt-1 text-[11px] text-ink-2">{String(judge.details.reason ?? "")}</p>}
          <ul className="mt-2 space-y-1.5">
            {claims.map((c, i) => (
              <li key={i} className="flex gap-1.5 text-[11px]">
                {c.supported ? (
                  <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-good-ink" />
                ) : (
                  <XCircle className="mt-0.5 h-3 w-3 shrink-0 text-crit-ink" />
                )}
                <span className="text-ink-2">
                  {c.text}
                  {[...(c.unsupported_numbers ?? []), ...(c.unsupported_entities ?? [])].length > 0 && (
                    <span className="text-ink">
                      {" "}
                      (not in sources: {[...(c.unsupported_numbers ?? []), ...(c.unsupported_entities ?? [])].join(", ")})
                    </span>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      </div>
      {t.answer_text && (
        <Card title="Answer (as stored, redacted per capture policy)">
          <p className="whitespace-pre-wrap text-xs text-ink-2">{t.answer_text}</p>
        </Card>
      )}
    </div>
  );
}
