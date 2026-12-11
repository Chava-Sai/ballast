"use client";

/*
 * The closed loop as a flywheel: Observe → Evaluate → Decide → Act → Learn, with a pulse orbiting
 * the ring (one lap ≈ one control-loop tick). Selecting a stage explains it; the panel beside it
 * shows the loop's real recent decisions from the API.
 */

import { CircleAlert, Info, OctagonAlert } from "lucide-react";
import { useMemo, useState } from "react";
import { useReducedMotion } from "@/components/landing/effects";
import { cx } from "@/components/ui";
import { timeAgo, useApi } from "@/lib/api";
import type { DecisionRow } from "@/lib/types";

const STAGES = [
  { name: "Observe", color: "#60a5fa", what: "Every request is a trace: spans for each stage, tokens, cost, cache status, and the provider's rate-limit headers." },
  { name: "Evaluate", color: "#2dd4bf", what: "The local verifier scores every answer claim by claim; a sampled LLM judge calibrates it; SLIs roll up per minute." },
  { name: "Decide", color: "#ffd21f", what: "Multi-window burn rates against error budgets, and a Bayesian test on each canary prompt versus the stable one." },
  { name: "Act", color: "#fbbf24", what: "Roll back a bad prompt, open a circuit breaker and fail over, or step down the degradation ladder to protect quota." },
  { name: "Learn", color: "#f87171", what: "Unanswered questions are clustered into knowledge gaps; every decision is logged with its evidence for review." },
];

const CX = 220;
const CY = 220;
const R = 150;
const pos = (i: number) => {
  const a = -Math.PI / 2 + (i * 2 * Math.PI) / STAGES.length;
  return { x: CX + R * Math.cos(a), y: CY + R * Math.sin(a) };
};
const ring = `M${CX},${CY - R} a${R},${R} 0 1,1 0,${2 * R} a${R},${R} 0 1,1 0,${-2 * R}`;

export function Flywheel() {
  const reduce = useReducedMotion();
  const [active, setActive] = useState(0);
  const { data } = useApi<DecisionRow[]>("/api/ops/decisions?limit=20", 15000);
  const decisions = useMemo(() => (data ?? []).filter((d) => !d.kind.startsWith("system.")).slice(0, 4), [data]);
  const icon = { critical: OctagonAlert, warning: CircleAlert, info: Info } as const;
  const tone = { critical: "text-coral", warning: "text-amber", info: "text-ink-3" } as const;

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] items-center gap-10 lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]">
      <div className="mx-auto w-full max-w-[460px]">
        <svg viewBox="0 0 440 440" className="h-auto w-full" role="group" aria-label="The control loop: observe, evaluate, decide, act, learn">
          <circle cx={CX} cy={CY} r={R} fill="none" stroke="#222935" strokeWidth="2" />
          <path d={ring} fill="none" stroke="#ffd21f" strokeOpacity="0.35" strokeWidth="2" className="flow-dash" />
          <circle cx={CX} cy={CY} r={R - 44} fill="#10141b" stroke="#222935" />
          <text x={CX} y={CY - 10} textAnchor="middle" fontSize="19" fontWeight="600" letterSpacing="-0.02em" fill="#eef2f7" fontFamily="var(--font-geist)">Control loop</text>
          <text x={CX} y={CY + 16} textAnchor="middle" fontSize="11.5" fill="#8b97a8" fontFamily="var(--font-geist-mono), ui-monospace, monospace">
            one lap ≈ one tick
          </text>
          {!reduce && (
            <g>
              <circle r="14" fill="#ffd21f" opacity="0.18">
                <animateMotion dur="10s" repeatCount="indefinite" path={ring} />
              </circle>
              <circle r="5.5" fill="#ffd21f">
                <animateMotion dur="10s" repeatCount="indefinite" path={ring} />
              </circle>
            </g>
          )}
          {STAGES.map((s, i) => {
            const p = pos(i);
            const on = i === active;
            return (
              <g
                key={s.name}
                role="button"
                tabIndex={0}
                aria-pressed={on}
                aria-label={s.name}
                onClick={() => setActive(i)}
                onMouseEnter={() => setActive(i)}
                onFocus={() => setActive(i)}
                onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setActive(i)}
                className="cursor-pointer outline-none"
              >
                <circle cx={p.x} cy={p.y} r={on ? 36 : 32} fill="#0a0d12" stroke={s.color} strokeWidth={on ? 2 : 1.2} strokeOpacity={on ? 1 : 0.6} />
                <text x={p.x} y={p.y + 4} textAnchor="middle" fontSize="12.5" fontWeight={on ? 600 : 500} fill="#eef2f7" fontFamily="var(--font-geist)">
                  {s.name}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div>
        <div className="liquid-glass relative rounded-[18px] p-6">
          <p className="font-mono text-[12px] uppercase tracking-[0.12em]" style={{ color: STAGES[active].color }}>
            {String(active + 1).padStart(2, "0")} · {STAGES[active].name}
          </p>
          <p className="mt-2 text-[17px] leading-[1.6] text-ink">{STAGES[active].what}</p>
        </div>
        <p className="mt-6 text-[13px] text-ink-3">{decisions.length ? "What the loop decided recently" : "Recent decisions appear here once the loop acts"}</p>
        <ul className="mt-2 space-y-2">
          {decisions.map((d) => {
            const Icon = icon[d.severity];
            return (
              <li key={d.id} className="flex items-start gap-3 rounded-[12px] border border-line bg-surface/70 px-4 py-3">
                <Icon size={16} className={cx("mt-0.5 shrink-0", tone[d.severity])} aria-label={d.severity} />
                <p className="min-w-0 flex-1 text-[14px] leading-[1.5] text-ink-2">{d.summary}</p>
                <span className="shrink-0 font-mono text-[11px] text-ink-3">{timeAgo(d.created_at)}</span>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
