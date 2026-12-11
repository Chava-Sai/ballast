"use client";

/*
 * Deploy-skew guard. Vercel can finish deploying the UI before Cloud Run finishes the API (or the
 * reverse). The API reports its schema version at GET /version; while it differs from the one this
 * build expects, or the API is too old to have the endpoint at all, pages say "Backend updating…"
 * instead of quietly rendering missing data. Bump together with backend/app/version.py.
 */

import { useEffect, useState } from "react";
import { API_URL } from "@/lib/api";

export const EXPECTED_API_VERSION = 1;

export type BackendStatus = "checking" | "ok" | "updating" | "offline";

const RECHECK_MS = 20_000;

export function useBackendStatus(): BackendStatus {
  const [status, setStatus] = useState<BackendStatus>("checking");
  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    const check = async () => {
      let next: BackendStatus;
      try {
        const res = await fetch(`${API_URL}/version`, { cache: "no-store" });
        if (res.status === 404) next = "updating"; // an API from before /version existed
        else if (!res.ok) next = "offline";
        else next = ((await res.json()) as { api?: number }).api === EXPECTED_API_VERSION ? "ok" : "updating";
      } catch {
        next = "offline"; // asleep (scale to zero) or unreachable
      }
      if (stopped) return;
      setStatus(next);
      if (next !== "ok") timer = window.setTimeout(check, RECHECK_MS);
    };
    void check();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, []);
  return status;
}

/** True once `ms` have passed since mount: lets a pending state turn into an explanation. */
export function useAfter(ms: number): boolean {
  const [done, setDone] = useState(false);
  useEffect(() => {
    const t = window.setTimeout(() => setDone(true), ms);
    return () => window.clearTimeout(t);
  }, [ms]);
  return done;
}
