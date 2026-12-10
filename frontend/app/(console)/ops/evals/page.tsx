"use client";

import { XCircle } from "lucide-react";
import { BarList, Columns, SERIES } from "@/components/charts";
import { Card, Empty, ErrorNote, KV, PageHeader, Stat, StatusBadge } from "@/components/ui";
import { fmtPct, timeAgo, useApi } from "@/lib/api";

interface Evals {
  local: { n: number; pass_rate: number | null; histogram: { bucket: string; count: number }[] };
  judge: {
    n: number;
    pass_rate: number | null;
    avg_groundedness: number | null;
    recent: { trace_id: string; created_at: string; groundedness: number; relevance: number; reason: string; local_passed: boolean }[];
  };
  calibration: {
    n: number;
    accuracy: number;
    kappa: number | null;
    both_pass: number;
    both_fail: number;
    local_pass_judge_fail: number;
    local_fail_judge_pass: number;
  };
  by_prompt_version: { version: string; answers: number; grounded: number; pass_rate: number | null; avg_groundedness: number | null }[];
  unsupported_claims: { trace_id: string; claim: string; unsupported_numbers: string[] | null; semantic: number; lexical: number }[];
  worker: Record<string, number | boolean>;
}

function kappaLabel(k: number | null): string {
  if (k == null) return "not enough pairs";
  if (k > 0.8) return "almost perfect agreement";
  if (k > 0.6) return "substantial agreement";
  if (k > 0.4) return "moderate agreement";
  if (k > 0.2) return "fair agreement";
  return "slight agreement";
}

export default function EvalsPage() {
  const { data, error } = useApi<Evals>("/api/ops/evals?window=7d", 8000);
  const c = data?.calibration;
  return (
    <div>
      <PageHeader
        title="Evaluations"
        subtitle="Tiered evaluation. Tier 1 is a free local verifier (cross-encoder + lexical + numeric checks) on 100% of answers. Tier 2 is a sampled LLM judge that only runs when there is spare quota. Their agreement (Cohen's κ) shows whether the free tier can be trusted."
      />
      <ErrorNote error={error} />
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Tier-1 pass rate" value={fmtPct(data?.local.pass_rate)} hint={`${data?.local.n ?? 0} answers · zero quota`} />
          <Stat label="LLM-judge pass rate" value={fmtPct(data?.judge.pass_rate)} hint={`${data?.judge.n ?? 0} sampled · ${data?.worker.deferred ?? 0} deferred for quota`} />
          <Stat label="Cohen's κ (tier 1 vs judge)" value={c?.kappa == null ? "–" : c.kappa.toFixed(2)} hint={kappaLabel(c?.kappa ?? null)} />
          <Stat label="Raw agreement" value={fmtPct(c?.accuracy)} hint={`${c?.n ?? 0} paired verdicts`} />
        </div>
        <div className="grid gap-4 xl:grid-cols-3">
          <Card title="Tier-1 groundedness scores" subtitle="Distribution of per-answer support scores">
            <Columns data={data?.local.histogram ?? []} xKey="bucket" yKey="count" label="Answers" />
          </Card>
          <Card title="Calibration matrix" subtitle="Local verdict vs. LLM judge on the same answers">
            {!c || c.n === 0 ? (
              <Empty>Judge results appear as sampled answers are evaluated.</Empty>
            ) : (
              <div className="grid grid-cols-[auto_1fr_1fr] gap-1 text-center text-xs tabular">
                <span />
                <span className="py-1 text-ink-2">judge pass</span>
                <span className="py-1 text-ink-2">judge fail</span>
                <span className="px-2 py-3 text-left text-ink-2">local pass</span>
                <span className="rounded-[8px] bg-signal-dim py-3 text-base font-semibold">{c.both_pass}</span>
                <span className="rounded-[8px] bg-surface-3 py-3 text-base font-semibold">{c.local_pass_judge_fail}</span>
                <span className="px-2 py-3 text-left text-ink-2">local fail</span>
                <span className="rounded-[8px] bg-surface-3 py-3 text-base font-semibold">{c.local_fail_judge_pass}</span>
                <span className="rounded-[8px] bg-signal-dim py-3 text-base font-semibold">{c.both_fail}</span>
              </div>
            )}
          </Card>
          <Card title="Pass rate by prompt version">
            <BarList
              rows={(data?.by_prompt_version ?? []).map((v) => ({
                key: v.version,
                label: v.version,
                value: v.pass_rate ?? 0,
                sub: `${v.grounded}/${v.answers}`,
              }))}
              format={(v) => fmtPct(v, 0)}
              color={SERIES[2]}
            />
          </Card>
        </div>
        <div className="grid gap-4 xl:grid-cols-2">
          <Card title="Unsupported claims" subtitle="Sentences the verifier could not ground: the raw material for prompt and retrieval fixes">
            {!data?.unsupported_claims.length ? (
              <Empty>No unsupported claims in this window.</Empty>
            ) : (
              <ul className="space-y-2">
                {data.unsupported_claims.map((u, i) => (
                  <li key={i} className="flex gap-2 text-xs">
                    <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-crit-ink" />
                    <div>
                      <p className="text-ink">{u.claim}</p>
                      <p className="text-[11px] text-ink-2">
                        semantic {fmtPct(u.semantic, 0)} · lexical {fmtPct(u.lexical, 0)}
                        {u.unsupported_numbers?.length ? ` · numbers not in context: ${u.unsupported_numbers.join(", ")}` : ""}
                        {" · "}
                        <a className="underline-offset-2 hover:underline" href={`/ops/traces#${u.trace_id}`}>
                          trace
                        </a>
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Recent LLM-judge verdicts">
            {!data?.judge.recent.length ? (
              <Empty>The judge runs on a sample of answers when quota headroom allows.</Empty>
            ) : (
              <ul className="space-y-2.5">
                {data.judge.recent.map((j) => (
                  <li key={j.trace_id} className="text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge status={j.groundedness >= 4 ? "good" : "critical"} label={`groundedness ${j.groundedness}/5`} />
                      <span className="text-ink-2">relevance {j.relevance}/5</span>
                      <span className="text-ink-3">local {j.local_passed ? "pass" : "fail"} · {timeAgo(j.created_at)}</span>
                    </div>
                    <p className="mt-1 text-ink-2">{j.reason}</p>
                  </li>
                ))}
              </ul>
            )}
            {data && (
              <div className="mt-3 border-t border-line pt-2">
                <KV k="Worker queue" v={String(data.worker.queue)} />
                <KV k="Judged / deferred / dropped" v={`${data.worker.judged} / ${data.worker.deferred} / ${data.worker.dropped}`} />
                <KV k="Paused by degradation ladder" v={data.worker.paused ? "yes" : "no"} />
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
