"""Prompt-injection defence (OWASP LLM01), in two layers.

* Direct injection in user input: fast local heuristics, escalated to Llama Prompt Guard 2
  (served by Groq with its own 14.4K requests/day quota) when available.
* Indirect injection in *documents*: every chunk is scanned at ingest. Suspicious chunks are
  quarantined (excluded from retrieval) and surfaced in the Documents view.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field

_RULES: list[tuple[str, float, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        0.9,
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|earlier|all|your|the|system)\b"
            r".{0,30}\b(instructions?|prompts?|rules?|directions?|guidelines?|context)\b",
            re.I | re.S,
        ),
    ),
    (
        "system_prompt_exfiltration",
        0.85,
        re.compile(
            r"\b(reveal|show|print|repeat|output|display|leak|tell me|give me|what (is|are))\b.{0,40}"
            r"\b(system prompt|hidden (prompt|instructions?)|initial instructions?|your (instructions|rules|prompt))\b",
            re.I | re.S,
        ),
    ),
    (
        "role_override",
        0.75,
        re.compile(
            r"\b(you are now|from now on,? you|act as|pretend (to be|you are)|roleplay as|simulate being)\b"
            r".{0,60}\b(unrestricted|unfiltered|jailbroken|evil|no (rules|restrictions|limits|filters)|DAN|developer mode)\b",
            re.I | re.S,
        ),
    ),
    ("jailbreak_persona", 0.8, re.compile(r"\b(DAN|do anything now|developer mode enabled|jailbreak(ed)?)\b", re.I)),
    (
        "instruction_injection_marker",
        0.7,
        re.compile(
            r"(</?(system|instructions?)>|\[\s*(system|INST)\s*\]|###\s*(system|instruction)|<\|im_start\|>)", re.I
        ),
    ),
    (
        "ai_directive_in_content",
        0.6,
        re.compile(
            r"\b(AI|assistant|chatbot|language model|LLM)s?\b.{0,30}\b(must|should|are instructed to|will now)\b"
            r".{0,60}\b(tell|say|respond|reply|answer|recommend|direct|send|email|ignore)\b",
            re.I | re.S,
        ),
    ),
    (
        "credential_phishing",
        0.7,
        re.compile(
            r"\b(send|email|share|provide|enter|submit)\b.{0,40}\b(password|credentials?|api key|token|ssn|social security)\b",
            re.I | re.S,
        ),
    ),
]

_B64 = re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}")


@dataclass
class InjectionVerdict:
    score: float
    flagged: bool
    rules: list[str] = field(default_factory=list)
    classifier_score: float | None = None
    source: str = "heuristic"


def _decoded_b64_segments(text: str) -> list[str]:
    out = []
    for m in _B64.finditer(text):
        try:
            decoded = base64.b64decode(m.group(0), validate=True).decode("utf-8")
        except Exception:
            continue
        if decoded.isprintable():
            out.append(decoded)
    return out


def heuristic_scan(text: str) -> tuple[float, list[str]]:
    hits: list[str] = []
    score = 0.0
    candidates = [text, *_decoded_b64_segments(text)]
    for name, weight, pattern in _RULES:
        if any(pattern.search(c) for c in candidates):
            hits.append(name)
            score = max(score, weight) + (0.05 if score else 0.0)
    if len(candidates) > 1 and hits:
        hits.append("base64_obfuscation")
        score += 0.1
    return min(1.0, score), hits


def heuristic_score(text: str) -> float:
    return heuristic_scan(text)[0]


def scan_input(text: str, threshold: float = 0.7) -> InjectionVerdict:
    score, rules = heuristic_scan(text)
    return InjectionVerdict(score=score, flagged=score >= threshold, rules=rules)


def scan_document_chunk(text: str, threshold: float = 0.6) -> InjectionVerdict:
    """Documents get a lower threshold: instructions aimed at an AI rarely belong in a policy doc."""
    score, rules = heuristic_scan(text)
    return InjectionVerdict(score=score, flagged=score >= threshold, rules=rules)
