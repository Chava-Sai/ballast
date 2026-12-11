"use client";

/*
 * Hero graphic: requests travel from "your app" into the Ballast gateway and leave by outcome.
 * Colour carries meaning only: teal = served from cache, blue = model call, amber = fallback on
 * a rate limit, coral = blocked by a guardrail. Pulse frequencies roughly follow real traffic
 * (most repeats hit the cache; few requests need the large model or the fallback).
 * Reduced motion: the network is drawn without moving pulses.
 */

import { useReducedMotion } from "@/components/landing/effects";

const C = { teal: "#2dd4bf", sky: "#60a5fa", amber: "#fbbf24", coral: "#f87171", ink: "#eef2f7", line: "#313a49" };

const CORE = { x: 296, y: 230 };
const OUT = [
  { id: "cache", x: 556, y: 78, color: C.teal, label: "cache hit", note: "~1 ms", every: 1.1 },
  { id: "small", x: 556, y: 184, color: C.sky, label: "gpt-oss-20b", note: "simple", every: 1.6 },
  { id: "large", x: 556, y: 284, color: C.sky, label: "gpt-oss-120b", note: "complex", every: 3.4 },
  { id: "fallback", x: 556, y: 386, color: C.amber, label: "fallback", note: "on a 429", every: 5.2 },
];
const BLOCK = { x: 296, y: 418 };

const curve = (x1: number, y1: number, x2: number, y2: number) => {
  const mx = (x1 + x2) / 2;
  return `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
};

function Pulse({ path, color, dur, begin, r = 3.6 }: { path: string; color: string; dur: number; begin: number; r?: number }) {
  return (
    <g>
      <circle r={r * 2.6} fill={color} opacity={0.18}>
        <animateMotion dur={`${dur}s`} begin={`${-begin}s`} repeatCount="indefinite" path={path} />
      </circle>
      <circle r={r} fill={color}>
        <animateMotion dur={`${dur}s`} begin={`${-begin}s`} repeatCount="indefinite" path={path} />
      </circle>
    </g>
  );
}

export function HeroNetwork() {
  const reduce = useReducedMotion();
  const inPath = curve(96, 230, CORE.x - 64, CORE.y);
  const outPaths = OUT.map((o) => ({ ...o, d: curve(CORE.x + 64, CORE.y, o.x - 70, o.y) }));
  const blockPath = `M${CORE.x},${CORE.y + 42} L${BLOCK.x},${BLOCK.y - 25}`;

  return (
    <svg viewBox="0 0 640 460" className="h-auto w-full" role="img" aria-label="Requests flow from your app into the Ballast gateway, then to the cache, the small or large model, a fallback provider, or are blocked">
      <defs>
        <radialGradient id="core-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#ffd21f" stopOpacity="0.1" />
          <stop offset="100%" stopColor="#ffd21f" stopOpacity="0" />
        </radialGradient>
        <pattern id="hero-dots" width="16" height="16" patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r="1" fill="#ffffff" opacity="0.06" />
        </pattern>
      </defs>
      <rect width="640" height="460" fill="url(#hero-dots)" />

      {/* connectors */}
      <path d={inPath} fill="none" stroke={C.line} strokeWidth="1.5" />
      <path d={inPath} fill="none" stroke={C.ink} strokeOpacity="0.35" strokeWidth="1.5" className="flow-dash" />
      {outPaths.map((o) => (
        <g key={o.id}>
          <path d={o.d} fill="none" stroke={C.line} strokeWidth="1.5" />
          <path d={o.d} fill="none" stroke={o.color} strokeOpacity="0.45" strokeWidth="1.5" className="flow-dash" />
        </g>
      ))}
      <path d={blockPath} fill="none" stroke={C.line} strokeWidth="1.5" />
      <path d={blockPath} fill="none" stroke={C.coral} strokeOpacity="0.45" strokeWidth="1.5" className="flow-dash" />

      {/* pulses */}
      {!reduce && (
        <g>
          {[0, 0.45, 0.9, 1.35].map((b) => (
            <Pulse key={b} path={inPath} color={C.ink} dur={1.8} begin={b} r={3} />
          ))}
          {outPaths.map((o) => [0, o.every / 2].map((b) => <Pulse key={`${o.id}-${b}`} path={o.d} color={o.color} dur={o.every} begin={b + 0.3} />))}
          <Pulse path={blockPath} color={C.coral} dur={4.8} begin={1.2} />
        </g>
      )}

      {/* your app */}
      <g>
        <rect x="16" y="203" width="80" height="54" rx="11" fill="#10141b" stroke={C.line} />
        <text x="56" y="227" textAnchor="middle" fontSize="13.5" fill={C.ink} fontFamily="var(--font-geist)">Your</text>
        <text x="56" y="244" textAnchor="middle" fontSize="13.5" fill={C.ink} fontFamily="var(--font-geist)">app</text>
      </g>

      {/* the gateway */}
      <circle cx={CORE.x} cy={CORE.y} r="92" fill="url(#core-glow)" />
      <rect x={CORE.x - 70} y={CORE.y - 48} width="140" height="96" rx="22" fill="none" stroke="#ffd21f" strokeOpacity="0.14" />
      <rect x={CORE.x - 64} y={CORE.y - 42} width="128" height="84" rx="18" fill="#10141b" stroke="#ffd21f" strokeOpacity="0.55" />
      <g transform={`translate(${CORE.x - 13} ${CORE.y - 30})`}>
        <rect width="26" height="26" rx="6.5" fill="#2c3540" />
        <rect x="8.1" y="6.5" width="9.8" height="2.8" rx="1.4" fill="#dce7f0" />
        <rect x="6.5" y="11.4" width="13" height="2.8" rx="1.4" fill="#dce7f0" />
        <rect x="4.9" y="16.2" width="16.2" height="3.7" rx="1.8" fill="#ffd21f" />
      </g>
      <text x={CORE.x} y={CORE.y + 24} textAnchor="middle" fontSize="14.5" fontWeight="600" fill={C.ink} fontFamily="var(--font-geist)">Ballast gateway</text>

      {/* outcomes */}
      {OUT.map((o) => (
        <g key={o.id}>
          <rect x={o.x - 70} y={o.y - 25} width="140" height="50" rx="11" fill="#10141b" stroke={o.color} strokeOpacity="0.55" />
          <circle cx={o.x - 52} cy={o.y} r="4.5" fill={o.color} />
          <text x={o.x - 40} y={o.y - 3} fontSize="14" fill={C.ink} fontFamily="var(--font-geist)">{o.label}</text>
          <text x={o.x - 40} y={o.y + 13} fontSize="11.5" fill="#8b97a8" fontFamily="var(--font-geist-mono), ui-monospace, monospace">{o.note}</text>
        </g>
      ))}
      <g>
        <rect x={BLOCK.x - 62} y={BLOCK.y - 25} width="124" height="46" rx="11" fill="#10141b" stroke={C.coral} strokeOpacity="0.55" />
        <circle cx={BLOCK.x - 44} cy={BLOCK.y - 2} r="4.5" fill={C.coral} />
        <text x={BLOCK.x - 32} y={BLOCK.y - 5} fontSize="14" fill={C.ink} fontFamily="var(--font-geist)">blocked</text>
        <text x={BLOCK.x - 32} y={BLOCK.y + 11} fontSize="11.5" fill="#8b97a8" fontFamily="var(--font-geist-mono), ui-monospace, monospace">injection</text>
      </g>
    </svg>
  );
}
