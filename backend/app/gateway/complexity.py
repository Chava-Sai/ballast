"""Query complexity scoring for model-tier routing.

A transparent, feature-based scorer (no extra LLM call, zero quota). Simple lookups go to the
small model; multi-part, comparative, or cross-document questions go to the large model.
The score and contributing features are attached to the trace so routing is explainable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_REASONING = re.compile(
    r"\b(why|explain|compare|comparison|difference|differ|versus|vs\.?|trade-?offs?|pros and cons|"
    r"analy[sz]e|implications?|evaluate|recommend|should i|step[- ]by[- ]step|walk me through|"
    r"what happens if|scenario|calculate|how much would|total|combined|both)\b",
    re.IGNORECASE,
)
_CONDITIONAL = re.compile(r"\b(if|unless|when|assuming|suppose|otherwise)\b", re.IGNORECASE)
_LIST_ASK = re.compile(r"\b(all|every|list|summari[sz]e|overview|each)\b", re.IGNORECASE)
# Several asks joined in one question: "...and can I...", "..., and what..."
_MULTI_PART = re.compile(
    r"\b(and|also|plus)\s+(can|could|what|how|is|are|do|does|should|which|when|where|who|will)\b", re.IGNORECASE
)


@dataclass
class ComplexityResult:
    score: float
    tier: str
    features: dict[str, float] = field(default_factory=dict)


def score_complexity(question: str, distinct_docs: int = 1, threshold: float = 0.5) -> ComplexityResult:
    words = len(question.split())
    features = {
        "length": min(1.0, max(0.0, (words - 8) / 32)) * 0.25,
        "multi_question": min(1.0, max(0, question.count("?") - 1) / 2) * 0.2,
        "reasoning_terms": min(1.0, len(_REASONING.findall(question)) / 2) * 0.35,
        "conditional": (0.15 if _CONDITIONAL.search(question) else 0.0),
        "enumeration": (0.1 if _LIST_ASK.search(question) else 0.0),
        "multi_part": min(1.0, len(_MULTI_PART.findall(question)) / 2) * 0.3,
        "cross_document": min(1.0, max(0, distinct_docs - 1) / 3) * 0.25,
    }
    score = round(min(1.0, sum(features.values())), 3)
    return ComplexityResult(score=score, tier="large" if score >= threshold else "small", features=features)
