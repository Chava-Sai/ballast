"use client";

import type { ReactNode } from "react";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { clockTime } from "@/lib/api";

export const SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
const SURFACE = "#10141b"; // chart surface: 2px gaps/rings are drawn in this color

export interface SeriesSpec {
  key: string;
  label: string;
  color: string;
  kind?: "line" | "area" | "bar";
  stack?: string;
}

function Legend({ series }: { series: SeriesSpec[] }) {
  if (series.length < 2) return null;
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-2">
      {series.map((s) => (
        <span key={s.key} className="inline-flex items-center gap-1.5">
          {s.kind === "bar" || s.kind === "area" ? (
            <span className="inline-block h-2.5 w-2.5 rounded-[2px]" style={{ background: s.color }} />
          ) : (
            <span className="inline-block h-0.5 w-3.5 rounded" style={{ background: s.color }} />
          )}
          {s.label}
        </span>
      ))}
    </div>
  );
}

interface TipPayload {
  dataKey?: string | number;
  value?: number | string | null;
  color?: string;
}

function ChartTooltip({
  active,
  payload,
  label,
  series,
  format,
  labelFormat,
}: {
  active?: boolean;
  payload?: TipPayload[];
  label?: string | number;
  series: SeriesSpec[];
  format: (v: number) => string;
  labelFormat?: (l: string) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="min-w-40 rounded-[8px] border border-line-strong bg-surface-3 px-3 py-2.5 shadow-2xl shadow-black/40">
      <div className="mb-1 text-[11px] text-ink-2">
        {labelFormat && label != null ? labelFormat(String(label)) : String(label ?? "")}
      </div>
      {series.map((s) => {
        const p = payload.find((x) => x.dataKey === s.key);
        const v = p?.value;
        return (
          <div key={s.key} className="flex items-center justify-between gap-4 py-0.5">
            <span className="inline-flex items-center gap-1.5 text-[11px] text-ink-2">
              <span className="inline-block h-0.5 w-3 rounded" style={{ background: s.color }} />
              {s.label}
            </span>
            <span className="tabular text-xs font-semibold text-ink">
              {v == null || v === "" ? "–" : format(Number(v))}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/** Time series: lines, washed areas, or stacked columns on ONE y-axis. */
export function TimeChart({
  data,
  series,
  format = (v) => String(v),
  yFormat,
  height = 200,
  yDomain,
  reference,
}: {
  data: Record<string, unknown>[];
  series: SeriesSpec[];
  format?: (v: number) => string;
  yFormat?: (v: number) => string;
  height?: number;
  yDomain?: [number | "auto", number | "auto"];
  reference?: { y: number; label: string };
}) {
  const stacked = series.filter((s) => s.kind === "bar");
  const topKey = stacked.length ? stacked[stacked.length - 1].key : null;
  const tickFmt = yFormat ?? format;
  // Size the axis from the widest formatted tick so labels never wrap or clip.
  const values = data.flatMap((d) => series.map((s) => Number(d[s.key] ?? 0))).filter((v) => Number.isFinite(v));
  const stackMax = stacked.length
    ? Math.max(0, ...data.map((d) => stacked.reduce((a, s) => a + Number(d[s.key] ?? 0), 0)))
    : 0;
  const domainMax = yDomain && typeof yDomain[1] === "number" ? yDomain[1] : 0;
  const maxV = Math.max(0, stackMax, ...values, reference?.y ?? 0, domainMax);
  const candidates = [maxV, maxV * 0.75, maxV * 0.5, maxV * 0.25, maxV / 3];
  const widest = Math.max(...candidates.map((v) => tickFmt(v).length));
  const axisWidth = Math.min(96, Math.max(36, widest * 8 + 18));
  // Sparse series (isolated buckets) would draw nothing as a line: show markers instead.
  const sparse = (key: string) => data.filter((d) => d[key] != null && d[key] !== 0).length < 4;
  return (
    <div>
      <Legend series={series} />
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 6, right: 22, bottom: 0, left: 0 }} barCategoryGap="18%">
            <CartesianGrid vertical={false} strokeWidth={1} />
            <XAxis dataKey="t" tickFormatter={clockTime} minTickGap={36} tickLine={false} tickMargin={6} />
            <YAxis
              tickFormatter={tickFmt}
              width={axisWidth}
              tickLine={false}
              axisLine={false}
              domain={yDomain ?? [0, "auto"]}
              allowDecimals
            />
            <Tooltip
              cursor={stacked.length ? { fill: "rgba(255,255,255,0.05)" } : { stroke: "#8b97a8", strokeWidth: 1 }}
              content={<ChartTooltip series={series} format={format} labelFormat={clockTime} />}
              isAnimationActive={false}
            />
            {reference && (
              <ReferenceLine
                y={reference.y}
                ifOverflow="extendDomain"
                stroke="#8b97a8"
                strokeDasharray="0"
                strokeWidth={1}
                label={{ value: reference.label, fill: "#b7c1ce", fontSize: 10, position: "insideTopRight" }}
              />
            )}
            {series.map((s) =>
              s.kind === "bar" ? (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  stackId={s.stack ?? "a"}
                  fill={s.color}
                  stroke={SURFACE}
                  strokeWidth={1}
                  maxBarSize={24}
                  radius={s.key === topKey ? [4, 4, 0, 0] : 0}
                  isAnimationActive={false}
                />
              ) : s.kind === "area" ? (
                <Area
                  key={s.key}
                  dataKey={s.key}
                  type="monotone"
                  stroke={s.color}
                  strokeWidth={2}
                  fill={s.color}
                  fillOpacity={0.1}
                  connectNulls
                  dot={sparse(s.key) ? { r: 4, fill: s.color, stroke: SURFACE, strokeWidth: 2 } : false}
                  activeDot={{ r: 4, stroke: SURFACE, strokeWidth: 2 }}
                  isAnimationActive={false}
                />
              ) : (
                <Line
                  key={s.key}
                  dataKey={s.key}
                  type="monotone"
                  stroke={s.color}
                  strokeWidth={2}
                  strokeLinecap="round"
                  connectNulls
                  dot={sparse(s.key) ? { r: 4, fill: s.color, stroke: SURFACE, strokeWidth: 2 } : false}
                  activeDot={{ r: 4, stroke: SURFACE, strokeWidth: 2 }}
                  isAnimationActive={false}
                />
              ),
            )}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Columns over a categorical x (e.g. a histogram). Single series: the title names it. */
export function Columns({
  data,
  xKey,
  yKey,
  label,
  color = SERIES[0],
  height = 160,
  format = (v) => String(v),
}: {
  data: Record<string, unknown>[];
  xKey: string;
  yKey: string;
  label: string;
  color?: string;
  height?: number;
  format?: (v: number) => string;
}) {
  const spec: SeriesSpec[] = [{ key: yKey, label, color, kind: "bar" }];
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 6, right: 4, bottom: 0, left: 0 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} />
          <XAxis dataKey={xKey} tickLine={false} interval={0} fontSize={10} />
          <YAxis tickLine={false} axisLine={false} allowDecimals={false} tickFormatter={format} />
          <Tooltip
            cursor={{ fill: "rgba(255,255,255,0.05)" }}
            content={<ChartTooltip series={spec} format={format} />}
            isAnimationActive={false}
          />
          <Bar dataKey={yKey} fill={color} maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Horizontal magnitude bars in plain HTML; value printed at the bar tip. */
export function BarList({
  rows,
  format,
  color = SERIES[0],
  empty = "No data yet",
}: {
  rows: { label: ReactNode; value: number; sub?: ReactNode; key: string }[];
  format: (v: number) => string;
  color?: string;
  empty?: string;
}) {
  const max = Math.max(...rows.map((r) => r.value), 0);
  if (!rows.length || max === 0) return <div className="py-6 text-center text-xs text-ink-2">{empty}</div>;
  return (
    <ul className="space-y-2.5">
      {rows.map((r) => (
        <li key={r.key} title={`${typeof r.label === "string" ? r.label : r.key}: ${format(r.value)}`}>
          <div className="mb-1 flex items-baseline justify-between gap-3 text-xs">
            <span className="truncate text-ink">{r.label}</span>
            {r.sub && <span className="shrink-0 text-ink-2">{r.sub}</span>}
          </div>
          <div className="flex items-center gap-2">
            <div className="h-2.5 flex-1">
              <div
                className="h-full rounded-r-[4px]"
                style={{ width: `${Math.max(1.5, (r.value / max) * 100)}%`, background: color }}
              />
            </div>
            <span className="tabular w-20 shrink-0 text-right text-xs text-ink">{format(r.value)}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Tall segmented bar: one whole split into parts; legend names the parts. */
export function SegmentedBar({
  parts,
  format,
}: {
  parts: { label: string; value: number; color: string }[];
  format: (v: number) => string;
}) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  if (!total) return <div className="py-4 text-center text-xs text-ink-2">No tokens yet</div>;
  return (
    <div>
      <div className="flex h-7 w-full gap-[2px]" role="img" aria-label={parts.map((p) => `${p.label} ${format(p.value)}`).join(", ")}>
        {parts
          .filter((p) => p.value > 0)
          .map((p) => {
            const share = p.value / total;
            return (
              <div
                key={p.label}
                title={`${p.label}: ${format(p.value)} (${(share * 100).toFixed(1)}%)`}
                className="flex items-center overflow-hidden rounded-[4px] px-2 text-[11px] font-semibold text-deep"
                style={{ width: `${share * 100}%`, background: p.color }}
              >
                {share > 0.12 ? `${(share * 100).toFixed(0)}%` : ""}
              </div>
            );
          })}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-2">
        {parts.map((p) => (
          <span key={p.label} className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-[2px]" style={{ background: p.color }} />
            {p.label} <span className="tabular text-ink">{format(p.value)}</span>
          </span>
        ))}
      </div>
    </div>
  );
}
