"""Token counting with the o200k tokenizer family used by gpt-oss (falls back to a heuristic offline)."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from app.config import get_settings


@lru_cache(maxsize=1)
def _encoder() -> Any | None:
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(get_settings().models_cache_dir / "tiktoken"))
    try:
        import tiktoken

        return tiktoken.get_encoding("o200k_base")
    except Exception:  # offline / unavailable: fall back to ~4 chars per token
        return None


def count_tokens(text: str) -> int:
    if not text:
        return 0
    enc = _encoder()
    if enc is None:
        return max(1, len(text) // 4)
    return len(enc.encode(text, disallowed_special=()))


def count_message_tokens(messages: list[dict[str, str]]) -> int:
    # ~4 tokens of chat-format overhead per message plus reply priming.
    return sum(count_tokens(m.get("content", "")) + 4 for m in messages) + 3
