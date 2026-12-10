"use client";

import { Copy, KeyRound, Trash2, Zap } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, cx, Empty, ErrorNote, PageHeader, Segmented, StatusBadge, severityStatus } from "@/components/ui";
import { fmtUsd, sendJson, timeAgo, useApi } from "@/lib/api";
import type { DecisionRow, LiveState } from "@/lib/types";

interface KeyRow {
  id: string;
  name: string;
  prefix: string;
  daily_budget_usd: number;
  rpm_limit: number;
  active: boolean;
  spend_today_usd: number;
}

const KINDS = [
  { value: "", label: "All" },
  { value: "canary", label: "Canary" },
  { value: "degradation", label: "Degradation" },
  { value: "breaker", label: "Breakers" },
  { value: "slo", label: "SLO alerts" },
  { value: "cache", label: "Cache" },
  { value: "guardrail", label: "Guardrails" },
  { value: "chaos", label: "Chaos" },
] as const;

export default function ControlPage() {
  const [kind, setKind] = useState<string>("");
  const decisions = useApi<DecisionRow[]>(`/api/ops/decisions?limit=150${kind ? `&kind=${kind}` : ""}`, 4000);
  const live = useApi<LiveState>("/api/ops/live", 3000);
  const keys = useApi<KeyRow[]>("/api/keys", 10000);
  const [newKey, setNewKey] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const providers = live.data ? live.data.gateway.breakers.map((b) => b.provider) : [];

  async function chaos(provider: string, patch: Record<string, unknown>) {
    const current = live.data?.chaos[provider] ?? { error_rate: 0, extra_latency_ms: 0, outage: false, force_rate_limit: false };
    try {
      await sendJson("/api/ops/chaos", "POST", { provider, ...current, ...patch });
      await live.reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div>
      <PageHeader
        title="Decisions & chaos"
        subtitle="The Decision Log is the audit trail of the control plane: every rollback, breaker trip, degradation step, invalidation and alert, with the evidence behind it. Use fault injection to watch it react."
      />
      <ErrorNote error={decisions.error} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <Card title="Decision log" action={<Segmented label="Kind" value={kind} options={[...KINDS]} onChange={setKind} />}>
          {!decisions.data?.length ? (
            <Empty>No decisions yet.</Empty>
          ) : (
            <ol className="relative space-y-3 border-l border-line pl-4">
              {decisions.data.map((d) => (
                <li key={d.id} className="text-xs">
                  <span
                    className={cx(
                      "absolute -left-[5px] mt-1.5 h-2.5 w-2.5 rounded-full border-2 border-surface",
                      d.severity === "critical" ? "bg-crit" : d.severity === "warning" ? "bg-warn" : "bg-axis",
                    )}
                  />
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={severityStatus(d.severity)} label={d.kind} />
                    <span className="text-[10px] text-ink-3">
                      {timeAgo(d.created_at)} · {d.actor}
                    </span>
                  </div>
                  <p className="mt-1 text-ink">{d.summary}</p>
                  {Object.keys(d.details).length > 0 && (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-[11px] text-ink-3 hover:text-ink-2">evidence</summary>
                      <pre className="mt-1 max-h-56 overflow-auto rounded-[8px] bg-plane p-2 font-mono text-[10px] text-ink-2">
                        {JSON.stringify(d.details, null, 2)}
                      </pre>
                    </details>
                  )}
                </li>
              ))}
            </ol>
          )}
        </Card>
        <div className="space-y-4">
          <Card title="Fault injection" subtitle="Applied in front of the provider adapter: live or simulated">
            {msg && <p className="mb-2 text-xs text-crit-ink">{msg}</p>}
            <div className="space-y-3">
              {providers.map((p) => {
                const f = live.data?.chaos[p];
                const breaker = live.data?.gateway.breakers.find((b) => b.provider === p);
                return (
                  <div key={p} className="rounded-[8px] border border-line bg-surface-2 p-3">
                    <div className="mb-2 flex items-center justify-between">
                      <span className="text-sm font-medium">{p}</span>
                      {breaker && (
                        <StatusBadge
                          status={breaker.state === "closed" ? "good" : breaker.state === "open" ? "critical" : "warning"}
                          label={`circuit ${breaker.state.replace("_", "-")}${breaker.reopen_in_s ? ` · ${breaker.reopen_in_s}s` : ""}`}
                        />
                      )}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button variant={f?.outage ? "danger" : "secondary"} onClick={() => chaos(p, { outage: !f?.outage })}>
                        <Zap className="h-3.5 w-3.5" /> {f?.outage ? "End outage" : "Outage"}
                      </Button>
                      <Button
                        variant={f?.force_rate_limit ? "danger" : "secondary"}
                        onClick={() => chaos(p, { force_rate_limit: !f?.force_rate_limit })}
                      >
                        {f?.force_rate_limit ? "Stop 429s" : "Force 429s"}
                      </Button>
                      <Button
                        variant={f?.error_rate ? "danger" : "secondary"}
                        onClick={() => chaos(p, { error_rate: f?.error_rate ? 0 : 0.3 })}
                      >
                        {f?.error_rate ? "Stop errors" : "30% 503s"}
                      </Button>
                      <Button
                        variant={f?.extra_latency_ms ? "danger" : "secondary"}
                        onClick={() => chaos(p, { extra_latency_ms: f?.extra_latency_ms ? 0 : 5000 })}
                      >
                        {f?.extra_latency_ms ? "Stop latency" : "+5 s latency"}
                      </Button>
                    </div>
                  </div>
                );
              })}
              <Button variant="ghost" onClick={() => sendJson("/api/ops/chaos", "DELETE").then(() => live.reload())}>
                Clear all faults
              </Button>
            </div>
          </Card>
          <Card title="Degradation override" subtitle={live.data ? `Current: L${live.data.degradation.level} ${live.data.degradation.name}${live.data.degradation.override != null ? " (manual)" : " (automatic)"}` : undefined}>
            <div className="flex flex-wrap gap-2">
              {[0, 1, 2, 3].map((l) => (
                <Button key={l} onClick={() => sendJson("/api/ops/degradation", "POST", { level: l }).then(() => live.reload())}>
                  L{l}
                </Button>
              ))}
              <Button variant="primary" onClick={() => sendJson("/api/ops/degradation", "POST", { level: null }).then(() => live.reload())}>
                Automatic
              </Button>
            </div>
            {live.data && (
              <ul className="mt-2 list-disc pl-4 text-[11px] text-ink-2">
                {live.data.degradation.reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            )}
          </Card>
          <Card
            title="Virtual API keys"
            subtitle="For the OpenAI-compatible /v1/chat/completions gateway: per-key RPM limits and daily budgets"
            action={
              <Button
                onClick={async () => {
                  const k = await sendJson<{ key: string }>("/api/keys", "POST", {
                    name: `demo-${Math.random().toString(36).slice(2, 6)}`,
                    daily_budget_usd: 0.05,
                    rpm_limit: 20,
                  });
                  setNewKey(k.key);
                  await keys.reload();
                }}
              >
                <KeyRound className="h-3.5 w-3.5" /> New key
              </Button>
            }
          >
            {newKey && (
              <div className="mb-3 rounded-[8px] border border-warn/40 bg-warn/10 p-2 text-xs">
                <div className="mb-1 text-ink">Copy it now. It won&apos;t be shown again.</div>
                <div className="flex items-center gap-2">
                  <code className="flex-1 truncate font-mono text-[11px]">{newKey}</code>
                  <button aria-label="Copy key" onClick={() => navigator.clipboard.writeText(newKey)} className="text-ink-2 hover:text-ink">
                    <Copy className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}
            {!keys.data?.length ? (
              <Empty>No keys yet.</Empty>
            ) : (
              <table className="w-full text-xs tabular">
                <tbody>
                  {keys.data.map((k) => (
                    <tr key={k.id} className="border-b border-line">
                      <td className="py-1.5 text-ink">{k.name}</td>
                      <td className="py-1.5 font-mono text-[11px] text-ink-2">{k.prefix}…</td>
                      <td className="py-1.5 text-right text-ink-2">
                        {fmtUsd(k.spend_today_usd)} / {fmtUsd(k.daily_budget_usd)}
                      </td>
                      <td className="py-1.5 text-right text-ink-2">{k.rpm_limit}/min</td>
                      <td className="py-1.5 text-right">
                        {k.active ? (
                          <button
                            aria-label={`Revoke ${k.name}`}
                            onClick={() => sendJson(`/api/keys/${k.id}`, "DELETE").then(() => keys.reload())}
                            className="text-ink-3 hover:text-crit-ink"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        ) : (
                          <Badge>revoked</Badge>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
