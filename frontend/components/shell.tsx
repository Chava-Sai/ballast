"use client";

import {
  Activity,
  BookOpen,
  CircleDollarSign,
  FlaskConical,
  Gauge,
  GitBranch,
  LayoutDashboard,
  Menu,
  MessageSquare,
  MessageSquareHeart,
  Radar,
  ShieldAlert,
  Waypoints,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { FlapText } from "@/components/board/FlapText";
import { GithubStarButton, ReviewPanel, requestReview } from "@/components/review";
import { useApi } from "@/lib/api";
import type { LiveState } from "@/lib/types";
import { useAfter, useBackendStatus } from "@/lib/version";
import { LivePulse } from "./loaders";
import { BallastLogo } from "./brand";
import { cx, StatusBadge, type Status } from "./ui";

export const NAV: { section: string; items: { href: string; label: string; icon: typeof Activity }[] }[] = [
  {
    section: "Assistant",
    items: [
      { href: "/chat", label: "Chat", icon: MessageSquare },
      { href: "/documents", label: "Knowledge base", icon: BookOpen },
    ],
  },
  {
    section: "Control room",
    items: [
      { href: "/ops", label: "Overview", icon: LayoutDashboard },
      { href: "/ops/traces", label: "Traces", icon: Waypoints },
      { href: "/ops/costs", label: "Costs", icon: CircleDollarSign },
      { href: "/ops/slos", label: "SLOs", icon: Gauge },
      { href: "/ops/prompts", label: "Prompts & canary", icon: GitBranch },
      { href: "/ops/evals", label: "Evaluations", icon: FlaskConical },
      { href: "/ops/gaps", label: "Knowledge gaps", icon: Radar },
      { href: "/ops/control", label: "Decisions & chaos", icon: ShieldAlert },
    ],
  },
];

const LEVEL_STATUS: Record<number, Status> = { 0: "good", 1: "warning", 2: "serious", 3: "critical" };

function StatusStrip() {
  const { data, error, version } = useApi<LiveState>("/api/ops/live", 4000);
  const backend = useBackendStatus();
  const slow = useAfter(2500);
  if (backend === "updating") return <StatusBadge status="warning" label="Backend updating…" />;
  if (error && !slow) return <span className="text-xs text-ink-3">Connecting…</span>;
  if (error) return <StatusBadge status="critical" label="API unreachable" />;
  if (!data) return <span className="text-xs text-ink-3">{slow ? "Waking the API from sleep (cold start)…" : "Connecting…"}</span>;
  const level = data.degradation.level;
  const openBreakers = data.gateway.breakers.filter((b) => b.state !== "closed");
  const primary = data.gateway.deployments.filter((d) => d.tier !== "guard" && d.available);
  const tpm = primary.length ? Math.max(...primary.map((d) => d.quota.headroom.tpm)) : 0;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      <span
        className="inline-flex items-center gap-2 rounded-full border border-line bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink"
        title={data.mode === "live" ? "Calling Groq" : "Deterministic simulated provider (no API key)"}
      >
        <LivePulse tick={version} className="text-signal" />
        {data.mode === "live" ? "Live · Groq" : "Simulated"}
      </span>
      <StatusBadge status={LEVEL_STATUS[level]} label={`L${level} ${data.degradation.name}`} />
      {openBreakers.length > 0 ? (
        openBreakers.map((b) => (
          <StatusBadge key={b.provider} status="critical" label={`${b.provider} circuit ${b.state.replace("_", "-")}`} />
        ))
      ) : (
        <span className="hidden sm:inline-flex">
          <StatusBadge status="good" label="Circuits closed" />
        </span>
      )}
      <span className="hidden text-[11px] text-ink-2 md:inline" title="Best tokens-per-minute headroom across deployments">
        TPM headroom <span className="tabular text-ink">{Math.round(tpm * 100)}%</span>
      </span>
      {Object.values(data.rollouts).map((r) => (
        <StatusBadge key={r.id} status="warning" label={`Canary ${r.canary} · ${Math.round(r.weight * 100)}%`} />
      ))}
    </div>
  );
}

