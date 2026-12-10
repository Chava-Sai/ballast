import type { TraceRow } from "./types";

/** The flap drum: every character a cell can show, in the order the drum turns. */
export const DRUM = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:.-/?'&$%+";
export const DRUM_INDEX = new Map([...DRUM].map((c, i) => [c, i]));

/** Column layout of one board line (characters). */
export const LAYOUT = [
  { key: "time", width: 5 },
  { key: "gap", width: 1 },
  { key: "question", width: 27 },
  { key: "gap", width: 1 },
  { key: "via", width: 8 },
  { key: "gap", width: 1 },
  { key: "status", width: 7 },
] as const;
export const WIDTH = LAYOUT.reduce((a, c) => a + c.width, 0); // 50
export const ROWS = 7;

/** 3D board geometry (world units), shared so the page can size the stage before three.js loads. */
export const CELL_W = 0.26;
export const CELL_H = 0.46;
export const GAP_X = 0.03;
export const GAP_Y = 0.13;
export const PITCH_X = CELL_W + GAP_X;
export const PITCH_Y = CELL_H + GAP_Y;
export const BOARD_W = WIDTH * PITCH_X - GAP_X;
export const BOARD_H = ROWS * PITCH_Y - GAP_Y;
export const HEADER_H = 0.5;
export const FRAME = 0.32;
export const BOARD_ASPECT = (BOARD_W + FRAME * 2) / (BOARD_H + HEADER_H + FRAME * 2);

export type BoardStatus = "ON TIME" | "CACHED" | "REROUTE" | "BLOCKED" | "NO DOCS" | "FLAGGED" | "DELAYED";

export interface BoardRow {
  id: string;
  time: string;
  question: string;
  via: string;
  status: BoardStatus;
}

export const STATUS_COLOR: Record<BoardStatus, string> = {
  "ON TIME": "#f4f7fa",
  CACHED: "#ffd21f",
  REROUTE: "#9cc7f0",
  BLOCKED: "#ff8f8f",
  "NO DOCS": "#a3b0be",
  FLAGGED: "#ffb547",
  DELAYED: "#ffb547",
};
export const TIME_COLOR = "#c8d3de";
export const TEXT_COLOR = "#f4f7fa";

/** 3D board surfaces (display sRGB): slate flaps in a near-black housing, like an airport board. */
export const BOARD_COLORS = {
  housing: "#12171d",
  flapNearHinge: "#232b34",
  flapEdge: "#323c48",
  heading: "#ffd21f",
};

export function toDrum(text: string, width: number): string {
  const clean = text
    .toUpperCase()
    .replace(/\s+/g, " ")
    .split("")
    .map((c) => (DRUM_INDEX.has(c) ? c : " "))
    .join("")
    .replace(/ {2,}/g, " ")
    .trim();
  if (clean.length <= width) return clean.padEnd(width, " ");
  // Cut at a word boundary when one is close enough, like a board operator would.
  const cut = clean.lastIndexOf(" ", width);
  return (cut >= width * 0.6 ? clean.slice(0, cut) : clean.slice(0, width)).padEnd(width, " ");
}

const VIA: Record<string, string> = {
  "groq-small": "OSS-20B",
  "groq-large": "OSS-120B",
  "fallback-large": "FALLBACK",
};

export function rowFromTrace(t: TraceRow): BoardRow {
  const d = new Date(t.created_at.endsWith("Z") || t.created_at.includes("+") ? t.created_at : `${t.created_at}Z`);
  const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  let status: BoardStatus = "ON TIME";
  let via = t.deployment ? (VIA[t.deployment] ?? t.deployment) : "NO LLM";
  if (t.status === "blocked") {
    status = "BLOCKED";
    via = "GUARD";
  } else if (t.status === "error" || t.status === "degraded") {
    status = "DELAYED";
    via = "QUEUE";
  } else if (t.cache_status !== "miss") {
    status = "CACHED";
    via = "CACHE";
  } else if (t.fallback_used) {
    status = "REROUTE";
  } else if (t.abstained) {
    status = "NO DOCS";
  } else if (t.grounded === false) {
    status = "FLAGGED";
  }
  const question = t.query_text?.replace(/\[(EMAIL|PHONE|SSN|CREDIT_CARD|IP_ADDRESS|SECRET)\]/g, "").trim() || "REDACTED";
  return { id: t.id, time, question, via, status };
}

/** Render rows into fixed-width board lines (ROWS lines of WIDTH characters). */
export function boardLines(rows: BoardRow[]): string[] {
  const lines: string[] = [];
  for (let r = 0; r < ROWS; r++) {
    const row = rows[r];
    if (!row) {
      lines.push(" ".repeat(WIDTH));
      continue;
    }
    const parts: Record<string, string> = { time: row.time, question: row.question, via: row.via, status: row.status };
    lines.push(LAYOUT.map((c) => (c.key === "gap" ? " " : toDrum(parts[c.key], c.width))).join(""));
  }
  return lines;
}

/** Per-cell lettering colour: time in grey, status in its status colour, the rest white. */
export function cellColor(row: BoardRow | undefined, col: number): string {
  if (!row) return TEXT_COLOR;
  let x = 0;
  for (const c of LAYOUT) {
    if (col < x + c.width) {
      if (c.key === "time") return TIME_COLOR;
      if (c.key === "status") return STATUS_COLOR[row.status];
      return TEXT_COLOR;
    }
    x += c.width;
  }
  return TEXT_COLOR;
}

/** Column centres (in cells) for printed headings. */
export function columnStart(key: "time" | "question" | "via" | "status"): number {
  let x = 0;
  for (const c of LAYOUT) {
    if (c.key === key) return x;
    x += c.width;
  }
  return 0;
}
