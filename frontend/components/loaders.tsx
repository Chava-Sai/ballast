"use client";

/*
 * Five loaders chosen from the 20-animation set, each bound to a real pending state:
 *   TextShimmer      retrieval + verification in progress (chat)
 *   TypingDots       evidence ready, waiting for the first token (chat)
 *   Skeleton         a card's first data load
 *   IndeterminateBar a page's first fetch
 *   LivePulse        fires once whenever live data refreshes (never loops on its own)
 */

export function TextShimmer({ children }: { children: string }) {
  return (
    <span className="text-shimmer text-sm font-medium" role="status" aria-live="polite">
      {children}
    </span>
  );
}

export function TypingDots({ label = "Generating answer" }: { label?: string }) {
  return (
    <span className="typing-dots" role="status" aria-label={label}>
      <span />
      <span />
      <span />
    </span>
  );
}

export function Skeleton({ className = "h-4 w-full" }: { className?: string }) {
  return <span aria-hidden className={`skeleton block ${className}`} />;
}

export function SkeletonRows({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className={`h-4 ${["w-full", "w-11/12", "w-4/5", "w-2/3"][i % 4]}`} />
      ))}
    </div>
  );
}

export function IndeterminateBar() {
  return <div className="indeterminate rounded-full" role="progressbar" aria-label="Loading" />;
}

/** Re-keyed on every refresh so the ring plays exactly once per update. */
export function LivePulse({ tick, className = "text-signal" }: { tick: number | string; className?: string }) {
  return <span key={tick} className={`pulse-dot ${className}`} aria-hidden />;
}
