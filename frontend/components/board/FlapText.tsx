"use client";

/*
 * HTML split-flap lettering. A character that changes flips once: the old upper leaf falls
 * (180ms, --ease-out) over the new character, staggered 30ms per cell so a value reads
 * left to right. Purpose: state indication (a number changed). Screen readers get the
 * plain text; the cells are decoration. Reduced motion hides the leaf (instant change).
 */

import { useState } from "react";
import { cx } from "@/components/ui";

function FlapCell({ ch, delay, color }: { ch: string; delay: number; color?: string }) {
  const [shown, setShown] = useState(ch);
  const [from, setFrom] = useState<string | null>(null);
  const [turn, setTurn] = useState(0);
  // Adjust state while rendering when the character changes (no effect, no extra paint).
  if (ch !== shown) {
    setFrom(shown);
    setShown(ch);
    setTurn((t) => t + 1);
  }
  const blank = ch === " ";
  return (
    <span className="flap" data-blank={blank || undefined} style={color ? { color } : undefined}>
      <i>{blank ? " " : ch}</i>
      {from !== null && (
        <span
          key={turn}
          className="flap-leaf"
          style={{ animationDelay: `${delay}ms` }}
          onAnimationEnd={() => setFrom(null)}
        >
          <i>{from === " " ? " " : from}</i>
        </span>
      )}
    </span>
  );
}

export function FlapText({
  text,
  length,
  className,
  color,
  label,
  align = "left",
}: {
  text: string;
  /** Pad to a fixed cell count so the width never changes as values change. */
  length?: number;
  className?: string;
  color?: string;
  /** Accessible text, if different from the lettering. */
  label?: string;
  /** Right-align within the fixed length (numbers on a timetable). */
  align?: "left" | "right";
}) {
  const clipped = length ? text.slice(0, length) : text;
  const padded = !length ? clipped : align === "right" ? clipped.padStart(length, " ") : clipped.padEnd(length, " ");
  const value = padded.toUpperCase();
  return (
    <span className={cx("inline-flex align-baseline", className)}>
      <span className="sr-only">{label ?? text}</span>
      <span aria-hidden className="inline-flex">
        {[...value].map((c, i) => (
          <FlapCell key={i} ch={c} delay={i * 30} color={color} />
        ))}
      </span>
    </span>
  );
}
