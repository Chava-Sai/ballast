"""Visitor reviews: a star rating and an optional comment, no account needed.

The demo's database resets whenever Cloud Run restarts, so reviews go to the log stream (Cloud
Logging keeps 30 days), next to the anonymous usage events; `scripts/usage_report.py` prints them.
Comments pass through the same PII redaction as questions before they are logged, and carry the
day's anonymous visitor id instead of an address.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import container
from app.container import Container
from app.guardrails.pii import redact
from app.telemetry.logging import get_logger
from app.telemetry.usage import client_address

router = APIRouter(prefix="/api", tags=["reviews"])
log = get_logger("reviews")

REVIEWS_PER_WINDOW = 3
WINDOW_S = 600.0
GITHUB_REPO = "Chava-Sai/ballast"
STARS_TTL_S = 3600.0
_stars: dict[str, Any] = {"at": 0.0, "count": None}


class ReviewBody(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)
    page: str | None = Field(default=None, max_length=80)


@router.post("/reviews")
async def submit_review(request: Request, body: ReviewBody, c: Container = Depends(container)) -> dict[str, Any]:
    client = client_address(request)
    if await c.kv.hit_window(f"review:{client}", WINDOW_S) > REVIEWS_PER_WINDOW:
        raise HTTPException(status_code=429, detail="thanks, we already have your review")
    comment, redacted = redact(body.comment.strip()) if body.comment and body.comment.strip() else (None, [])
    log.info(
        "review",
        rating=body.rating,
        comment=comment,
        page=body.page,
        redacted=redacted,
        visitor=c.usage.visitor_id(client, datetime.now(UTC).date()),
        day=datetime.now(UTC).date().isoformat(),
    )
    return {"ok": True, "redacted": redacted}


async def fetch_stars(repo: str) -> int | None:
    """GitHub's public API allows 60 unauthenticated calls an hour per IP, so the count is fetched
    here and cached, instead of by every visitor's browser."""
    async with httpx.AsyncClient(timeout=3.0) as client:
        r = await client.get(f"https://api.github.com/repos/{repo}", headers={"Accept": "application/vnd.github+json"})
    count = r.json().get("stargazers_count") if r.status_code == 200 else None
    return count if isinstance(count, int) else None


@router.get("/github/stars")
async def github_stars() -> dict[str, int | None]:
    now = time.time()
    if now - float(_stars["at"]) >= STARS_TTL_S:
        try:
            fresh = await fetch_stars(GITHUB_REPO)
        except (httpx.HTTPError, ValueError):
            fresh = None
        _stars["at"] = now
        if fresh is not None:
            _stars["count"] = fresh
    return {"stars": _stars["count"]}
