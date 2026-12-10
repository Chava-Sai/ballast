"use client";

/*
 * The departure board as real HTML: phones, reduced motion, and browsers without WebGL.
 * Time and status are split-flap cells; the question is plain text so it can wrap to
 * the width of a phone. Every row is a link to its trace.
 */

import Link from "next/link";
import { FlapText } from "@/components/board/FlapText";
import { cx } from "@/components/ui";
import { ROWS, STATUS_COLOR, TIME_COLOR, type BoardRow } from "@/lib/board";

export function FlapBoardHTML({ rows, className }: { rows: BoardRow[]; className?: string }) {
  return (
    <div className={cx("rounded-[12px] border border-line bg-deep p-3 sm:p-4", className)}>
      <div className="sign grid grid-cols-[4.2rem_minmax(0,1fr)_6.4rem] gap-3 px-1 pb-2 text-[13px] tracking-[0.04em] text-signal sm:grid-cols-[4.6rem_minmax(0,1fr)_6rem_7.4rem] sm:text-[15px]">
        <span>Time</span>
        <span>Question</span>
        <span className="hidden sm:block">Via</span>
        <span>Status</span>
      </div>
      <ol className="divide-y divide-line/70">
        {Array.from({ length: ROWS }, (_, i) => {
          const row = rows[i];
          if (!row) {
            return (
              <li key={`empty-${i}`} aria-hidden className="grid grid-cols-[4.2rem_minmax(0,1fr)] gap-3 px-1 py-2 text-[17px] sm:text-[20px]">
                <FlapText text="" length={5} />
                <span />
              </li>
            );
          }
          return (
            <li key={i}>
              <Link
                href={`/ops/traces#${row.id}`}
                className="grid min-h-11 grid-cols-[4.2rem_minmax(0,1fr)_6.4rem] items-center gap-3 rounded-[3px] px-1 py-1.5 text-[17px] transition-colors duration-150 hover:bg-surface-2 sm:grid-cols-[4.6rem_minmax(0,1fr)_6rem_7.4rem] sm:text-[20px]"
              >
                <FlapText text={row.time} length={5} color={TIME_COLOR} />
                <span className="sign line-clamp-2 text-[15px] font-semibold leading-[1.05] tracking-[0.02em] break-words text-ink sm:line-clamp-1 sm:text-[18px]">{row.question}</span>
                <span className="sign hidden truncate text-[15px] font-semibold text-ink-2 sm:block sm:text-[17px]">{row.via}</span>
                <FlapText text={row.status} length={7} color={STATUS_COLOR[row.status]} className="text-[15px] sm:text-[17px]" />
              </Link>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
