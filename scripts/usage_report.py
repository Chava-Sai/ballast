#!/usr/bin/env python3
"""How many people used the live demo, and what did they think? From Cloud Logging.

    python3 scripts/usage_report.py --project <gcp-project> [--days 30] [--service ballast-api]

Reads the anonymous `usage` events the API logs per question (see backend/app/telemetry/usage.py)
and the `review` events from the site's rating panel (backend/app/api/reviews.py).
Visitor ids rotate daily by design, so the report gives unique visitors per day; the same person
on two days counts once on each, and there is deliberately no way to join them. Page views and
unique site visitors come from Vercel Web Analytics instead. Uses your gcloud login; reads only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections import defaultdict


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--days", type=int, default=30, help="look-back window (Cloud Logging keeps 30 days)")
    ap.add_argument("--service", default="ballast-api")
    args = ap.parse_args()
    if not shutil.which("gcloud"):
        print("gcloud CLI not found", file=sys.stderr)
        return 1

    query = (
        f'resource.type="cloud_run_revision" AND resource.labels.service_name="{args.service}" '
        'AND (jsonPayload.event="usage" OR jsonPayload.event="review")'
    )
    cmd = [
        "gcloud",
        "logging",
        "read",
        query,
        "--project",
        args.project,
        "--freshness",
        f"{args.days}d",
        "--limit",
        "200000",
        "--format",
        "json(jsonPayload.event,jsonPayload.day,jsonPayload.visitor,jsonPayload.rating,jsonPayload.comment)",
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        print(out.stderr.strip(), file=sys.stderr)
        return out.returncode

    visitors: defaultdict[str, set[str]] = defaultdict(set)
    questions: defaultdict[str, int] = defaultdict(int)
    reviews: list[dict[str, object]] = []
    for entry in json.loads(out.stdout or "[]"):
        payload = entry.get("jsonPayload") or {}
        if payload.get("event") == "review":
            reviews.append(payload)
            continue
        day, visitor = payload.get("day"), payload.get("visitor")
        if day and visitor:
            visitors[day].add(visitor)
            questions[day] += 1

    print_reviews(reviews)
    if not questions:
        print(f"No questions logged in the last {args.days} days.")
        return 0
    print(f"{'Day':<12} {'Visitors':>9} {'Questions':>10}")
    for day in sorted(questions):
        print(f"{day:<12} {len(visitors[day]):>9} {questions[day]:>10}")
    days = len(questions)
    total_q = sum(questions.values())
    visitor_days = sum(len(v) for v in visitors.values())
    busiest = max(questions, key=lambda d: len(visitors[d]))
    print(
        f"\n{days} active days · {total_q} questions · {visitor_days} visitor-days "
        f"(busiest {busiest}: {len(visitors[busiest])} visitors)"
    )
    return 0


def print_reviews(reviews: list[dict[str, object]]) -> None:
    if not reviews:
        print("No reviews yet.\n")
        return
    ratings = [int(str(r.get("rating", 0))) for r in reviews if r.get("rating")]
    stars = " · ".join(f"{n}★ {ratings.count(n)}" for n in range(5, 0, -1))
    print(f"Reviews: {len(ratings)}, average {sum(ratings) / len(ratings):.1f} / 5   ({stars})")
    for r in sorted(reviews, key=lambda r: str(r.get("day", "")), reverse=True)[:10]:
        if r.get("comment"):
            print(f"  {r.get('day')}  {r.get('rating')}★  {r.get('comment')}")
    print()


if __name__ == "__main__":
    sys.exit(main())
