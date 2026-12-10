"use client";

import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorNote, PageHeader } from "@/components/ui";
import { fmtPct, getJson, timeAgo, useApi } from "@/lib/api";

interface Gap {
  id: string;
  label: string;
  size: number;
  keywords: string[];
  examples: string[];
  avg_retrieval_score: number;
  first_seen: string;
  last_seen: string;
}

export default function GapsPage() {
  const { data, error, reload } = useApi<Gap[]>("/api/ops/gaps", 15000);
  const [busy, setBusy] = useState(false);
  const max = Math.max(1, ...(data ?? []).map((g) => g.size));
  return (
    <div>
      <PageHeader
        title="Knowledge gaps"
        subtitle="Questions the assistant abstained on, or answered from weak evidence, are embedded and clustered. Each cluster is unmet demand: the documentation your users are asking for that doesn't exist yet."
      >
        <Button
          onClick={async () => {
            setBusy(true);
            await getJson("/api/ops/gaps?refresh=true").catch(() => undefined);
            await reload();
            setBusy(false);
          }}
          disabled={busy}
        >
          <RefreshCw className={busy ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> Re-cluster now
        </Button>
      </PageHeader>
      <ErrorNote error={error} />
      {data && data.length === 0 ? (
        <Empty>No gaps yet. Ask something the knowledge base doesn&apos;t cover (e.g. parental leave).</Empty>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
          {(data ?? []).map((g, i) => (
            <Card
              key={g.id}
              title={
                <span className="flex items-center gap-2">
                  <span className="text-ink-3">#{i + 1}</span> {g.label}
                </span>
              }
              subtitle={`first seen ${timeAgo(g.first_seen)} · last ${timeAgo(g.last_seen)}`}
              action={<Badge tone="accent">{g.size} asks</Badge>}
            >
              <div className="mb-3 h-2 w-full">
                <div className="h-full rounded-r-[4px] bg-pale/70" style={{ width: `${(g.size / max) * 100}%` }} />
              </div>
              <div className="mb-2 flex flex-wrap gap-1">
                {g.keywords.map((k) => (
                  <Badge key={k}>{k}</Badge>
                ))}
              </div>
              <ul className="space-y-1 text-xs text-ink-2">
                {g.examples.map((e) => (
                  <li key={e}>“{e}”</li>
                ))}
              </ul>
              <p className="mt-3 text-[11px] text-ink-3">avg best-passage relevance {fmtPct(g.avg_retrieval_score, 1)}</p>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
