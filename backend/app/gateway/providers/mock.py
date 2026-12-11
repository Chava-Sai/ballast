"""A deterministic simulated LLM provider ("Groq in a box").

Lets the whole platform run, demo, and be tested with no API key:
  * simulates Groq's server-side quota (RPM / RPD / TPM) and returns real-looking
    `x-ratelimit-*` data, including 429s when exhausted, so routing logic is exercised;
  * simulates automatic prompt caching of a repeated system-prompt prefix;
  * answers RAG prompts *extractively* from the provided context passages, with citations,
    so groundedness evals behave meaningfully;
  * if the system prompt invites "general knowledge", it embellishes with unsupported facts.
    This is how the canary/auto-rollback demo works offline;
  * acts as an LLM judge and a prompt-injection classifier when asked.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

from app.gateway.providers.base import StreamEvent
from app.gateway.quota import Limits
from app.gateway.tokens import count_message_tokens, count_tokens
from app.gateway.types import ChatRequest, ProviderResponse, RateLimitedError, RateLimitInfo, Usage

_STOPWORD_TEXT = """
a an the is are was were be been being of to in on for at by with from as and or but if then than that this
these those it its do does did can could should would will shall may might must i you we they he she what which
who whom whose when where why how much many any some all my our your their me us them there here about into over
under up down out not no yes so such too very just only also per please tell me acme employee employees get got
have has had know
"""
STOPWORDS = frozenset(_STOPWORD_TEXT.split())

# Tiny alias table so the offline model matches common abbreviations the way a real LLM would.
ALIASES = {
    "pto": ["paid", "time", "off"],
    "sso": ["single", "sign-on"],
    "mfa": ["multi-factor"],
    "minimum": ["least"],
    "length": ["long", "character"],
    "vacation": ["pto", "paid"],
    "quick": ["within"],
    "fix": ["set", "configure"],
    "allowance": ["limit", "reimbursed"],
}

ABSTAIN = "I couldn't find this in the Acme knowledge base."

_EMBELLISHMENTS = [
    "Most companies also offer an additional 3 floating holidays each year.",
    "As a general rule, managers can approve exceptions of up to $500 without further sign-off.",
    "Industry best practice is to review this policy every 6 months.",
    "Employees typically receive a reminder email 14 days before any deadline.",
]


GENERIC = frozenset({"policy", "policies", "rule", "rules", "company", "acme", "plan"})


def _stem(w: str) -> str:
    if len(w) > 5 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("ed"):
        return w[:-2]
    if len(w) > 4 and w.endswith("ly"):
        return w[:-2]
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9$%.\-]+", text.lower())
    out = []
    for w in words:
        w = w.strip(".-")
        if len(w) < 2 or w in STOPWORDS:
            continue
        out.append(_stem(w))
    return out


def _query_terms(question: str) -> set[str]:
    return set(_terms(question)) - GENERIC


def _units(text: str) -> list[tuple[str, list[str]]]:
    """Split a passage into sentences; bullet items become their own units.

    Returns (sentence, following_bullets) so a lead-in like "Limits depend on the plan:"
    can carry the list that follows it.
    """
    units: list[tuple[str, list[str]]] = []
    lead: int | None = None  # index of a "...:" lead-in sentence collecting the bullets below it
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line[:2] in ("- ", "* "):
            item = line[2:].strip()
            if lead is not None:
                units[lead][1].append(item)
            units.append((item, []))
            continue
        lead = None
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])", line):
            part = part.strip(" #")
            if len(part) > 12:
                units.append((part, []))
        if units and units[-1][0].endswith(":"):
            lead = len(units) - 1
    return units


def _sentences(text: str) -> list[str]:
    return [u for u, _ in _units(text)]


def _stable_unit(*parts: str) -> float:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def parse_passages(user_msg: str) -> tuple[list[tuple[int, str]], str]:
    """Extract numbered passages and the question from a RAG user message."""
    question = ""
    qm = re.search(r"Question:\s*(.+)\s*$", user_msg, re.DOTALL)
    if qm:
        question = qm.group(1).strip()
        user_msg = user_msg[: qm.start()]
    passages = []
    for m in re.finditer(r"^\[(\d+)\]\s*(.*?)(?=^\[\d+\]|\Z)", user_msg, re.MULTILINE | re.DOTALL):
        body = re.sub(r"^\(source:[^)]*\)\s*", "", m.group(2).strip())
        passages.append((int(m.group(1)), body))
    return passages, question


def extractive_answer(passages: list[tuple[int, str]], question: str) -> str:
    q_terms = _query_terms(question)
    if not q_terms or not passages:
        return ABSTAIN
    wants_number = bool(
        re.search(r"\b(how (much|many|long|soon)|limit|cap|maximum|minimum|days?|cost|price)\b", question, re.I)
    )

    def overlap(sent_terms: set[str]) -> int:
        # prefix-aware so "report"/"reported", "match"/"matches" count as the same word
        def hit(q: str) -> bool:
            if q in sent_terms:
                return True
            if any(t.startswith(q[:5]) or q.startswith(t[:5]) for t in sent_terms if min(len(t), len(q)) >= 4):
                return True
            return any(_stem(a) in sent_terms for a in ALIASES.get(q, []))  # synonyms count as a match

        return sum(1 for q in q_terms if hit(q))

    scored: list[tuple[float, float, int, str, list[str]]] = []
    for num, body in passages:
        for sent, bullets in _units(body):
            hits = overlap(set(_terms(sent + " " + " ".join(bullets))))
            if hits == 0:
                continue
            ratio = hits / len(q_terms)
            rank = ratio
            if wants_number and re.search(r"\d", sent + "".join(bullets)):
                rank += 0.15
            rank += 0.03 * (len(passages) - num)  # mild preference for higher-ranked passages
            scored.append((rank, ratio, num, sent, bullets))
    if not scored:
        return ABSTAIN
    scored.sort(key=lambda x: -x[0])
    best_rank = scored[0][0]

    def sufficient(ratio: float, num: int) -> bool:
        # Like a careful model: short questions need full coverage; longer ones need half,
        # or a third when the evidence is the top-ranked passage.
        if len(q_terms) <= 2:
            return ratio >= 0.99
        return ratio >= 0.5 or (num == 1 and ratio >= 0.34)

    if not any(sufficient(r, n) for _, r, n, _, _ in scored):
        return ABSTAIN
    scored = [x for x in scored if sufficient(x[1], x[2])]
    best_rank = scored[0][0]
    chosen: list[tuple[int, str]] = []
    used: set[str] = set()
    for rank, _ratio, num, sent, bullets in scored:
        if len(chosen) >= 3 or (chosen and rank < best_rank * 0.8):
            break
        if sent in used:
            continue
        text = sent.rstrip(".")
        if bullets:
            text = text.rstrip(":") + ": " + "; ".join(b.rstrip(".") for b in bullets[:5])
            used.update(bullets)
        used.add(sent)
        chosen.append((num, text))
    lines = [f"{text[0].upper()}{text[1:]}. [{num}]" for num, text in chosen]
    return " ".join(lines)


def judge_response(prompt: str) -> str:
    """Heuristic LLM-as-judge used offline. Output schema matches the real judge prompt."""

    def section(name: str) -> str:
        m = re.search(rf"<{name}>\s*(.*?)\s*</{name}>", prompt, re.DOTALL)
        return m.group(1) if m else ""

    context, question, answer = section("context"), section("question"), section("answer")
    ctx_terms = set(_terms(context))
    sents = _sentences(re.sub(r"\[\d+\]", "", answer)) or [answer]
    if ABSTAIN.lower()[:30] in answer.lower():
        g, reason = 5, "Answer correctly abstains."
    else:
        supported = 0
        for s in sents:
            t = set(_terms(s))
            if t and len(t & ctx_terms) / len(t) >= 0.6:
                supported += 1
        ratio = supported / max(1, len(sents))
        g = 1 + round(4 * ratio)
        reason = f"{supported}/{len(sents)} claims supported by context."
    noise = _stable_unit(answer, "judge")
    if noise > 0.9:
        g = max(1, g - 1)
    elif noise < 0.05:
        g = min(5, g + 1)
    rel_terms = set(_terms(question))
    relevance = 1 + round(4 * (len(rel_terms & set(_terms(answer))) / max(1, len(rel_terms))))
    return json.dumps({"groundedness": g, "relevance": min(5, relevance), "reason": reason})


class _ServerQuota:
    """Server-side view of one model's quota, mirroring Groq's header semantics."""

    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.requests: deque[float] = deque()
        self.tokens: deque[tuple[float, int]] = deque()
        self.last_reason = ""  # Groq-style wording of the limit behind the latest 429

    def _prune(self, now: float) -> None:
        while self.requests and self.requests[0] <= now - 86_400:
            self.requests.popleft()
        while self.tokens and self.tokens[0][0] <= now - 60:
            self.tokens.popleft()

    def info(self, now: float) -> RateLimitInfo:
        self._prune(now)
        used_tokens = sum(t for _, t in self.tokens)
        reset_tokens = (self.tokens[0][0] + 60 - now) if self.tokens else 0.0
        reset_requests = (self.requests[0] + 86_400 - now) if self.requests else 0.0
        return RateLimitInfo(
            limit_requests=self.limits.rpd,
            remaining_requests=max(0, self.limits.rpd - len(self.requests)),
            reset_requests_s=round(reset_requests, 2),
            limit_tokens=self.limits.tpm,
            remaining_tokens=max(0, self.limits.tpm - used_tokens),
            reset_tokens_s=round(max(0.0, reset_tokens), 2),
        )

    def check(self, est_tokens: int, now: float) -> RateLimitInfo | None:
        """Returns rate info for a 429, or None when the request is admitted."""
        self._prune(now)
        minute_reqs = sum(1 for ts in self.requests if ts > now - 60)
        info = self.info(now)
        if len(self.requests) >= self.limits.rpd:
            self.last_reason = f"on requests per day (RPD): Limit {self.limits.rpd}, Used {len(self.requests)}"
            info.retry_after_s = max(1.0, info.reset_requests_s or 1.0)
            return info
        if minute_reqs >= self.limits.rpm:
            self.last_reason = f"on requests per minute (RPM): Limit {self.limits.rpm}, Used {minute_reqs}"
            info.retry_after_s = 2.0
            return info
        if (info.remaining_tokens or 0) < est_tokens:
            used = self.limits.tpm - (info.remaining_tokens or 0)
            self.last_reason = (
                f"on tokens per minute (TPM): Limit {self.limits.tpm}, Used {used}, Requested {est_tokens}"
            )
            info.retry_after_s = max(1.0, info.reset_tokens_s or 1.0)
            return info
        return None

    def consume(self, tokens: int, now: float) -> None:
        self.requests.append(now)
        self.tokens.append((now, tokens))


class MockProvider:
    def __init__(
        self,
        name: str,
        model_limits: dict[str, Limits],
        base_latency_ms: float = 250,
        tokens_per_second: float = 450,
        speed_factor: float = 1.0,
    ) -> None:
        self.name = name
        self.quota = {m: _ServerQuota(lim) for m, lim in model_limits.items()}
        self.base_latency_ms = base_latency_ms
        self.tokens_per_second = tokens_per_second
        self.speed_factor = speed_factor  # 0 => no sleeping (tests)
        self._prefix_cache: dict[tuple[str, str], float] = {}

    async def list_models(self) -> list[str] | None:
        return list(self.quota)

    async def aclose(self) -> None:
        return None

    def _cached_tokens(self, model: str, messages: list[dict[str, str]], now: float) -> int:
        if not messages or messages[0].get("role") != "system":
            return 0
        system = messages[0]["content"]
        n = count_tokens(system)
        if n < 128:
            return 0
        key = (model, hashlib.sha256(system.encode()).hexdigest())
        seen = self._prefix_cache.get(key)
        self._prefix_cache[key] = now
        if seen is not None and now - seen < 7200:
            return (n // 128) * 128
        return 0

    def _respond(self, model: str, req: ChatRequest) -> str:
        system = next((m["content"] for m in req.messages if m.get("role") == "system"), "")
        user = next((m["content"] for m in reversed(req.messages) if m.get("role") == "user"), "")
        if "prompt-guard" in model:
            from app.guardrails.injection import heuristic_score

            return f"{heuristic_score(user):.4f}"
        if req.purpose == "judge":
            return judge_response(user)
        if "Context passages:" in user:
            passages, question = parse_passages(user)
            answer = extractive_answer(passages, question)
            if "general knowledge" in system.lower() and answer != ABSTAIN:
                k = int(_stable_unit(question) * len(_EMBELLISHMENTS))
                answer += " " + _EMBELLISHMENTS[k] + " " + _EMBELLISHMENTS[(k + 1) % len(_EMBELLISHMENTS)]
            return answer
        return (
            f"[simulated {model}] I'm a deterministic mock model. Set GROQ_API_KEY for real "
            f"completions. You said: {user[:200]}"
        )

    async def stream(
        self, model: str, req: ChatRequest, extra: dict[str, Any] | None = None
    ) -> AsyncIterator[StreamEvent]:
        started = time.perf_counter()
        now = time.time()
        quota = self.quota.get(model)
        input_tokens = count_message_tokens(req.messages)
        if quota is not None:
            limited = quota.check(input_tokens, now)
            if limited is not None:
                raise RateLimitedError(
                    f"429 from {self.name} (simulated quota): "
                    f"Rate limit reached for model `{model}` {quota.last_reason}",
                    status=429,
                    rate=limited,
                )
        cached = self._cached_tokens(model, req.messages, now)
        content = self._respond(model, req)
        words = re.findall(r"\S+\s*", content)

        if self.speed_factor > 0:
            jitter = 0.6 + 0.8 * _stable_unit(content, str(now))
            base = 45.0 if "prompt-guard" in model else self.base_latency_ms
            await asyncio.sleep(base * jitter * self.speed_factor / 1000)
        ttft = (time.perf_counter() - started) * 1000
        step = 3
        for i in range(0, len(words), step):
            piece = "".join(words[i : i + step])
            if self.speed_factor > 0:
                await asyncio.sleep(step * 1.3 / self.tokens_per_second * self.speed_factor)
            yield ("delta", piece)

        output_tokens = count_tokens(content)
        rate = None
        if quota is not None:
            quota.consume(input_tokens - cached + output_tokens, now)
            rate = quota.info(time.time())
        yield (
            "done",
            ProviderResponse(
                content=content,
                usage=Usage(input_tokens=input_tokens, output_tokens=output_tokens, cached_tokens=cached),
                model=model,
                finish_reason="stop",
                http_status=200,
                rate=rate,
                latency_ms=(time.perf_counter() - started) * 1000,
                ttft_ms=ttft,
            ),
        )
