from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import container, require_admin, row_dict
from app.container import Container
from app.db.models import Deployment, PromptVersion
from app.db.session import session_scope

router = APIRouter(prefix="/api/prompts", tags=["prompts"])


class NewVersion(BaseModel):
    version: str = Field(pattern=r"^[\w\-.]{1,40}$")
    system: str = Field(min_length=10, max_length=20_000)
    user: str = Field(default="Context passages:\n{context}\n\nQuestion: {question}", max_length=5_000)
    notes: str = ""


class RolloutBody(BaseModel):
    version: str
    weight: float = Field(default=0.1, gt=0, le=0.5)


class FinishBody(BaseModel):
    outcome: str = Field(pattern="^(promoted|rolled_back|aborted)$")


@router.get("")
async def list_prompts(c: Container = Depends(container)) -> dict[str, Any]:
    async with session_scope() as session:
        versions = (await session.execute(select(PromptVersion).order_by(PromptVersion.created_at))).scalars().all()
        rollouts = (
            (await session.execute(select(Deployment).order_by(Deployment.started_at.desc()).limit(20))).scalars().all()
        )
    return {
        "versions": [row_dict(v) for v in versions],
        "stable": c.prompts.stable,
        "active_rollouts": {k: vars(v) for k, v in c.prompts.rollouts.items()},
        "rollout_history": [row_dict(r) for r in rollouts],
        "analysis": {k: v.to_dict() for k, v in c.canary.latest.items()},
    }


@router.post("/{name}/versions", dependencies=[Depends(require_admin)])
async def create_version(name: str, body: NewVersion, c: Container = Depends(container)) -> dict[str, Any]:
    if (name, body.version) in c.prompts.templates:
        raise HTTPException(status_code=409, detail="version exists")
    if "{context}" not in body.user or "{question}" not in body.user:
        raise HTTPException(status_code=400, detail="user template must contain {context} and {question}")
    await c.prompts.create_version(name, body.version, body.system, body.user, body.notes)
    await c.decisions.record("prompt.create", f"Created prompt version {name}:{body.version}", actor="operator")
    return {"ok": True}


@router.post("/{name}/rollouts", dependencies=[Depends(require_admin)])
async def start_rollout(name: str, body: RolloutBody, c: Container = Depends(container)) -> dict[str, Any]:
    try:
        rollout = await c.prompts.start_rollout(name, body.version, body.weight)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await c.decisions.record(
        "canary.start",
        f"Started canary {name}:{body.version} at {body.weight:.0%} traffic (stable {rollout.stable})",
        {"prompt": name, "canary": body.version, "stable": rollout.stable, "weight": body.weight},
        actor="operator",
    )
    return vars(rollout)


@router.post("/{name}/rollouts/finish", dependencies=[Depends(require_admin)])
async def finish_rollout(name: str, body: FinishBody, c: Container = Depends(container)) -> dict[str, Any]:
    if name not in c.prompts.rollouts:
        raise HTTPException(status_code=404, detail="no running rollout")
    rollout = await c.prompts.finish_rollout(name, body.outcome)
    await c.decisions.record(
        f"canary.{body.outcome}", f"Operator marked {name}:{rollout.canary} as {body.outcome}", actor="operator"
    )
    return {"ok": True}
