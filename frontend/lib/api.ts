"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
const ADMIN_TOKEN = process.env.NEXT_PUBLIC_ADMIN_TOKEN;

function headers(json = true): HeadersInit {
  const h: Record<string, string> = {};
  if (json) h["Content-Type"] = "application/json";
  if (ADMIN_TOKEN) h["X-Admin-Token"] = ADMIN_TOKEN;
  return h;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: unknown };
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export async function getJson<T>(path: string): Promise<T> {
  return handle<T>(await fetch(`${API_URL}${path}`, { headers: headers(false), cache: "no-store" }));
}

export async function sendJson<T>(path: string, method: "POST" | "PUT" | "DELETE", body?: unknown): Promise<T> {
  return handle<T>(
    await fetch(`${API_URL}${path}`, {
      method,
      headers: headers(),
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  );
}

export async function uploadFile<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  return handle<T>(await fetch(`${API_URL}${path}`, { method: "POST", body: form, headers: headers(false) }));
}

/** Poll an endpoint. Keeps the previous data while refetching (no layout jump). */
export function useApi<T>(path: string | null, intervalMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [version, setVersion] = useState(0);
  const pathRef = useRef(path);

  const load = useCallback(async () => {
    if (!path) return;
    pathRef.current = path;
    setLoading(true);
    try {
      const result = await getJson<T>(path);
      if (pathRef.current === path) {
        setData(result);
        setError(null);
        setVersion((v) => v + 1);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      if (!cancelled) await load();
    };
    void tick();
    if (!intervalMs) return () => {
      cancelled = true;
    };
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") void tick();
    }, intervalMs);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [load, intervalMs]);

  return { data, error, loading, reload: load, version };
}

// ------------------------------------------------------------------ formatting
export const fmtUsd = (v: number | null | undefined, digits?: number): string => {
  if (v == null) return "–";
  if (v === 0) return "$0";
  const abs = Math.abs(v);
  const d = digits ?? (abs >= 100 ? 0 : abs >= 1 ? 2 : abs >= 0.01 ? 3 : abs >= 0.0001 ? 5 : 7);
  return `$${v.toFixed(d)}`;
};

export const fmtMs = (v: number | null | undefined): string => {
  if (v == null) return "–";
  if (v < 1) return `${v.toFixed(2)} ms`;
  if (v < 1000) return `${Math.round(v)} ms`;
  return `${(v / 1000).toFixed(v < 10_000 ? 2 : 1)} s`;
};

/** Compact axis-tick formats (no spaces, short). */
export const tickMs = (v: number): string => (v >= 1000 ? `${+(v / 1000).toFixed(1)}s` : `${Math.round(v)}ms`);
export const tickUsd = (v: number): string => {
  if (v === 0) return "$0";
  if (v >= 1) return `$${+v.toFixed(2)}`;
  const digits = Math.max(2, Math.ceil(-Math.log10(v)) + 1);
  return `$${+v.toFixed(digits)}`;
};

export const fmtPct = (v: number | null | undefined, digits = 1): string =>
  v == null ? "–" : `${(v * 100).toFixed(digits)}%`;

export const fmtNum = (v: number | null | undefined): string => {
  if (v == null) return "–";
  if (Math.abs(v) >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (Math.abs(v) >= 10_000) return `${(v / 1000).toFixed(1)}K`;
  return v.toLocaleString("en-US");
};

export const timeAgo = (iso: string | number | null | undefined): string => {
  if (iso == null) return "–";
  const t = typeof iso === "number" ? iso * 1000 : Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
};

export const clockTime = (iso: string): string =>
  new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
