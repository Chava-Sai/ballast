"use client";

import { SERIES, TimeChart } from "@/components/charts";
import { Card, ErrorNote, Meter, PageHeader, StatusBadge, type Status } from "@/components/ui";
import { fmtPct, useApi } from "@/lib/api";

interface Alert {
  name: string;
  severity: string;
  threshold: number;
  long_burn: number;
  short_burn: number;
  long_window_min: number;
  short_window_min: number;
  firing: boolean;
}

interface SLO {
  name: string;
  description: string;
  objective: number;
  sli_value: number | null;
  good: number;
  total: number;
  error_budget_remaining: number;
  alerts: Alert[];
  history: { t: string; sli: number | null; total: number }[];
}

const fmtMin = (m: number) => (m >= 60 ? `${(m / 60).toFixed(m % 60 ? 1 : 0)}h` : m >= 1 ? `${m.toFixed(0)}m` : `${Math.round(m * 60)}s`);

function sloStatus(s: SLO): Status {
  if (s.alerts.some((a) => a.firing && a.severity === "critical")) return "critical";
  if (s.alerts.some((a) => a.firing)) return "warning";
  if (s.error_budget_remaining < 0) return "serious";
  return "good";
}

export default function SLOPage() {
  const { data, error } = useApi<{ slos: SLO[]; time_compression: number; compliance_window_min: number }>("/api/ops/slos", 6000);
  return (
    <div>
      <PageHeader
        title="Service level objectives"
        subtitle={
          <>
            Quality, latency, availability and cost as SLOs with error budgets. Alerts use multi-window, multi-burn-rate
            rules from the Google SRE Workbook: both the long and short window must burn fast before anyone is paged.
            {data && data.time_compression > 1 && (
              <> Windows are compressed {data.time_compression}× for demos (compliance window {fmtMin(data.compliance_window_min)}).</>
            )}
          </>
        }
      />
      <ErrorNote error={error} />
      <div className="grid gap-4 xl:grid-cols-2">
        {(data?.slos ?? []).map((s) => (
          <Card
            key={s.name}
            title={<span className="capitalize">{s.name}</span>}
            subtitle={`${s.description} · objective ${fmtPct(s.objective, 1)}`}
            action={<StatusBadge status={sloStatus(s)} label={sloStatus(s) === "good" ? "within budget" : sloStatus(s) === "serious" ? "budget exhausted" : "burning"} />}
          >
            <div className="mb-3 grid grid-cols-3 gap-3">
              <div>
                <div className="text-xs text-ink-2">Current SLI</div>
                <div className="text-xl font-semibold">{fmtPct(s.sli_value)}</div>
                <div className="text-[11px] text-ink-2">
                  {s.good}/{s.total} good events
                </div>
              </div>
              <div className="col-span-2 self-center">
                <Meter
                  label="Error budget remaining"
                  value={Math.max(0, s.error_budget_remaining)}
                  detail={s.error_budget_remaining < 0 ? `overspent ${fmtPct(-s.error_budget_remaining, 0)}` : fmtPct(s.error_budget_remaining, 0)}
                />
              </div>
            </div>
            <TimeChart
              data={s.history.map((h) => ({ t: h.t, sli: h.sli == null ? null : h.sli * 100 }))}
              series={[{ key: "sli", label: "SLI", color: SERIES[0], kind: "area" }]}
              format={(v) => `${v.toFixed(1)}%`}
              yDomain={[Math.max(0, Math.floor(Math.min(s.objective * 100 - 10, ...s.history.filter((h) => h.sli != null).map((h) => (h.sli ?? 1) * 100)))), 100]}
              reference={{ y: s.objective * 100, label: `objective ${fmtPct(s.objective, 1)}` }}
              height={150}
            />
            <table className="mt-3 w-full text-xs tabular">
              <thead className="text-ink-2">
                <tr className="border-b border-line">
                  <th className="py-1.5 text-left font-medium">Alert</th>
                  <th className="py-1.5 text-right font-medium">Long window</th>
                  <th className="py-1.5 text-right font-medium">Short window</th>
                  <th className="py-1.5 text-right font-medium">Threshold</th>
                  <th className="py-1.5 text-right font-medium">State</th>
                </tr>
              </thead>
              <tbody>
                {s.alerts.map((a) => (
                  <tr key={a.name} className="border-b border-line">
                    <td className="py-1.5 text-ink">{a.name}</td>
                    <td className="py-1.5 text-right text-ink">
                      {a.long_burn.toFixed(1)}× <span className="text-ink-3">/{fmtMin(a.long_window_min)}</span>
                    </td>
                    <td className="py-1.5 text-right text-ink">
                      {a.short_burn.toFixed(1)}× <span className="text-ink-3">/{fmtMin(a.short_window_min)}</span>
                    </td>
                    <td className="py-1.5 text-right text-ink-2">{a.threshold}×</td>
                    <td className="py-1.5 text-right">
                      {a.firing ? (
                        <StatusBadge status={a.severity === "critical" ? "critical" : "warning"} label={a.severity === "critical" ? "paging" : "ticket"} />
                      ) : (
                        <span className="text-ink-3">ok</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        ))}
      </div>
    </div>
  );
}
