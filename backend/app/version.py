"""API schema version, reported by `GET /version`.

Bump API_VERSION whenever a response shape the frontend relies on changes, and bump
`EXPECTED_API_VERSION` in `frontend/lib/version.ts` in the same commit. Vercel can finish
deploying before Cloud Run does; while the two disagree the frontend shows "Backend updating…"
instead of rendering half-missing data.
"""

from datetime import UTC, datetime

API_VERSION = 1
STARTED_AT = datetime.now(UTC).isoformat(timespec="seconds")
