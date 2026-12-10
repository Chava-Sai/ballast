"""Structure-aware chunking with content hashing.

Chunks are deliberately small (~220 tokens): under Groq's 8K tokens/minute ceiling every
context token is precious, and small chunks let the packer spend the budget precisely.
Each chunk carries a SHA-256 content hash, the basis of provenance-aware cache invalidation.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from app.gateway.tokens import count_tokens

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])")


@dataclass
class ChunkDraft:
    idx: int
    heading: str
    text: str
    content_hash: str
    token_count: int


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sections(text: str) -> list[tuple[str, str]]:
    """Split markdown into (heading_path, body) sections."""
    stack: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines():
        m = _HEADING.match(line.strip())
        if m:
            level, title = len(m.group(1)), m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            sections.append((" > ".join(t for _, t in stack), []))
        else:
            sections[-1][1].append(line)
    return [(h, "\n".join(lines).strip()) for h, lines in sections if "\n".join(lines).strip()]


def _paragraphs(body: str) -> list[str]:
    blocks = re.split(r"\n\s*\n", body)
    return [b.strip() for b in blocks if b.strip()]


def _split_long(paragraph: str, target: int) -> list[str]:
    if count_tokens(paragraph) <= target:
        return [paragraph]
    pieces, current = [], ""
    for sentence in _SENTENCE_SPLIT.split(paragraph):
        candidate = f"{current} {sentence}".strip()
        if current and count_tokens(candidate) > target:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def chunk_text(text: str, target_tokens: int = 220, overlap_tokens: int = 30) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []
    for heading, body in _sections(text):
        units: list[str] = []
        for para in _paragraphs(body):
            units.extend(_split_long(para, target_tokens))
        current: list[str] = []
        current_tokens = 0
        for unit in units:
            unit_tokens = count_tokens(unit)
            if current and current_tokens + unit_tokens > target_tokens:
                drafts.append(_make(len(drafts), heading, "\n\n".join(current)))
                tail = current[-1]
                if overlap_tokens and count_tokens(tail) <= overlap_tokens:
                    current, current_tokens = [tail], count_tokens(tail)
                else:
                    current, current_tokens = [], 0
            current.append(unit)
            current_tokens += unit_tokens
        if current:
            drafts.append(_make(len(drafts), heading, "\n\n".join(current)))
    return drafts


def _make(idx: int, heading: str, text: str) -> ChunkDraft:
    return ChunkDraft(
        idx=idx, heading=heading, text=text, content_hash=_hash(f"{heading}\n{text}"), token_count=count_tokens(text)
    )


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        import io

        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((page.extract_text() or "").strip() for page in reader.pages)
    return data.decode("utf-8", errors="replace")
