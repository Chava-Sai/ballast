"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { SERIES, TimeChart } from "@/components/charts";
import { Badge, Card, cx, ErrorNote, Meter, PageHeader, Segmented, Stat, StatusBadge, severityStatus } from "@/components/ui";
import { fmtMs, fmtNum, fmtPct, fmtUsd, tickMs, tickUsd, timeAgo, useApi } from "@/lib/api";
import type { DecisionRow, LiveState, Overview } from "@/lib/types";

const WINDOWS = [
  { value: "15m", label: "15m" },
  { value: "1h", label: "1h" },
  { value: "24h", label: "24h" },
  { value: "7d", label: "7d" },
] as const;
type Window = (typeof WINDOWS)[number]["value"];

export default function OverviewPage() {
  const [win, setWin] = useState<Window>("1h");
  const { data, error, loading } = useApi<Overview>(`/api/ops/overview?window=${win}`, 5000);
  const live = useApi<LiveState>("/api/ops/live", 4000).data;
  const decisions = useApi<DecisionRow[]>("/api/ops/decisions?limit=8", 5000).data;
  const k = data?.kpis;
  const series = (data?.series ?? []).map((p) => ({
    ...p,
    generated: Math.max(0, p.requests - p.cache_hits - p.blocked - p.errors),
    groundedness_pct: p.groundedness_rate == null ? null : p.groundedness_rate * 100,
  }));

  return (
    <div>
      <PageHeader
        loading={!data && !error}
        title="Overview"
        subtitle="Live health of the assistant and gateway: traffic, latency, quality, spend, and the control plane's automated actions."
      >
        <Segmented label="Time window" value={win} options={[...WINDOWS]} onChange={setWin} />
      </PageHeader>
      <ErrorNote error={error} />
      <div className={cx("space-y-4 transition-opacity", loading && !data && "opacity-60")}>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Stat label="Requests" value={fmtNum(k?.requests)} hint={`${k?.blocked ?? 0} blocked · ${k?.degraded ?? 0} degraded`} />
          <Stat
            label="p95 latency"
            value={fmtMs(k?.p95_latency_ms)}
            hint={`generated ${fmtMs(k?.p95_generated_ms)} · cache ${fmtMs(k?.p50_cache_hit_ms)}`}
          />
          <Stat label="Cache hit rate" value={fmtPct(k?.cache_hit_rate)} hint={`saved ${fmtUsd(k?.cost_saved_usd)}`} />
          <Stat
            label="Groundedness"
            value={fmtPct(k?.groundedness_rate)}
            hint={`avg score ${k?.avg_groundedness == null ? "–" : k.avg_groundedness.toFixed(2)}`}
            status={k?.groundedness_rate == null ? undefined : k.groundedness_rate >= 0.9 ? "good" : k.groundedness_rate >= 0.8 ? "warning" : "critical"}
          />
          <Stat label="Shadow spend" value={fmtUsd(k?.spend_usd)} hint={`${fmtNum(k?.llm_calls)} provider calls`} />
          <Stat
            label="Prompt-cache share"
            value={fmtPct(k?.prompt_cache_share)}
            hint={`${k?.rate_limited_calls ?? 0} 429s absorbed · fallback ${fmtPct(k?.fallback_rate, 0)}`}
          />
        </div>

        <div className="grid gap-4 xl:grid-cols-2">
          <Card title="Traffic" subtitle="Requests per bucket by outcome">
            <TimeChart
              data={series}
              series={[
                { key: "generated", label: "Generated", color: SERIES[0], kind: "bar" },
                { key: "cache_hits", label: "Cache hit", color: SERIES[2], kind: "bar" },
                { key: "blocked", label: "Blocked", color: SERIES[6], kind: "bar" },
                { key: "errors", label: "Error / degraded", color: SERIES[7], kind: "bar" },
              ]}
              format={(v) => fmtNum(v)}
            />
          </Card>
          <Card title="p95 latency" subtitle="End-to-end, excluding blocked requests · SLO threshold 4 s">
            <TimeChart
              data={series}
              series={[{ key: "p95_ms", label: "p95 latency", color: SERIES[0], kind: "area" }]}
              format={(v) => fmtMs(v)}
              yFormat={tickMs}
              reference={{ y: 4000, label: "SLO 4 s" }}
            />
          </Card>
          <Card title="Groundedness rate" subtitle="Share of generated answers whose claims are supported · SLO 90%">
            <TimeChart
              data={series}
              series={[{ key: "groundedness_pct", label: "Grounded", color: SERIES[2], kind: "line" }]}
              format={(v) => `${v.toFixed(0)}%`}
              yDomain={[0, 100]}
              reference={{ y: 90, label: "SLO 90%" }}
            />
          </Card>
          <Card title="Shadow spend" subtitle="Answer generation cost per bucket at list price">
            <TimeChart
              data={series}
              series={[{ key: "cost_usd", label: "Spend", color: SERIES[3], kind: "bar" }]}
              format={(v) => fmtUsd(v)}
              yFormat={tickUsd}
            />
          </Card>
        </div>

        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
          <Card
            title="Provider quota & health"
            subtitle={live ? `Header-driven quota tracking · ${live.mode === "mock" ? "simulated Groq limits" : "live Groq headers"}` : undefined}
            action={live && <Badge>price table {live.price_version}</Badge>}
          >
            {!live ? (
              <p className="text-xs text-ink-2">Loading…</p>
            ) : (
              <div className="grid gap-x-8 gap-y-0 divide-y divide-line md:grid-cols-2 md:divide-y-0">
                {live.gateway.deployments.map((d) => {
                  const breaker = live.gateway.breakers.find((b) => b.provider === d.provider);
                  return (
                    <div key={d.id} className="py-4 md:border-b md:border-line md:[&:nth-last-child(-n+2)]:border-b-0">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-sm font-medium">{d.id}</div>
                          <div className="truncate text-[11px] text-ink-2">{d.model}</div>
                        </div>
                        {!d.available ? (
                          <StatusBadge status="neutral" label={d.reason || "unavailable"} />
                        ) : breaker && breaker.state !== "closed" ? (
                          <StatusBadge status="critical" label={`circuit ${breaker.state.replace("_", "-")}`} />
                        ) : d.quota.cooldown_s > 0 ? (
                          <StatusBadge status="warning" label={`cooling ${d.quota.cooldown_s.toFixed(0)}s`} />
                        ) : (
                          <StatusBadge status="good" label="ready" />
                        )}
                      </div>
                      <div className="space-y-2">
                        <Meter
                          label="Tokens / minute"
                          value={d.quota.headroom.tpm}
                          detail={`${fmtNum(d.quota.remaining.tpm)} / ${fmtNum(d.quota.limits.tpm)}`}
                        />
                        <Meter
                          label="Requests / day"
                          value={d.quota.headroom.rpd}
                          detail={`${fmtNum(d.quota.remaining.rpd)} / ${fmtNum(d.quota.limits.rpd)}`}
                        />
                      </div>
                      <div className="mt-2 text-[10px] text-ink-3">
                        {d.tier} tier · {d.quota.source} · {d.quota.rate_limited_count} × 429
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
          <Card
            title="Control plane"
            subtitle={live ? `Loop tick every ${live.control_loop.interval_s}s · last ${timeAgo(live.control_loop.last_tick_at)}` : undefined}
            action={
              <Link href="/ops/control" className="text-xs text-ink-2 hover:text-ink">
                All decisions <ArrowRight className="ml-1 inline h-3.5 w-3.5" />
              </Link>
            }
          >
            {live && (
              <div className="mb-3 grid grid-cols-4 gap-1" aria-label="Degradation ladder">
                {["normal", "conserve", "shed", "cache-only"].map((name, i) => (
                  <div
                    key={name}
                    className={cx(
                      "rounded-[8px] border px-2 py-1.5 text-center text-[11px] transition-colors duration-300",
                      i === live.degradation.level ? "border-pale bg-pale font-medium text-storm" : "border-line text-ink-3",
                    )}
                  >
                    L{i} {name}
                  </div>
                ))}
              </div>
            )}
            <ul className="space-y-2">
              {(decisions ?? []).map((d) => (
                <li key={d.id} className="flex gap-2 text-xs">
                  <span className="mt-0.5">
                    <StatusBadge status={severityStatus(d.severity)} label={d.kind} />
                  </span>
                  <div className="min-w-0">
                    <p className="line-clamp-2 text-ink">{d.summary}</p>
                    <p className="text-[10px] text-ink-3">
                      {timeAgo(d.created_at)} · {d.actor}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}
