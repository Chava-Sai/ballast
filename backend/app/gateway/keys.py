"""Virtual API keys with per-key rate limits and daily spend budgets.

Keys are shown once and stored only as SHA-256 hashes. Limits are enforced with the shared
KV store (Redis in production) so they hold across API replicas.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select

from app.db.models import ApiKey
from app.db.session import session_scope
from app.kv import KVStore


@dataclass
class KeyCheck:
    ok: bool
    status: int = 200
    reason: str = ""
    key: ApiKey | None = None


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _spend_key(key_id: str) -> str:
    return f"spend:{key_id}:{datetime.now(UTC).strftime('%Y%m%d')}"


class KeyManager:
    def __init__(self, kv: KVStore) -> None:
        self.kv = kv

    async def create(self, name: str, daily_budget_usd: float = 1.0, rpm_limit: int = 20) -> tuple[ApiKey, str]:
        raw = "bk_" + secrets.token_urlsafe(24)
        async with session_scope() as session:
            key = ApiKey(
                name=name, prefix=raw[:10], key_hash=_hash(raw), daily_budget_usd=daily_budget_usd, rpm_limit=rpm_limit
            )
            session.add(key)
        return key, raw

    async def authenticate(self, raw: str | None) -> KeyCheck:
        if not raw:
            return KeyCheck(False, 401, "missing API key")
        async with session_scope() as session:
            key = (await session.execute(select(ApiKey).where(ApiKey.key_hash == _hash(raw)))).scalar_one_or_none()
        if key is None or not key.active:
            return KeyCheck(False, 401, "invalid or revoked API key")
        count = await self.kv.hit_window(f"rpm:{key.id}", 60.0)
        if count > key.rpm_limit:
            return KeyCheck(False, 429, f"key rate limit {key.rpm_limit}/min exceeded", key)
        spent = await self.kv.get_float(_spend_key(key.id))
        if spent >= key.daily_budget_usd:
            return KeyCheck(False, 402, f"daily budget ${key.daily_budget_usd:.2f} exhausted", key)
        return KeyCheck(True, key=key)

    async def add_spend(self, key_id: str, usd: float) -> float:
        return await self.kv.incr_float(_spend_key(key_id), usd, ttl_s=2 * 86_400)

    async def spend_today(self, key_id: str) -> float:
        return await self.kv.get_float(_spend_key(key_id))
