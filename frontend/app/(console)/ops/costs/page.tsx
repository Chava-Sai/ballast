"use client";

import { useState } from "react";
import { BarList, SERIES, SegmentedBar, TimeChart } from "@/components/charts";
import { Badge, Card, ErrorNote, PageHeader, Segmented, Stat } from "@/components/ui";
import { fmtNum, fmtPct, fmtUsd, tickUsd, useApi } from "@/lib/api";

interface Group {
  key: string;
  cost_usd: number;
  calls: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
}

interface Costs {
  total_usd: number;
  answer_usd: number;
  overhead_usd: number;
  cost_per_grounded_answer: number | null;
  cost_per_served_answer: number | null;
  cache_savings_usd: number;
  savings_ratio: number;
  monthly_run_rate_usd: number;
  prompt_cache_share: number;
  prompt_cache_savings_usd: number;
  by_deployment: Group[];
  by_purpose: Group[];
  by_api_key: Group[];
  by_prompt_version: { key: string; cost_usd: number; answers: number; grounded: number; cost_per_grounded_answer: number | null }[];
  series: { t: string; cost_usd: number }[];
  price_version: string;
  price_source: string;
  price_versions: string[];
  note: string;
}

const WINDOWS = [
  { value: "1h", label: "1h" },
  { value: "24h", label: "24h" },
  { value: "7d", label: "7d" },
] as const;

export default function CostsPage() {
  const [win, setWin] = useState<"1h" | "24h" | "7d">("24h");
  const { data, error } = useApi<Costs>(`/api/ops/costs?window=${win}`, 8000);
  const tokens = (data?.by_deployment ?? []).reduce(
    (a, g) => ({
      uncached: a.uncached + g.input_tokens - g.cached_tokens,
      cached: a.cached + g.cached_tokens,
      output: a.output + g.output_tokens,
    }),
    { uncached: 0, cached: 0, output: 0 },
  );
  return (
    <div>
      <PageHeader
        title="Costs & unit economics"
        subtitle={
          <>
            Shadow billing: every call is priced at list rates from a versioned price table, so unit economics are known
            before leaving the free tier. {data && <Badge>price table {data.price_version}</Badge>}
          </>
        }
      >
        <Segmented label="Time window" value={win} options={[...WINDOWS]} onChange={setWin} />
      </PageHeader>
      <ErrorNote error={error} />
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Stat label="Total spend" value={fmtUsd(data?.total_usd)} hint={`overhead (judge/guard) ${fmtUsd(data?.overhead_usd)}`} />
          <Stat label="Cost per grounded answer" value={fmtUsd(data?.cost_per_grounded_answer)} hint="the unit that matters" />
          <Stat label="Monthly run-rate" value={fmtUsd(data?.monthly_run_rate_usd)} hint={`extrapolated from last ${win}`} />
          <Stat label="Saved by answer cache" value={fmtUsd(data?.cache_savings_usd)} hint={`${fmtPct(data?.savings_ratio)} of answer spend`} />
          <Stat label="Saved by prompt cache" value={fmtUsd(data?.prompt_cache_savings_usd)} hint="50% discount on cached prefix" />
          <Stat label="Prompt-cache share" value={fmtPct(data?.prompt_cache_share)} hint="input tokens served from cache" />
        </div>
        <div className="grid gap-4 xl:grid-cols-2">
          <Card title="Spend over time">
            <TimeChart
              data={data?.series ?? []}
              series={[{ key: "cost_usd", label: "Spend", color: SERIES[3], kind: "bar" }]}
              format={(v) => fmtUsd(v)}
              yFormat={tickUsd}
            />
          </Card>
          <Card title="Token mix" subtitle="Cached prefix tokens skip Groq rate limits and cost 50% less">
            <SegmentedBar
              parts={[
                { label: "Input (uncached)", value: tokens.uncached, color: SERIES[0] },
                { label: "Input (prompt-cached)", value: tokens.cached, color: SERIES[2] },
                { label: "Output", value: tokens.output, color: SERIES[6] },
              ]}
              format={fmtNum}
            />
            <p className="mt-4 text-xs text-ink-2">
              The static system prompt is placed first so Groq&apos;s automatic prefix caching can serve it on every request; the
              packer keeps retrieved context under a token budget to respect the 8K tokens/minute ceiling.
            </p>
          </Card>
          <Card title="By deployment">
            <BarList
              rows={(data?.by_deployment ?? []).map((g) => ({ key: g.key, label: g.key, value: g.cost_usd, sub: `${fmtNum(g.calls)} calls` }))}
              format={(v) => fmtUsd(v)}
            />
          </Card>
          <Card title="By purpose" subtitle="Answers vs. evaluation and guardrail overhead">
            <BarList
              rows={(data?.by_purpose ?? []).map((g) => ({ key: g.key, label: g.key, value: g.cost_usd, sub: `${fmtNum(g.calls)} calls` }))}
              format={(v) => fmtUsd(v)}
              color={SERIES[1]}
            />
          </Card>
          <Card title="Cost per grounded answer, by prompt version" subtitle="A prompt that hallucinates is expensive even when its tokens are cheap">
            <BarList
              rows={(data?.by_prompt_version ?? []).map((g) => ({
                key: g.key,
                label: g.key,
                value: g.cost_per_grounded_answer ?? 0,
                sub: `${g.grounded}/${g.answers} grounded`,
              }))}
              format={(v) => fmtUsd(v)}
              color={SERIES[2]}
            />
          </Card>
          <Card title="By API key (gateway tenants)">
            <BarList
              rows={(data?.by_api_key ?? []).map((g) => ({
                key: g.key,
                label: g.key === "-" ? "Web app (no key)" : g.key,
                value: g.cost_usd,
                sub: `${fmtNum(g.calls)} calls`,
              }))}
              format={(v) => fmtUsd(v)}
              color={SERIES[6]}
            />
          </Card>
        </div>
        {data && <p className="text-[11px] text-ink-3">{data.note} Source: {data.price_source}</p>}
      </div>
    </div>
  );
}
