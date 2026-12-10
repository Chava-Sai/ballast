"use client";

import { FileText, Save, ShieldAlert, Trash2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { Badge, Button, Card, cx, Empty, ErrorNote, PageHeader, StatusBadge } from "@/components/ui";
import { fmtNum, getJson, sendJson, timeAgo, uploadFile, useApi } from "@/lib/api";
import type { ChunkRow, DocumentRow, IngestReport } from "@/lib/types";

export default function DocumentsPage() {
  const { data, error, reload } = useApi<DocumentRow[]>("/api/documents", 10000);
  const [selected, setSelected] = useState<string | null>(null);
  const [doc, setDoc] = useState<(DocumentRow & { chunks: ChunkRow[]; content: string }) | null>(null);
  const [draft, setDraft] = useState<string>("");
  const [editing, setEditing] = useState(false);
  const [report, setReport] = useState<IngestReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  async function open(id: string) {
    setSelected(id);
    setEditing(false);
    setReport(null);
    const d = await getJson<DocumentRow & { chunks: ChunkRow[]; content: string }>(`/api/documents/${id}`);
    setDoc(d);
    setDraft(d.content);
  }

  async function save() {
    if (!doc) return;
    setBusy(true);
    try {
      const r = await sendJson<IngestReport>("/api/documents/text", "PUT", { name: doc.name, content: draft });
      setReport(r);
      setEditing(false);
      await reload();
      await open(r.document_id);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function upload(file: File) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await uploadFile<IngestReport>("/api/documents", file);
      setReport(r);
      await reload();
      await open(r.document_id);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="Knowledge base"
        subtitle="Documents are chunked, content-hashed, embedded locally (bge-small + BM25) and scanned for indirect prompt injection. Edit one: only changed chunks are re-embedded, and only cached answers that cited them are invalidated."
      >
        <input
          ref={fileRef}
          type="file"
          accept=".md,.markdown,.txt,.pdf"
          className="hidden"
          onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])}
        />
        <Button variant="primary" onClick={() => fileRef.current?.click()} disabled={busy}>
          <Upload className="h-3.5 w-3.5" /> Upload .md / .txt / .pdf
        </Button>
      </PageHeader>
      <ErrorNote error={error} />
      {msg && <p className="mb-3 text-sm text-crit-ink">{msg}</p>}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <Card title={`${data?.length ?? 0} documents`}>
          <table className="w-full text-left text-xs">
            <thead className="text-ink-2">
              <tr className="border-b border-line">
                <th className="py-2 font-medium">Document</th>
                <th className="py-2 text-right font-medium">Version</th>
                <th className="py-2 text-right font-medium">Chunks</th>
                <th className="py-2 text-right font-medium">Tokens</th>
                <th className="py-2 text-right font-medium">Updated</th>
              </tr>
            </thead>
            <tbody className="tabular">
              {(data ?? []).map((d) => (
                <tr
                  key={d.id}
                  onClick={() => open(d.id)}
                  className={cx("cursor-pointer border-b border-line hover:bg-surface-2", selected === d.id && "bg-surface-2")}
                >
                  <td className="py-2">
                    <span className="inline-flex items-center gap-1.5 text-ink">
                      <FileText className="h-3.5 w-3.5 text-ink-2" />
                      {d.name}
                    </span>
                    {d.quarantined_chunks > 0 && (
                      <span className="ml-2">
                        <StatusBadge status="critical" label={`${d.quarantined_chunks} quarantined`} />
                      </span>
                    )}
                  </td>
                  <td className="py-2 text-right text-ink-2">v{d.version}</td>
                  <td className="py-2 text-right text-ink-2">{d.chunk_count}</td>
                  <td className="py-2 text-right text-ink-2">{fmtNum(d.token_count)}</td>
                  <td className="py-2 text-right text-ink-3">{timeAgo(d.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <div className="space-y-4">
          {report && (
            <Card title={`Ingest report · ${report.name} v${report.version}`}>
              <div className="grid grid-cols-3 gap-2 text-center sm:grid-cols-6">
                {[
                  ["status", report.status],
                  ["chunks", report.chunks_total],
                  ["re-embedded", report.added],
                  ["removed", report.removed],
                  ["unchanged", report.unchanged],
                  ["answers invalidated", report.cache_invalidated],
                ].map(([k, v]) => (
                  <div key={String(k)} className="rounded-[8px] bg-surface-2 p-2">
                    <div className="text-lg font-semibold">{String(v)}</div>
                    <div className="text-[10px] text-ink-2">{k}</div>
                  </div>
                ))}
              </div>
              {report.quarantined > 0 && (
                <p className="mt-2 text-xs text-ink-2">
                  <ShieldAlert className="mr-1 inline h-3.5 w-3.5 text-crit-ink" />
                  {report.quarantined} chunk(s) quarantined for possible prompt injection; excluded from retrieval.
                </p>
              )}
            </Card>
          )}
          {!doc ? (
            <Empty>Select a document to inspect its chunks or edit it.</Empty>
          ) : (
            <Card
              title={doc.name}
              subtitle={`v${doc.version} · ${doc.chunk_count} chunks · ${fmtNum(doc.token_count)} tokens`}
              action={
                <div className="flex gap-2">
                  {editing ? (
                    <>
                      <Button variant="ghost" onClick={() => setEditing(false)}>
                        Cancel
                      </Button>
                      <Button variant="primary" onClick={save} disabled={busy}>
                        <Save className="h-3.5 w-3.5" /> Save & re-index
                      </Button>
                    </>
                  ) : (
                    <>
                      <Button onClick={() => setEditing(true)}>Edit</Button>
                      <Button
                        variant="danger"
                        aria-label="Delete document"
                        onClick={async () => {
                          if (!window.confirm(`Delete ${doc.name}? Its chunks and dependent cached answers will be removed.`)) return;
                          await sendJson(`/api/documents/${doc.id}`, "DELETE");
                          setDoc(null);
                          setSelected(null);
                          await reload();
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </>
                  )}
                </div>
              }
            >
              {editing ? (
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  aria-label="Document content"
                  className="h-[60vh] w-full resize-none rounded-[8px] border border-line bg-plane p-3 font-mono text-xs leading-relaxed text-ink outline-none focus:border-signal"
                />
              ) : (
                <ul className="max-h-[65vh] space-y-2 overflow-y-auto">
                  {doc.chunks.map((c) => (
                    <li
                      key={c.id}
                      className={cx(
                        "rounded-[8px] border p-3 text-xs",
                        c.quarantined ? "border-crit/50 bg-crit/10" : "border-line bg-surface-2",
                      )}
                    >
                      <div className="mb-1 flex flex-wrap items-center gap-2">
                        <Badge>#{c.idx}</Badge>
                        <span className="text-ink-2">{c.heading}</span>
                        <span className="ml-auto text-[10px] text-ink-3">{c.token_count} tokens</span>
                      </div>
                      {c.quarantined && (
                        <div className="mb-1.5">
                          <StatusBadge status="critical" label={`quarantined: ${c.injection_findings.join(", ")}`} />
                        </div>
                      )}
                      <p className="whitespace-pre-wrap text-ink">{c.text}</p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
