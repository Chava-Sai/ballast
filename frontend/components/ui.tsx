"use client";

import { AlertOctagon, AlertTriangle, CheckCircle2, CircleDashed, Info } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { IndeterminateBar, Skeleton } from "./loaders";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

export function PageHeader({
  title,
  subtitle,
  children,
  loading,
}: {
  title: string;
  subtitle?: ReactNode;
  children?: ReactNode;
  loading?: boolean;
}) {
  return (
    <div className="mb-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-balance text-[30px] font-semibold leading-tight tracking-[-0.025em] text-ink">{title}</h1>
          {subtitle && <p className="mt-2 max-w-[70ch] text-[15px] leading-relaxed text-ink-2">{subtitle}</p>}
        </div>
        {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
      </div>
      <div className="mt-4 h-0.5">{loading && <IndeterminateBar />}</div>
    </div>
  );
}

export function Card({
  title,
  subtitle,
  action,
  children,
  className,
  dim,
  interactive,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  dim?: boolean;
  interactive?: boolean;
}) {
  return (
    <section
      className={cx(
        "rounded-[10px] border border-line bg-surface p-5 transition-opacity duration-200",
        dim && "opacity-60",
        interactive && "lift",
        className,
      )}
    >
      {(title || action) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            {title && <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-ink">{title}</h2>}
            {subtitle && <p className="mt-1 text-[13px] leading-relaxed text-ink-2">{subtitle}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({
  label,
  value,
  hint,
  status,
  loading,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  status?: Status;
  loading?: boolean;
}) {
  return (
    <div className="rounded-[10px] border border-line bg-surface px-4 py-3.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] font-medium text-ink-2">{label}</span>
        {status && <StatusIcon status={status} />}
      </div>
      {loading ? (
        <>
          <Skeleton className="mt-2.5 h-8 w-28" />
          <Skeleton className="mt-2 h-3 w-32" />
        </>
      ) : (
        <>
          <div className="tabular mt-1.5 text-[26px] font-semibold leading-tight tracking-[-0.02em] text-ink">{value}</div>
          {hint && <div className="mt-2 truncate text-xs text-ink-2">{hint}</div>}
        </>
      )}
    </div>
  );
}

export type Status = "good" | "warning" | "serious" | "critical" | "neutral";

const STATUS_META: Record<Status, { color: string; label: string; Icon: typeof CheckCircle2 }> = {
  good: { color: "text-good-ink", label: "Healthy", Icon: CheckCircle2 },
  warning: { color: "text-warn", label: "Warning", Icon: AlertTriangle },
  serious: { color: "text-serious", label: "Degraded", Icon: AlertTriangle },
  critical: { color: "text-crit-ink", label: "Critical", Icon: AlertOctagon },
  neutral: { color: "text-ink-3", label: "Info", Icon: Info },
};

export function StatusIcon({ status }: { status: Status }) {
  const { color, Icon, label } = STATUS_META[status];
  return <Icon aria-label={label} className={cx("h-4 w-4 shrink-0", color)} />;
}

/** Status is always icon + label, never color alone. */
export function StatusBadge({ status, label }: { status: Status; label?: string }) {
  const { color, Icon } = STATUS_META[status];
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-line bg-surface-2 px-2.5 py-1 text-xs leading-none text-ink">
      <Icon className={cx("h-3.5 w-3.5", color)} />
      {label ?? STATUS_META[status].label}
    </span>
  );
}

export function Badge({
  children,
  tone = "neutral",
  title,
}: {
  children: ReactNode;
  tone?: "neutral" | "accent" | "outline" | "sand";
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cx(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium",
        tone === "neutral" && "bg-surface-3 text-ink-2",
        tone === "accent" && "bg-pale/12 text-pale",
        tone === "outline" && "border border-line-strong text-ink-2",
        tone === "sand" && "bg-pale/12 text-pale",
      )}
    >
      {children}
    </span>
  );
}

export function Button({
  variant = "secondary",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" | "ghost" }) {
  return (
    <button
      {...props}
      className={cx(
        "pressable inline-flex min-h-9 items-center justify-center gap-1.5 rounded-[8px] px-4 text-sm font-medium [@media(pointer:coarse)]:min-h-11 disabled:cursor-not-allowed",
        variant === "primary" && "bg-signal text-plane hover:bg-signal-strong disabled:bg-surface-3 disabled:text-ink-3",
        variant === "secondary" && "border border-line-strong bg-surface-2 text-ink hover:bg-surface-3",
        variant === "danger" && "border border-crit/50 bg-crit/15 text-ink hover:bg-crit/25",
        variant === "ghost" && "text-ink-2 hover:bg-surface-2 hover:text-ink",
        variant !== "primary" && "disabled:opacity-45",
        className,
      )}
    />
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex flex-wrap rounded-[9px] border border-line bg-surface p-1">
      {options.map((o) => (
        <button
          key={o.value}
          role="radio"
          aria-checked={value === o.value}
          onClick={() => onChange(o.value)}
          className={cx(
            "pressable rounded-[6px] px-3 py-1 text-xs font-medium",
            value === o.value ? "bg-surface-3 text-ink" : "text-ink-2 hover:text-ink",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Meter: fill carries severity; the track is a darker step of the same hue. */
export function Meter({ value, label, detail }: { value: number; label: string; detail?: string }) {
  const v = Math.max(0, Math.min(1, value));
  const fill = v > 0.35 ? "bg-pale" : v > 0.15 ? "bg-warn" : "bg-crit";
  const track = v > 0.35 ? "bg-line" : v > 0.15 ? "bg-warn/15" : "bg-crit/20";
  return (
    <div>
      <div className="mb-1.5 flex items-baseline justify-between gap-2 text-[11px]">
        <span className="text-ink-2">{label}</span>
        <span className="tabular text-ink">{detail ?? `${Math.round(v * 100)}%`}</span>
      </div>
      <div
        className={cx("h-1.5 w-full overflow-hidden rounded-[1px]", track)}
        role="meter"
        aria-label={label}
        aria-valuenow={Math.round(v * 100)}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={cx("h-full origin-left transition-transform duration-300 ease-[var(--ease-out)]", fill)}
          style={{ transform: `scaleX(${v})` }}
        />
      </div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center justify-center gap-2 rounded-[10px] border border-dashed border-line-strong px-4 py-8 text-center text-sm text-ink-2">
      <CircleDashed className="h-4 w-4 shrink-0" />
      {children}
    </div>
  );
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div role="alert" className="mb-4 flex items-start gap-2 rounded-[10px] border border-crit/40 bg-crit/10 px-3.5 py-2.5 text-sm text-ink">
      <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0 text-crit-ink" />
      <span>
        Can&apos;t reach the Ballast API ({error}). Start it with <code className="font-mono text-xs">make backend</code> and
        this page will reconnect on its own.
      </span>
    </div>
  );
}

export function KV({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5 text-xs">
      <span className="text-ink-2">{k}</span>
      <span className="tabular text-right text-ink">{v}</span>
    </div>
  );
}

export const severityStatus = (s: string): Status =>
  s === "critical" ? "critical" : s === "warning" ? "warning" : "neutral";
