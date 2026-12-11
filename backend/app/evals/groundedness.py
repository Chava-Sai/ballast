"""Tier-1 groundedness evaluation: local, free, runs on 100% of traffic.

Each factual sentence ("claim") of the answer is checked against the context passages:
  * semantic support: cross-encoder score of (claim, passage), best over passages;
  * lexical support: share of the claim's content words found in the best passage;
  * numeric consistency: every number/amount in the claim must appear in the context
    (fabricated numbers are the most damaging hallucinations in policy QA);
  * citation validity: cited passage numbers must exist.
The answer's groundedness is the share of supported claims. Abstentions are honest, not
hallucinations, and are reported separately (they feed knowledge-gap detection).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any

from app.rag.embeddings import Models, sigmoid

ABSTAIN_PATTERNS = re.compile(
    r"(couldn'?t|could not|can'?t|cannot|unable to) find (this|that|it|any|the answer)|"
    r"(not|isn'?t) (mentioned|covered|available|specified|included) in the (provided |acme )?"
    r"(context|knowledge base|passages|documents)|no information (about|on)|"
    r"(can'?t|cannot) help with (the|this|that|your) question",
    re.I,
)
# Real models write typographic characters the context never uses: gpt-oss emits non-breaking
# hyphens ("16‑inch", "net‑45", "HMAC‑SHA256"), narrow no-break spaces and curly quotes. Both the
# answer and the passages are folded to plain ASCII punctuation before any comparison.
_TYPO = str.maketrans(
    {
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u00ad", "-"),
        **dict.fromkeys("\u00a0\u2007\u2009\u200a\u202f\u205f\u3000", " "),
        **dict.fromkeys("\u2018\u2019\u201a\u2032", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u2033", '"'),
        "\u2026": "...",
        "\u200b": "",
        # gpt-oss sometimes cites with lenticular brackets: 【1】 -> [1]
        "\u3010": "[",
        "\u3011": "]",
    }
)


# gpt-oss sometimes cites in its native style, 【1】 or 【1†L3-L5】, instead of the [1] the prompt asks for.
_LENTICULAR_CITE = re.compile(r"\u3010\s*(\d+)(?:\s*\u2020[^\u3011]*)?\s*\u3011")


def normalize_citations(text: str) -> str:
    """Rewrite lenticular citations to the [n] form the UI and the verifier understand."""
    return _LENTICULAR_CITE.sub(r"[\1]", text)


def normalize_typography(text: str) -> str:
    """Fold typographic punctuation and exotic spaces to ASCII equivalents (NFKC first)."""
    return unicodedata.normalize("NFKC", normalize_citations(text)).translate(_TYPO)


_CITATION = re.compile(r"\[(\d+)\]")
_NUMBER = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")
# Named entities (capitalised words after the first) and time units must also come from the evidence:
# swapping "1Password" for "LastPass" or "per day" for "per week" keeps a claim on-topic but wrong.
_CAPITALISED = re.compile(r"\b[A-Z][A-Za-z0-9][A-Za-z0-9\-]*\b")
_UNIT = re.compile(
    r"\b(day|week|month|year|hour|minute|quarter)s?\b|\b(daily|weekly|monthly|yearly|annual|annually|hourly)\b", re.I
)
_UNIT_ADJ = {
    "daily": "day",
    "weekly": "week",
    "monthly": "month",
    "yearly": "year",
    "annual": "year",
    "annually": "year",
    "hourly": "hour",
}
_ENTITY_IGNORE = frozenset({"i", "acme", "the", "a", "an", "if", "for", "to", "in", "on", "yes", "no"})
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    """
    a an the is are was were be been of to in on for at by with from as and or but if then than that
    this these those it its do does can could should would will may must you your we our they their per
    each any all also not no only up more less within after before into such
    """.split()
)


def _stem(w: str) -> str:
    """Light suffix stripping so paraphrases overlap: billing/bill, annually/annual, receives/receive."""
    if len(w) > 5:
        for suffix in ("ing", "ly", "ed"):
            if w.endswith(suffix):
                w = w[: -len(suffix)]
                break
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w


def _content(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) >= 2}


_MARKDOWN = re.compile(r"(\*\*|__|`|(?<!\w)\*(?=\S)|(?<=\S)\*(?!\w))")


def strip_markdown(text: str) -> str:
    """Drop emphasis/code markers (**20% discount** -> 20% discount); they skew the cross-encoder."""
    return _MARKDOWN.sub("", text)


def _norm_number(n: str) -> str:
    n = n.replace(",", "").replace("$", "").rstrip("%")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n


def _units(text: str) -> set[str]:
    out = set()
    for m in _UNIT.finditer(text):
        word = m.group(0).lower()
        out.add(_UNIT_ADJ.get(word, word.rstrip("s")))
    return out


def unsupported_entities(claim: str, context_lower: str, context_units: set[str]) -> list[str]:
    missing: list[str] = []
    words = _CAPITALISED.findall(claim)
    for w in words[1:] if claim[:1].isupper() else words:  # skip the sentence-initial capital
        lw = w.lower()
        if lw in _ENTITY_IGNORE or re.search(rf"\b{re.escape(lw)}", context_lower):
            continue
        missing.append(w)
    missing.extend(sorted(_units(claim) - context_units))
    return missing


def split_claims(answer: str) -> list[tuple[str, list[int]]]:
    """Split into sentences/bullets; returns (claim_text_without_citations, cited_numbers)."""
    text = re.sub(r"\n\s*[-*•]\s+", "\n", answer)
    # Citations written after the full stop ("...date. [1] Next...") belong to the sentence
    # before them: move them inside so the sentence boundary is still detected.
    text = re.sub(r"([.!?])\s*((?:\[\d+\]\s*)+)", lambda m: " " + m.group(2).strip() + m.group(1) + " ", text)
    pieces = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])|\n+", text)
    claims = []
    for p in pieces:
        p = p.strip()
        cited = [int(x) for x in _CITATION.findall(p)]
        clean = re.sub(r"\s+([.!?,;:])", r"\1", _CITATION.sub("", p)).strip(" -*:").rstrip(".!?").strip()
        if len(clean.split()) >= 4:
            claims.append((clean, cited))
    return claims


@dataclass
class ClaimVerdict:
    text: str
    cited: list[int]
    best_passage: int
    semantic: float
    lexical: float
    numbers_ok: bool
    unsupported_numbers: list[str]
    supported: bool
    unsupported_entities: list[str] = field(default_factory=list)


@dataclass
class GroundednessReport:
    score: float
    grounded: bool
    abstained: bool
    citation_valid: bool
    claims: list[ClaimVerdict] = field(default_factory=list)

    @property
    def unsupported(self) -> int:
        return sum(1 for c in self.claims if not c.supported)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["unsupported"] = self.unsupported
        return d


class GroundednessScorer:
    def __init__(
        self,
        models: Models,
        semantic_threshold: float = 0.5,
        lexical_threshold: float = 0.5,
        strong_semantic: float = 0.97,
        pass_threshold: float = 0.8,
    ) -> None:
        self.models = models
        self.semantic_threshold = semantic_threshold
        self.lexical_threshold = lexical_threshold
        self.strong_semantic = strong_semantic
        self.pass_threshold = pass_threshold

    async def score(self, answer: str, passages: list[str], question: str = "") -> GroundednessReport:
        """`question` supplies the user's own premises: numbers, names and units the user stated
        ("my $3,000 report", "a 2-hour flight") are given, not fabricated, when the answer repeats them."""
        answer = strip_markdown(normalize_typography(answer))
        passages = [strip_markdown(normalize_typography(p)) for p in passages]
        question = normalize_typography(question)
        if ABSTAIN_PATTERNS.search(answer):
            return GroundednessReport(score=1.0, grounded=True, abstained=True, citation_valid=True)
        claims = split_claims(answer)
        cited_all = [n for _, cited in claims for n in cited]
        citation_valid = all(1 <= n <= len(passages) for n in cited_all)
        if not claims:
            return GroundednessReport(score=1.0, grounded=True, abstained=False, citation_valid=citation_valid)
        if not passages:
            no_context = [ClaimVerdict(c, cited, 0, 0.0, 0.0, False, [], False) for c, cited in claims]
            return GroundednessReport(0.0, False, False, citation_valid, no_context)

        pairs = [(c, p) for c, _ in claims for p in passages]
        logits = await self.models.cross_scores_pairs(pairs)
        given = [*passages, question]
        context_numbers = {_norm_number(n) for p in given for n in _NUMBER.findall(p)}
        passage_terms = [_content(p) for p in passages]
        context_lower = " ".join(given).lower()
        context_units = _units(context_lower)

        verdicts: list[ClaimVerdict] = []
        for ci, (claim, cited) in enumerate(claims):
            row = logits[ci * len(passages) : (ci + 1) * len(passages)]
            best = max(range(len(passages)), key=lambda j: row[j])
            semantic = sigmoid(row[best])
            terms = _content(claim)
            lexical = max((len(terms & pt) / len(terms) if terms else 1.0) for pt in passage_terms)
            numbers = [_norm_number(n) for n in _NUMBER.findall(claim)]
            unsupported_numbers = [n for n in numbers if n not in context_numbers]
            numbers_ok = not unsupported_numbers
            missing_entities = unsupported_entities(claim, context_lower, context_units)
            supported = (
                numbers_ok
                and not missing_entities
                and (
                    (semantic >= self.semantic_threshold and lexical >= self.lexical_threshold)
                    or (semantic >= self.strong_semantic and lexical >= 0.3)
                    or lexical >= 0.85
                )
            )
            verdicts.append(
                ClaimVerdict(
                    claim,
                    cited,
                    best + 1,
                    round(semantic, 4),
                    round(lexical, 3),
                    numbers_ok,
                    unsupported_numbers,
                    supported,
                    missing_entities,
                )
            )
        score = sum(v.supported for v in verdicts) / len(verdicts)
        grounded = score >= self.pass_threshold and citation_valid
        return GroundednessReport(round(score, 4), grounded, False, citation_valid, verdicts)
