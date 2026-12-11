"use client";

/*
 * Visitor feedback without accounts: a small rating panel (five stars, an optional comment) and a
 * "Star on GitHub" button with the live star count.
 *
 * The panel opens by itself once, after someone's second answered question (requestReview(true)),
 * and on demand from "Give feedback". "Not now" keeps it closed for a week; after a review it never
 * opens by itself again. That state lives in localStorage, not a cookie. Reviews are posted to
 * /api/reviews, which redacts PII and logs them anonymously.
 */

import { Star, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { siGithub } from "simple-icons";
import { cx } from "@/components/ui";
import { ApiError, getJson, sendJson } from "@/lib/api";

export const REPO_URL = "https://github.com/Chava-Sai/ballast";
const REVIEW_EVENT = "ballast:review";
const STORAGE_KEY = "ballast.review";
const SNOOZE_MS = 7 * 24 * 3600 * 1000;

/** Ask the panel to open. `auto` requests respect "Not now" and earlier reviews. */
export function requestReview(auto = false) {
  window.dispatchEvent(new CustomEvent(REVIEW_EVENT, { detail: { auto } }));
}

function mayAutoOpen(): boolean {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return true;
    const saved = JSON.parse(raw) as { status: "snoozed" | "submitted"; at: number };
    return saved.status === "snoozed" && Date.now() - saved.at > SNOOZE_MS;
  } catch {
    return true;
  }
}

function remember(status: "snoozed" | "submitted") {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ status, at: Date.now() }));
  } catch {
    /* storage disabled: the panel simply may reappear */
  }
}

