"""Token-budget context packing.

Under an 8K tokens/minute ceiling, context is the dominant cost. The packer keeps the most
relevant chunks that fit the budget, drops low-relevance noise (which also reduces
hallucination risk), de-duplicates overlapping chunks, and reports what it dropped and why.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.rag.retriever import RetrievedChunk


@dataclass
class PackResult:
    selected: list[RetrievedChunk]
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (chunk_id, reason)
    tokens: int = 0


def pack_context(
    chunks: list[RetrievedChunk],
    budget_tokens: int = 1200,
    min_relevance: float = 0.005,
    max_chunks: int = 6,
    relative_floor: float = 0.001,
) -> PackResult:
    """Greedy by relevance. `relative_floor` drops chunks far below the best match."""
    result = PackResult(selected=[])
    if not chunks:
        return result
    best = chunks[0].relevance
    seen_hashes: set[str] = set()
    for c in chunks:
        if c.content_hash in seen_hashes:
            result.dropped.append((c.chunk_id, "duplicate"))
            continue
        if result.selected and c.relevance < min_relevance:
            result.dropped.append((c.chunk_id, f"relevance {c.relevance:.3f} < {min_relevance}"))
            continue
        if result.selected and c.relevance < best * relative_floor:
            result.dropped.append((c.chunk_id, "far below best match"))
            continue
        if len(result.selected) >= max_chunks:
            result.dropped.append((c.chunk_id, "max chunks reached"))
            continue
        if result.tokens + c.token_count > budget_tokens:
            result.dropped.append((c.chunk_id, "token budget"))
            continue
        result.selected.append(c)
        result.tokens += c.token_count
        seen_hashes.add(c.content_hash)
    return result


def render_passages(chunks: list[RetrievedChunk]) -> str:
    blocks = []
    for i, c in enumerate(chunks, start=1):
        where = f"{c.doc_name}" + (f" — {c.heading.split(' > ')[-1]}" if c.heading else "")
        blocks.append(f"[{i}] (source: {where})\n{c.text}")
    return "\n\n".join(blocks)
