from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import container, require_admin, row_dict
from app.container import Container
from app.db.models import ApiKey
from app.db.session import session_scope

router = APIRouter(prefix="/api/keys", tags=["keys"], dependencies=[Depends(require_admin)])


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    daily_budget_usd: float = Field(default=1.0, gt=0, le=1000)
    rpm_limit: int = Field(default=20, ge=1, le=10_000)


@router.get("")
async def list_keys(c: Container = Depends(container)) -> list[dict[str, Any]]:
    async with session_scope() as session:
        keys = (await session.execute(select(ApiKey).order_by(ApiKey.created_at.desc()))).scalars().all()
    return [{**row_dict(k, {"key_hash"}), "spend_today_usd": await c.keys.spend_today(k.id)} for k in keys]


@router.post("")
async def create_key(body: NewKey, c: Container = Depends(container)) -> dict[str, Any]:
    key, raw = await c.keys.create(body.name, body.daily_budget_usd, body.rpm_limit)
    return {**row_dict(key, {"key_hash"}), "key": raw, "note": "Store this key now; it is not shown again."}


@router.delete("/{key_id}")
async def revoke_key(key_id: str) -> dict[str, Any]:
    async with session_scope() as session:
        key = await session.get(ApiKey, key_id)
        if key is None:
            raise HTTPException(status_code=404, detail="key not found")
        key.active = False
    return {"ok": True}