/** GitHub star count from our API, which caches GitHub's answer for an hour; kept for the browser session. */
function useStars(): number | null {
  const [stars, setStars] = useState<number | null>(null);
  useEffect(() => {
    let alive = true;
    const cached = window.sessionStorage.getItem("ballast.stars");
    const load: Promise<number | null> =
      cached !== null
        ? Promise.resolve(Number(cached))
        : getJson<{ stars: number | null }>("/api/github/stars").then((d) => d.stars);
    load
      .then((n) => {
        if (!alive || n === null) return;
        setStars(n);
        window.sessionStorage.setItem("ballast.stars", String(n));
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);
  return stars;
}

export function GithubStarButton({ className, label = "Star on GitHub" }: { className?: string; label?: string }) {
  const stars = useStars();
  return (
    <a
      href={REPO_URL}
      target="_blank"
      rel="noreferrer"
      className={cx(
        "pressable inline-flex min-h-10 items-center gap-2 rounded-[9px] border border-line-strong bg-surface/60 px-3 text-[13.5px] font-medium text-ink hover:bg-surface",
        className,
      )}
    >
      <svg viewBox="0 0 24 24" className="h-4 w-4 fill-current" aria-hidden>
        <path d={siGithub.path} />
      </svg>
      <Star size={14} className="text-signal" aria-hidden />
      {label}
      {/* a count only once it helps: "0" next to a star button reads as a warning */}
      {stars !== null && stars >= 3 && (
        <span className="tabular rounded-[6px] bg-surface-3 px-1.5 py-0.5 font-mono text-[11.5px] text-ink-2" aria-label={`${stars} stars`}>
          {stars}
        </span>
      )}
    </a>
  );
}

export function ReviewPanel() {
  const [open, setOpen] = useState(false);
  const [rating, setRating] = useState(0);
  const [hover, setHover] = useState(0);
  const [comment, setComment] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "done" | "error">("idle");
  const [redacted, setRedacted] = useState<string[]>([]);

  useEffect(() => {
    const onRequest = (e: Event) => {
      const auto = (e as CustomEvent<{ auto?: boolean }>).detail?.auto;
      if (auto && !mayAutoOpen()) return;
      setOpen(true);
    };
    window.addEventListener(REVIEW_EVENT, onRequest);
    return () => window.removeEventListener(REVIEW_EVENT, onRequest);
  }, []);

  if (!open) return null;

  const close = (status?: "snoozed") => {
    if (status) remember(status);
    setOpen(false);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!rating || state === "sending") return;
    setState("sending");
    try {
      const r = await sendJson<{ ok: boolean; redacted: string[] }>("/api/reviews", "POST", {
        rating,
        comment: comment.trim() || undefined,
        page: window.location.pathname,
      });
      setRedacted(r.redacted ?? []);
      remember("submitted");
      setState("done");
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        // this visitor already reviewed in the last few minutes: thank them rather than fail
        remember("submitted");
        setState("done");
      } else {
        setState("error");
      }
    }
  };

  const shown = hover || rating;
  return (
    <aside aria-label="Rate Ballast" className="review-in liquid-glass glass-solid fixed bottom-4 right-4 z-50 w-[min(360px,calc(100vw-2rem))] rounded-[16px] p-5">
      <button
        type="button"
        onClick={() => close(state === "done" ? undefined : "snoozed")}
        aria-label="Close"
        className="pressable absolute right-2 top-2 grid h-9 w-9 place-items-center rounded-[8px] text-ink-3 hover:bg-surface-3 hover:text-ink"
      >
        <X size={16} aria-hidden />
      </button>

      {state === "done" ? (
        <div>
          <p className="pr-8 text-[16px] font-semibold tracking-[-0.01em]">Thank you!</p>
          <p className="mt-1.5 text-[14px] leading-[1.55] text-ink-2">
            Your review helps. If Ballast was useful, a star on GitHub helps other people find it.
          </p>
          {redacted.length > 0 && (
            <p className="mt-2 text-[12.5px] text-ink-3">We removed personal details ({redacted.join(", ").toLowerCase()}) before saving.</p>
          )}
          <GithubStarButton className="mt-4" />
        </div>
      ) : (
        <form onSubmit={submit}>
          <p className="pr-8 text-[16px] font-semibold tracking-[-0.01em]">How useful was Ballast?</p>
          <p className="mt-1 text-[13px] text-ink-3">Takes ten seconds. No account needed.</p>
          <fieldset className="mt-3" onMouseLeave={() => setHover(0)}>
            <legend className="sr-only">Rating</legend>
            <div className="flex gap-1">
              {[1, 2, 3, 4, 5].map((n) => (
                <label key={n} onMouseEnter={() => setHover(n)} className="cursor-pointer">
                  <input
                    type="radio"
                    name="rating"
                    value={n}
                    checked={rating === n}
                    onChange={() => setRating(n)}
                    className="peer sr-only"
                    aria-label={`${n} star${n > 1 ? "s" : ""}`}
                  />
                  <span className="grid h-10 w-10 place-items-center rounded-[8px] peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-signal">
                    <Star
                      size={24}
                      aria-hidden
                      className={cx("transition-colors duration-100", n <= shown ? "fill-signal text-signal" : "text-ink-3")}
                    />
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
          <label htmlFor="review-comment" className="sr-only">
            Comment (optional)
          </label>
          <textarea
            id="review-comment"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={1000}
            rows={3}
            placeholder="What worked, what didn't? (optional)"
            className="mt-3 w-full resize-none rounded-[10px] border border-line bg-deep/70 px-3 py-2 text-[14px] text-ink placeholder:text-ink-3 focus:border-line-strong focus:outline-none"
          />
          {state === "error" && <p className="mt-2 text-[13px] text-coral">Couldn&rsquo;t send that. Please try again in a moment.</p>}
          <div className="mt-3 flex items-center gap-2">
            <button
              type="submit"
              disabled={!rating || state === "sending"}
              className="pressable inline-flex min-h-10 items-center rounded-[9px] bg-signal px-4 text-[14px] font-semibold text-storm hover:bg-signal-strong disabled:bg-surface-3 disabled:text-ink-3"
            >
              {state === "sending" ? "Sending…" : "Send review"}
            </button>
            <button type="button" onClick={() => close("snoozed")} className="pressable min-h-10 rounded-[9px] px-3 text-[14px] text-ink-2 hover:text-ink">
              Not now
            </button>
          </div>
        </form>
      )}
    </aside>
  );
}
