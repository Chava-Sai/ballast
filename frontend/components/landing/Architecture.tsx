"use client";

/*
 * Architecture as stacked layers, top (what users touch) to bottom (where data lands), joined by a
 * flowing connector. Each layer lists its real components. The flashlight effect lights the layer
 * borders under the pointer.
 */

import { Flashlight } from "@/components/landing/effects";

const LAYERS: { name: string; tone: string; parts: string[] }[] = [
  { name: "Interface", tone: "#eef2f7", parts: ["Control room (Next.js 16)", "Streaming chat", "OpenAI-compatible /v1/chat/completions", "Virtual API keys"] },
  { name: "Guardrails", tone: "#f87171", parts: ["PII redaction", "Injection heuristics", "Llama Prompt Guard 2", "Document quarantine"] },
  { name: "Cache & retrieval", tone: "#2dd4bf", parts: ["Exact + semantic cache", "Provenance invalidation", "Hybrid search + RRF", "Cross-encoder rerank", "Token-budget packing"] },
  { name: "Gateway", tone: "#60a5fa", parts: ["Header-driven quota", "Complexity routing", "Circuit breakers", "Capability negotiation", "Shadow billing"] },
  { name: "Evaluation & control", tone: "#ffd21f", parts: ["Claim-level verifier", "Sampled LLM judge", "SLO burn rates", "Bayesian canaries", "Degradation ladder"] },
  { name: "Telemetry & storage", tone: "#8b97a8", parts: ["OpenTelemetry gen_ai spans", "Prometheus + Grafana", "Postgres / SQLite", "Qdrant", "Redis"] },
];

export function Architecture() {
  return (
    <div className="relative">
      <span aria-hidden className="absolute bottom-8 left-[19px] top-8 hidden w-px bg-line sm:block">
        <svg className="h-full w-[2px] overflow-visible" preserveAspectRatio="none" viewBox="0 0 2 100">
          <line x1="1" y1="0" x2="1" y2="100" stroke="#ffd21f" strokeOpacity="0.5" strokeWidth="2" className="flow-dash" vectorEffect="non-scaling-stroke" />
        </svg>
      </span>
      <Flashlight className="grid gap-px overflow-hidden rounded-[18px] border border-line sm:ml-10">
        {LAYERS.map((l, i) => (
          <div key={l.name} className="relative grid grid-cols-[minmax(0,1fr)] gap-3 bg-plane px-5 py-4 sm:grid-cols-[11rem_minmax(0,1fr)] sm:items-center sm:gap-6">
            <p className="flex items-center gap-2.5 text-[15px] font-semibold">
              <span aria-hidden className="h-2.5 w-2.5 rounded-full" style={{ background: l.tone }} />
              <span className="font-mono text-[11px] text-ink-3">{String(i + 1).padStart(2, "0")}</span>
              {l.name}
            </p>
            <ul className="flex flex-wrap gap-2">
              {l.parts.map((p) => (
                <li key={p} className="rounded-full border border-line bg-surface px-3 py-1 text-[13px] text-ink-2">
                  {p}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </Flashlight>
    </div>
  );
}
