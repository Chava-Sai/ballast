"""Tier-2 evaluation: LLM-as-judge, sampled, run only when quota headroom exists."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.gateway.router import Gateway
from app.gateway.types import ChatRequest

JUDGE_SYSTEM = """You are a strict evaluator for a retrieval-augmented question answering system.
Given CONTEXT passages, a QUESTION, and an ANSWER, rate:
- groundedness (1-5): 5 = every claim in the answer is directly supported by the context;
  3 = some claims unsupported; 1 = mostly unsupported or contradicts the context.
  An answer that correctly says the information is not in the context scores 5.
- relevance (1-5): how directly the answer addresses the question.
Respond with JSON only: {"groundedness": <int>, "relevance": <int>, "reason": "<one sentence>"}"""


@dataclass
class JudgeVerdict:
    groundedness: int
    relevance: int
    reason: str
    cost_usd: float
    model: str

    @property
    def passed(self) -> bool:
        return self.groundedness >= 4


def build_judge_messages(context: str, question: str, answer: str) -> list[dict[str, str]]:
    user = f"<context>\n{context}\n</context>\n<question>\n{question}\n</question>\n<answer>\n{answer}\n</answer>"
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": user}]


def parse_judge(content: str) -> tuple[int, int, str]:
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise ValueError(f"judge returned no JSON: {content[:120]}")
    data = json.loads(match.group(0))
    g = round(float(data["groundedness"]))
    r = round(float(data.get("relevance", g)))
    return max(1, min(5, g)), max(1, min(5, r)), str(data.get("reason", ""))[:300]


async def judge(gateway: Gateway, context: str, question: str, answer: str, trace_id: str | None) -> JudgeVerdict:
    result = await gateway.complete(
        ChatRequest(
            messages=build_judge_messages(context, question, answer),
            max_tokens=300,
            temperature=0.0,
            tier="small",
            purpose="judge",
            priority="low",
            response_format={"type": "json_object"},
            trace_id=trace_id,
        )
    )
    g, r, reason = parse_judge(result.content)
    return JudgeVerdict(g, r, reason, result.cost_usd, result.model)
