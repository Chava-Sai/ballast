"use client";

import { GitBranch, Play, RotateCcw } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorNote, KV, Meter, PageHeader, StatusBadge, severityStatus } from "@/components/ui";
import { fmtMs, fmtPct, sendJson, timeAgo, useApi } from "@/lib/api";
import type { CanaryAnalysis, CanaryArm, DecisionRow } from "@/lib/types";

interface Version {
  id: string;
  name: string;
  version: string;
  system: string;
  notes: string;
  status: string;
  created_at: string;
}

interface PromptsResp {
  versions: Version[];
  stable: Record<string, string>;
  active_rollouts: Record<string, { id: string; stable: string; canary: string; weight: number }>;
  rollout_history: { id: string; prompt_name: string; stable_version: string; canary_version: string; status: string; started_at: string; ended_at: string | null; canary_weight: number }[];
  analysis: Record<string, CanaryAnalysis>;
}

const STATUS_TONE: Record<string, "good" | "warning" | "critical" | "neutral"> = {
  stable: "good",
  canary: "warning",
  rolled_back: "critical",
  available: "neutral",
};

function Arm({ arm, label }: { arm: CanaryArm; label: string }) {
  return (
    <div className="rounded-[8px] border border-line bg-surface-2 p-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs text-ink-2">{label}</span>
        <Badge>{arm.version}</Badge>
      </div>
      <div className="text-2xl font-semibold">{fmtPct(arm.pass_rate, 0)}</div>
      <div className="text-[11px] text-ink-2">
        grounded {arm.passed}/{arm.n} · errors {arm.errors}/{arm.requests} · p95 {fmtMs(arm.p95_latency_ms)}
      </div>
    </div>
  );
}

