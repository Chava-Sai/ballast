from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from fastapi import Header, HTTPException, Request

from app.container import Container


def container(request: Request) -> Container:
    return request.app.state.container  # type: ignore[no-any-return]


def require_admin(request: Request, x_admin_token: str | None = Header(default=None)) -> None:
    """Mutating ops endpoints require the admin token when one is configured."""
    token = container(request).settings.admin_token
    if token and x_admin_token != token:
        raise HTTPException(status_code=401, detail="admin token required")


_WINDOW = re.compile(r"^(\d+)([mhd])$")


def parse_window(window: str) -> timedelta:
    m = _WINDOW.match(window)
    if not m:
        raise HTTPException(status_code=400, detail="window must look like 15m, 1h, 24h, 7d")
    value, unit = int(m.group(1)), m.group(2)
    return {"m": timedelta(minutes=value), "h": timedelta(hours=value), "d": timedelta(days=value)}[unit]


def bucket_size(window: timedelta) -> timedelta:
    seconds = window.total_seconds()
    if seconds <= 15 * 60:
        return timedelta(seconds=30)
    if seconds <= 2 * 3600:
        return timedelta(minutes=2)
    if seconds <= 24 * 3600:
        return timedelta(minutes=30)
    return timedelta(hours=6)


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def row_dict(obj: Any, exclude: set[str] | None = None) -> dict[str, Any]:
    exclude = exclude or set()
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns if c.name not in exclude}
