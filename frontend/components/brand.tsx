/**
 * Ballast mark: three stacked bars on a slate tile, widening toward the base, with the heaviest
 * bar in Sun Yellow. It reads as ballast (weight low down keeps a vessel upright) and as stacked
 * layers of a request pipeline. Works from 16px favicons to the nav.
 */
export function BallastMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <rect width="32" height="32" rx="8" fill="#2c3540" />
      <rect x="0.5" y="0.5" width="31" height="31" rx="7.5" fill="none" stroke="#ffffff" strokeOpacity="0.12" />
      <rect x="10" y="8" width="12" height="3.5" rx="1.75" fill="#dce7f0" />
      <rect x="8" y="14" width="16" height="3.5" rx="1.75" fill="#dce7f0" />
      <rect x="6" y="20" width="20" height="4.5" rx="2.25" fill="#ffd21f" />
    </svg>
  );
}

/** Mark + wordmark. */
export function BallastLogo({ tone = "light", className }: { tone?: "light" | "dark"; className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className ?? ""}`}>
      <BallastMark className="h-8 w-8" />
      <span className={`text-[20px] font-semibold tracking-[-0.02em] ${tone === "light" ? "text-ink" : "text-storm"}`}>
        Ballast
      </span>
    </span>
  );
}
