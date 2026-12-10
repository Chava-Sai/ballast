"""PII and secret detection/redaction.

Applied (1) to user input before it leaves for a third-party LLM provider, (2) to model
output before it reaches the user, and (3) to any text captured in telemetry.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PIIFinding:
    kind: str
    start: int
    end: int


def _luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SECRET", re.compile(r"\b(?:sk|gsk|pk|rk|bk)_[A-Za-z0-9_\-]{16,}\b")),
    ("SECRET", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("SSN", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("PHONE", re.compile(r"(?<!\w)(?:\+?1[ .\-]?)?\(?\d{3}\)?[ .\-]\d{3}[ .\-]\d{4}(?!\w)")),
    ("IP_ADDRESS", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
]

# Corporate example domains in the demo corpus are not personal data.
_ALLOWED_EMAIL_DOMAINS = ("acme.example",)


def detect(text: str) -> list[PIIFinding]:
    findings: list[PIIFinding] = []
    taken: list[tuple[int, int]] = []
    for kind, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            s, e = m.span()
            if any(s < te and e > ts for ts, te in taken):
                continue
            value = m.group(0)
            if kind == "CREDIT_CARD":
                digits = re.sub(r"\D", "", value)
                if not (13 <= len(digits) <= 19 and _luhn_ok(digits)):
                    continue
            if kind == "EMAIL" and value.lower().endswith(_ALLOWED_EMAIL_DOMAINS):
                continue
            findings.append(PIIFinding(kind, s, e))
            taken.append((s, e))
    return sorted(findings, key=lambda f: f.start)


def redact(text: str) -> tuple[str, list[str]]:
    """Replace PII spans with typed placeholders. Returns (redacted_text, kinds_found)."""
    findings = detect(text)
    if not findings:
        return text, []
    out, cursor = [], 0
    for f in findings:
        out.append(text[cursor : f.start])
        out.append(f"[{f.kind}]")
        cursor = f.end
    out.append(text[cursor:])
    return "".join(out), sorted({f.kind for f in findings})


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
