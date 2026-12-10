"use client";

/*
 * The live departure board: the newest requests, refreshed every 4s.
 * Desktop with WebGL gets the 3D split-flap board (lazy, its own chunk); phones, reduced
 * motion and no-WebGL get the HTML board. The HTML board is also the poster while the 3D
 * chunk loads, so nothing jumps. "Hold" freezes the board (motion that repeats needs a stop).
 */

import { Pause, Play } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useMemo, useState, useSyncExternalStore } from "react";
import { FlapBoardHTML } from "@/components/board/FlapBoardHTML";
import { LivePulse } from "@/components/loaders";
import { cx } from "@/components/ui";
import { useApi } from "@/lib/api";
import { BOARD_ASPECT, rowFromTrace, ROWS, type BoardRow } from "@/lib/board";
import type { TraceRow } from "@/lib/types";

const FlapBoard3D = dynamic(() => import("@/components/board/FlapBoard3D"), { ssr: false });

function subscribeMedia(query: string) {
  return (cb: () => void) => {
    const m = window.matchMedia(query);
    m.addEventListener("change", cb);
    return () => m.removeEventListener("change", cb);
  };
}
function useMedia(query: string): boolean {
  return useSyncExternalStore(
    useMemo(() => subscribeMedia(query), [query]),
    () => window.matchMedia(query).matches,
    () => false,
  );
}

let webglCache: boolean | null = null;
function hasWebGL(): boolean {
  if (webglCache !== null) return webglCache;
  try {
    const c = document.createElement("canvas");
    webglCache = !!(c.getContext("webgl2") ?? c.getContext("webgl"));
  } catch {
    webglCache = false;
  }
  return webglCache;
}
const noop = () => () => {};
function useWebGL(): boolean {
  return useSyncExternalStore(noop, hasWebGL, () => false);
}

const OFFLINE: BoardRow[] = [
  { id: "", time: "--:--", question: "API OFFLINE", via: "", status: "DELAYED" },
  { id: "", time: "", question: "START IT WITH MAKE BACKEND", via: "", status: "DELAYED" },
];

export function useBoardRows(hold: boolean) {
  const traces = useApi<{ total: number; items: TraceRow[] }>(`/api/ops/traces?limit=${ROWS}`, hold ? 0 : 4000);
  const rows = useMemo(() => (traces.data ? traces.data.items.map(rowFromTrace) : []), [traces.data]);
  return { ...traces, rows };
}

export function DepartureBoard({
  rows,
  error,
  version,
  hold,
  onHoldChange,
}: {
  rows: BoardRow[];
  error: string | null;
  version: number;
  hold: boolean;
  onHoldChange: (hold: boolean) => void;
}) {
  const router = useRouter();
  const reduce = useMedia("(prefers-reduced-motion: reduce)");
  const wide = useMedia("(min-width: 768px)");
  const webgl = useWebGL();
  const [ready, setReady] = useState(false);
  const use3D = wide && webgl && !reduce;
  const shown = error && !rows.length ? OFFLINE : rows;

  return (
    <figure className="m-0">
      <div className="relative" style={use3D ? { aspectRatio: BOARD_ASPECT } : undefined}>
        {/* Real text: the board for phones / reduced motion, and the poster while 3D loads */}
        <FlapBoardHTML
          rows={shown}
          className={cx(
            use3D && "absolute inset-0 overflow-hidden transition-opacity duration-200",
            // keyboard users tab into the real links, so the HTML board shows while it holds focus
            use3D && ready && "pointer-events-none opacity-0 focus-within:pointer-events-auto focus-within:relative focus-within:z-10 focus-within:opacity-100",
          )}
        />
        {use3D && (
          <div
            className={cx("absolute inset-0 transition-opacity duration-200", ready ? "opacity-100" : "opacity-0")}
            data-testid="board-3d"
          >
            <FlapBoard3D
              rows={shown}
              onReady={() => setReady(true)}
              onRowClick={(row) => row.id && router.push(`/ops/traces#${row.id}`)}
            />
          </div>
        )}
      </div>
      <figcaption className="mt-3 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 text-[13px] text-ink-3">
        <span className="inline-flex items-center gap-2">
          {error ? (
            <span className="text-crit-ink">API offline</span>
          ) : (
            <>
              <LivePulse tick={version} className={hold ? "text-ink-3" : "text-signal"} />
              <span>{hold ? "Board held" : "Live: every row is a real request. Select one to open its trace."}</span>
            </>
          )}
        </span>
        <button
          type="button"
          onClick={() => onHoldChange(!hold)}
          aria-pressed={hold}
          className="pressable inline-flex min-h-11 items-center gap-1.5 rounded-[3px] px-2 text-ink-2 hover:text-ink"
        >
          {hold ? <Play size={14} aria-hidden /> : <Pause size={14} aria-hidden />}
          {hold ? "Resume board" : "Hold board"}
        </button>
      </figcaption>
    </figure>
  );
}
