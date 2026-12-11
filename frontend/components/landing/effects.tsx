"use client";

/*
 * Small interaction helpers for the landing page effects.
 *   Flashlight  a container whose --x/--y follow the pointer (CSS draws the light)
 *   useRipple   pond ripple from the click point (CSS animates the ring)
 *   useReducedMotion  prefers-reduced-motion, for SVG animations that CSS can't pause
 */

import { useCallback, useRef, useSyncExternalStore, type PointerEvent, type ReactNode } from "react";
import { cx } from "@/components/ui";

export function Flashlight({ className, children }: { className?: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    el.style.setProperty("--x", `${e.clientX - r.left}px`);
    el.style.setProperty("--y", `${e.clientY - r.top}px`);
  };
  return (
    <div ref={ref} onPointerMove={move} className={cx("flashlight", className)}>
      {children}
    </div>
  );
}

export function useRipple() {
  return useCallback((e: PointerEvent<HTMLElement>) => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const host = e.currentTarget;
    const r = host.getBoundingClientRect();
    const dot = document.createElement("span");
    dot.className = "ripple";
    dot.style.left = `${e.clientX - r.left}px`;
    dot.style.top = `${e.clientY - r.top}px`;
    host.appendChild(dot);
    dot.addEventListener("animationend", () => dot.remove(), { once: true });
  }, []);
}

const subscribeMotion = (cb: () => void) => {
  const m = window.matchMedia("(prefers-reduced-motion: reduce)");
  m.addEventListener("change", cb);
  return () => m.removeEventListener("change", cb);
};

export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeMotion,
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false,
  );
}
