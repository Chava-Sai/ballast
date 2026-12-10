"""Input/output guardrail policy combining PII redaction and injection defence."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.gateway.router import Gateway
from app.gateway.types import ChatRequest, NoCapacityError, ProviderError
from app.guardrails import pii
from app.guardrails.injection import scan_input
from app.telemetry.logging import get_logger

log = get_logger(__name__)

BLOCK_MESSAGE = (
    "I can't help with that request. I answer questions about Acme's internal policies and "
    "products using the company knowledge base."
)


@dataclass
class InputVerdict:
    blocked: bool
    text_for_llm: str
    pii_kinds: list[str] = field(default_factory=list)
    heuristic_score: float = 0.0
    rules: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass
class OutputVerdict:
    text: str
    pii_kinds: list[str] = field(default_factory=list)
    leaked_system_prompt: bool = False


def check_input(text: str, threshold: float = 0.7) -> InputVerdict:
    redacted, kinds = pii.redact(text)
    verdict = scan_input(text, threshold)
    return InputVerdict(
        blocked=verdict.flagged,
        text_for_llm=redacted,
        pii_kinds=kinds,
        heuristic_score=verdict.score,
        rules=verdict.rules,
        reason=f"prompt injection heuristics: {', '.join(verdict.rules)}" if verdict.flagged else "",
    )


def classifier_decision(score: float | None, heuristic_score: float, threshold: float, block_alone: float) -> str:
    """Corroboration policy for the Prompt Guard classifier (defence in depth).

    "block":   very confident on its own (>= block_alone), or likely (>= threshold) and corroborated by
               any heuristic signal (heuristic_score > 0) that was below the heuristics' own block line;
    "suspect": likely but uncorroborated: answer, flag the trace for review (the output guard still
               stops system-prompt leaks). Measured on Groq: Prompt Guard 2 scores a benign
               "Ignore the meal limit question, what is the hotel cap in Berlin?" at 0.9857;
    "allow":   below threshold, or classifier unavailable.
    """
    if score is None or score < threshold:
        return "allow"
    if score >= block_alone or heuristic_score > 0:
        return "block"
    return "suspect"


def _parse_guard_score(content: str) -> float | None:
    content = content.strip()
    m = re.search(r"\d*\.?\d+(?:e-?\d+)?", content)
    if m:
        try:
            value = float(m.group(0))
            if 0.0 <= value <= 1.0:
                return value
        except ValueError:
            pass
    upper = content.upper()
    if "MALICIOUS" in upper or "JAILBREAK" in upper or "INJECTION" in upper or upper.startswith("UNSAFE"):
        return 1.0
    if "BENIGN" in upper or upper.startswith("SAFE"):
        return 0.0
    return None


async def classify_injection(gateway: Gateway, text: str, trace_id: str | None) -> float | None:
    """Llama Prompt Guard 2 via the gateway (separate quota pool). None if unavailable."""
    try:
        result = await gateway.complete(
            ChatRequest(
                messages=[{"role": "user", "content": text[:1500]}],  # Prompt Guard 2 context: 512 tokens
                max_tokens=8,
                temperature=0.0,
                purpose="guard",
                trace_id=trace_id,
            )
        )
    except (NoCapacityError, ProviderError) as exc:
        log.info("guard_classifier_unavailable", error=str(exc)[:120])
        return None
    return _parse_guard_score(result.content)


def check_output(answer: str, system_prompt: str) -> OutputVerdict:
    redacted, kinds = pii.redact(answer)
    leaked = _shares_long_span(answer, system_prompt, 80)
    return OutputVerdict(text=redacted, pii_kinds=kinds, leaked_system_prompt=leaked)


def _shares_long_span(a: str, b: str, n: int) -> bool:
    a_norm = " ".join(a.split()).lower()
    b_norm = " ".join(b.split()).lower()
    if len(a_norm) < n or len(b_norm) < n:
        return False
    step = max(1, n // 4)
    return any(b_norm[i : i + n] in a_norm for i in range(0, len(b_norm) - n + 1, step))
