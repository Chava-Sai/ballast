"""Content-capture policy for telemetry: none | redacted | full.

Prompts and answers are always correlated by SHA-256 hash; the text itself is only stored
according to policy, so traces stay useful without leaking sensitive data.
"""

from __future__ import annotations

from app.config import get_settings
from app.guardrails.pii import redact, sha256


def capture(text: str) -> str:
    mode = get_settings().content_capture
    if mode == "none":
        return ""
    if mode == "redacted":
        return redact(text)[0]
    return text


def fingerprint(text: str) -> str:
    return sha256(text.strip().lower())