/** Station clock: HH:MM in split-flap cells; a character flips only when the minute turns. */
function StationClock() {
  const [now, setNow] = useState("");
  useEffect(() => {
    const tick = () => {
      const d = new Date();
      setNow(`${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`);
    };
    const first = window.setTimeout(tick, 0);
    const id = window.setInterval(tick, 5000);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(id);
    };
  }, []);
  return (
    <span className="ml-auto hidden shrink-0 text-[15px] sm:inline-flex" title="Local time">
      <FlapText text={now} length={5} color="#c8d3de" label={now ? `Local time ${now}` : "Local time"} />
    </span>
  );
}

function NavList({ path, onNavigate }: { path: string; onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="space-y-6">
      {NAV.map((group) => (
        <div key={group.section}>
          <div className="mb-1.5 px-3 text-[12px] font-medium text-ink-3">{group.section}</div>
          <ul className="space-y-0.5">
            {group.items.map((item) => {
              const active = path === item.href;
              const Icon = item.icon;
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cx(
                      "pressable flex min-h-9 items-center gap-2.5 rounded-[8px] px-3 text-[14px]",
                      active ? "bg-surface font-medium text-ink" : "text-ink-2 hover:bg-surface/60 hover:text-ink",
                    )}
                  >
                    <Icon className={cx("h-4 w-4", active ? "text-signal" : "text-ink-3")} />
                    {item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <div className="flex min-h-screen bg-plane">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-line bg-deep px-3 py-5 lg:flex">
        <Link href="/" className="pressable mb-8 flex items-center rounded-[8px] px-2 py-1" aria-label="Ballast home">
          <BallastLogo />
        </Link>
        <div className="flex-1 overflow-y-auto">
          <NavList path={path} />
        </div>
        <div className="space-y-2 border-t border-line px-1 pt-4">
          <GithubStarButton className="w-full justify-center" label="Star" />
          <button
            type="button"
            onClick={() => requestReview()}
            className="pressable flex min-h-10 w-full items-center justify-center gap-2 rounded-[9px] text-[13.5px] text-ink-2 hover:bg-surface hover:text-ink"
          >
            <MessageSquareHeart size={15} aria-hidden /> Give feedback
          </button>
        </div>
      </aside>
      <ReviewPanel />

      {open && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <div className="fade-in absolute inset-0 bg-deep/70" onClick={() => setOpen(false)} />
          <div className="drawer-in absolute inset-y-0 left-0 w-72 overflow-y-auto border-r border-line bg-deep px-3 py-5">
            <div className="mb-6 flex items-center justify-between px-2">
              <Link href="/" onClick={() => setOpen(false)} aria-label="Ballast home">
                <BallastLogo />
              </Link>
              <button
                onClick={() => setOpen(false)}
                aria-label="Close navigation"
                className="pressable grid h-11 w-11 place-items-center rounded-[8px] text-ink-2 hover:bg-surface"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <NavList path={path} onNavigate={() => setOpen(false)} />
            <div className="mt-6 space-y-2 border-t border-line pt-4">
              <GithubStarButton className="w-full justify-center" />
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  requestReview();
                }}
                className="pressable flex min-h-11 w-full items-center justify-center gap-2 rounded-[9px] text-[14px] text-ink-2 hover:bg-surface hover:text-ink"
              >
                <MessageSquareHeart size={15} aria-hidden /> Give feedback
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex min-h-14 items-center gap-3 border-b border-line bg-plane/95 px-4 py-2.5 backdrop-blur-sm sm:px-6">
          <button
            onClick={() => setOpen(true)}
            aria-label="Open navigation"
            className="pressable -ml-1 grid h-11 w-11 shrink-0 place-items-center rounded-[8px] text-ink-2 hover:bg-surface-2 lg:hidden"
          >
            <Menu className="h-5 w-5" />
          </button>
          <StatusStrip />
          <StationClock />
        </header>
        <main className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}