export default function PromptsPage() {
  const { data, error, reload } = useApi<PromptsResp>("/api/prompts", 4000);
  const decisions = useApi<DecisionRow[]>("/api/ops/decisions?kind=canary&limit=20", 5000).data;
  const [version, setVersion] = useState("v3-elaborate");
  const [weight, setWeight] = useState(0.25);
  const [msg, setMsg] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  const rollout = data?.active_rollouts["rag-answer"];
  const analysis = data?.analysis["rag-answer"];

  async function start() {
    setMsg(null);
    try {
      await sendJson("/api/prompts/rag-answer/rollouts", "POST", { version, weight });
      setMsg(`Canary ${version} started at ${Math.round(weight * 100)}% traffic. The control loop will promote or roll it back.`);
      await reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    }
  }

  async function finish(outcome: string) {
    await sendJson("/api/prompts/rag-answer/rollouts/finish", "POST", { outcome }).catch(() => undefined);
    await reload();
  }

  const candidates = (data?.versions ?? []).filter((v) => v.status !== "stable" && v.status !== "canary");

  return (
    <div>
      <PageHeader
        title="Prompts & canary rollouts"
        subtitle="Progressive delivery for prompts: a new version takes a slice of live traffic, and a Bayesian comparison of groundedness and error rates steps it up (10 → 25 → 50%), promotes it, or rolls it back on its own."
      />
      <ErrorNote error={error} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          <Card
            title="Active rollout"
            action={rollout && <StatusBadge status="warning" label={`${rollout.canary} @ ${Math.round(rollout.weight * 100)}%`} />}
          >
            {!rollout ? (
              <div className="space-y-3">
                <Empty>No canary running. Stable version: {data?.stable["rag-answer"] ?? "–"}</Empty>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="text-xs text-ink-2">
                    Candidate
                    <select
                      value={version}
                      onChange={(e) => setVersion(e.target.value)}
                      className="mt-1 block rounded-[8px] border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
                    >
                      {candidates.map((v) => (
                        <option key={v.id} value={v.version}>
                          {v.version} ({v.status})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="text-xs text-ink-2">
                    Initial traffic
                    <select
                      value={weight}
                      onChange={(e) => setWeight(Number(e.target.value))}
                      className="mt-1 block rounded-[8px] border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
                    >
                      {[0.1, 0.25, 0.5].map((w) => (
                        <option key={w} value={w}>
                          {Math.round(w * 100)}%
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button variant="primary" onClick={start} disabled={!candidates.length}>
                    <Play className="h-3.5 w-3.5" /> Start canary
                  </Button>
                </div>
                <p className="text-[11px] text-ink-3">
                  Tip: <code>v3-elaborate</code> invites the model to add &quot;helpful&quot; details beyond the sources. Start it,
                  run the traffic simulator, and watch the controller roll it back.
                </p>
              </div>
            ) : (
              <div className="space-y-3">
                {analysis ? (
                  <>
                    <div className="grid grid-cols-2 gap-3">
                      <Arm arm={analysis.stable} label="Stable" />
                      <Arm arm={analysis.canary} label="Canary" />
                    </div>
                    <Meter
                      label="P(canary worse than stable by > 5 pts)"
                      value={1 - analysis.p_canary_worse}
                      detail={fmtPct(analysis.p_canary_worse, 1)}
                    />
                    <KV k="Controller verdict" v={<Badge tone="accent">{analysis.decision}</Badge>} />
                    <p className="text-xs text-ink-2">{analysis.reason}</p>
                    <p className="text-[11px] text-ink-3">analysed {timeAgo(analysis.analysed_at)}</p>
                  </>
                ) : (
                  <p className="text-xs text-ink-2">Waiting for the first control-loop analysis…</p>
                )}
                <div className="flex gap-2">
                  <Button variant="secondary" onClick={() => finish("promoted")}>
                    <GitBranch className="h-3.5 w-3.5" /> Promote now
                  </Button>
                  <Button variant="danger" onClick={() => finish("rolled_back")}>
                    <RotateCcw className="h-3.5 w-3.5" /> Roll back now
                  </Button>
                </div>
              </div>
            )}
            {msg && <p className="mt-3 text-xs text-ink-2">{msg}</p>}
          </Card>
          <Card title="Versions" subtitle="Seeded from config/prompts/*.yaml (reviewed in git) and persisted">
            <ul className="divide-y divide-line">
              {(data?.versions ?? []).map((v) => (
                <li key={v.id} className="py-2.5">
                  <button className="flex w-full items-start justify-between gap-3 text-left" onClick={() => setExpanded(expanded === v.id ? null : v.id)}>
                    <div>
                      <div className="text-sm font-medium">{v.name}:{v.version}</div>
                      <p className="mt-0.5 text-xs text-ink-2">{v.notes}</p>
                    </div>
                    <StatusBadge status={STATUS_TONE[v.status] ?? "neutral"} label={v.status.replace("_", " ")} />
                  </button>
                  {expanded === v.id && (
                    <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-[8px] bg-plane p-3 font-mono text-[11px] text-ink-2">
                      {v.system}
                    </pre>
                  )}
                </li>
              ))}
            </ul>
          </Card>
        </div>
        <div className="space-y-4">
          <Card title="Canary decisions">
            {!decisions?.length ? (
              <Empty>No canary activity yet.</Empty>
            ) : (
              <ul className="space-y-2.5">
                {decisions.map((d) => (
                  <li key={d.id} className="text-xs">
                    <div className="flex items-center gap-2">
                      <StatusBadge status={severityStatus(d.severity)} label={d.kind} />
                      <span className="text-[10px] text-ink-3">{timeAgo(d.created_at)} · {d.actor}</span>
                    </div>
                    <p className="mt-1 text-ink">{d.summary}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Rollout history">
            <table className="w-full text-xs">
              <tbody>
                {(data?.rollout_history ?? []).map((r) => (
                  <tr key={r.id} className="border-b border-line">
                    <td className="py-1.5 text-ink">{r.canary_version}</td>
                    <td className="py-1.5 text-ink-2">vs {r.stable_version}</td>
                    <td className="py-1.5 text-ink-2">{Math.round(r.canary_weight * 100)}%</td>
                    <td className="py-1.5 text-right">
                      <StatusBadge
                        status={r.status === "promoted" ? "good" : r.status === "rolled_back" ? "critical" : r.status === "running" ? "warning" : "neutral"}
                        label={r.status.replace("_", " ")}
                      />
                    </td>
                    <td className="py-1.5 text-right text-ink-3">{timeAgo(r.started_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      </div>
    </div>
  );
}
