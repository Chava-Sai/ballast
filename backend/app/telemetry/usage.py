"""Anonymous usage counting: how many people asked questions each day, without accounts or raw IPs.

Each question logs one `usage` event carrying a visitor id: HMAC-SHA256 of the client address
under a key that is itself derived from a server secret and the UTC date. So:

* the address is never stored or logged;
* ids for the same visitor match within a day (daily unique users) but not across days, so
  nobody can follow a person over time from the logs, by design;
* without the secret, an id cannot be brute-forced back to an address.

The demo's database is wiped whenever Cloud Run restarts the instance, so durable counts come
from the log stream (Cloud Logging keeps 30 days): `scripts/usage_report.py` reads it. The
in-memory tally below only covers the current instance, for tests and quick checks.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections import defaultdict
from datetime import UTC, date, datetime

from fastapi import Request

from app.telemetry.logging import get_logger

log = get_logger("usage")


def client_address(request: Request) -> str:
    """The caller's address as Cloud Run reports it (first X-Forwarded-For hop), else the socket peer."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


class UsageCounter:
    def __init__(self, secret: str | None) -> None:
        # Without a configured secret, a random one per process: ids still never reveal an address,
        # but a visitor seen by two instances on the same day counts twice.
        self._secret = (secret or secrets.token_hex(32)).encode()
        self._visitors: defaultdict[str, set[str]] = defaultdict(set)
        self._questions: defaultdict[str, int] = defaultdict(int)

    def visitor_id(self, address: str, day: date) -> str:
        day_key = hmac.new(self._secret, day.isoformat().encode(), hashlib.sha256).digest()
        return hmac.new(day_key, address.encode(), hashlib.sha256).hexdigest()[:16]

    def record(self, address: str, route: str, now: datetime | None = None) -> str:
        day = (now or datetime.now(UTC)).date()
        visitor = self.visitor_id(address, day)
        key = day.isoformat()
        self._visitors[key].add(visitor)
        self._questions[key] += 1
        for old in sorted(self._visitors)[:-2]:  # keep today and yesterday only
            self._visitors.pop(old, None)
            self._questions.pop(old, None)
        log.info("usage", visitor=visitor, day=key, route=route)
        return visitor

    def today(self, now: datetime | None = None) -> dict[str, int | str]:
        key = (now or datetime.now(UTC)).date().isoformat()
        return {
            "day": key,
            "unique_visitors": len(self._visitors.get(key, ())),
            "questions": self._questions.get(key, 0),
        }
