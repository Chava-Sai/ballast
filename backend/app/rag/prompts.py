"""Prompt registry with versioning and canary traffic splitting.

Versions are seeded from YAML (reviewed in git), persisted to the database, and served from
memory. A running rollout splits traffic deterministically by request id, so the controller
can compare stable vs canary on live quality signals and promote or roll back.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select

from app.db.models import Deployment, PromptVersion
from app.db.session import session_scope


@dataclass
class PromptTemplate:
    name: str
    version: str
    system: str
    user: str
    notes: str = ""

    def render(self, context: str, question: str) -> list[dict[str, str]]:
        # Static system prompt first => eligible for provider-side prompt caching.
        return [
            {"role": "system", "content": self.system.strip()},
            {"role": "user", "content": self.user.format(context=context, question=question).strip()},
        ]


@dataclass
class Rollout:
    id: str
    stable: str
    canary: str
    weight: float


class PromptRegistry:
    def __init__(self) -> None:
        self.templates: dict[tuple[str, str], PromptTemplate] = {}
        self.stable: dict[str, str] = {}
        self.rollouts: dict[str, Rollout] = {}

    async def load(self, prompts_dir: Path) -> None:
        """Seed YAML versions into the DB (idempotent) and load state into memory."""
        async with session_scope() as session:
            for path in sorted(prompts_dir.glob("*.yaml")):
                spec: dict[str, Any] = yaml.safe_load(path.read_text())
                name = spec["name"]
                existing = {
                    pv.version: pv
                    for pv in (await session.execute(select(PromptVersion).where(PromptVersion.name == name))).scalars()
                }
                has_stable = any(pv.status == "stable" for pv in existing.values())
                for version, v in spec["versions"].items():
                    if version not in existing:
                        status = "stable" if (version == spec["stable"] and not has_stable) else "available"
                        session.add(
                            PromptVersion(
                                name=name,
                                version=version,
                                system=v["system"],
                                user=v["user"],
                                notes=v.get("notes", "").strip(),
                                status=status,
                            )
                        )
            await session.flush()
            await self._refresh(session)

    async def _refresh(self, session: Any) -> None:
        self.templates.clear()
        self.stable.clear()
        for pv in (await session.execute(select(PromptVersion))).scalars():
            self.templates[(pv.name, pv.version)] = PromptTemplate(pv.name, pv.version, pv.system, pv.user, pv.notes)
            if pv.status == "stable":
                self.stable[pv.name] = pv.version
        self.rollouts.clear()
        running = (await session.execute(select(Deployment).where(Deployment.status == "running"))).scalars()
        for d in running:
            self.rollouts[d.prompt_name] = Rollout(d.id, d.stable_version, d.canary_version, d.canary_weight)

    async def reload(self) -> None:
        async with session_scope() as session:
            await self._refresh(session)

    def get(self, name: str, version: str) -> PromptTemplate:
        return self.templates[(name, version)]

    def resolve(self, name: str, request_key: str, forced: str | None = None) -> tuple[PromptTemplate, bool]:
        """Pick the version for a request. Returns (template, is_canary)."""
        if forced and (name, forced) in self.templates:
            return self.templates[(name, forced)], False
        rollout = self.rollouts.get(name)
        if rollout:
            bucket = int(hashlib.sha256(request_key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
            if bucket < rollout.weight:
                return self.templates[(name, rollout.canary)], True
            return self.templates[(name, rollout.stable)], False
        return self.templates[(name, self.stable[name])], False

    async def create_version(self, name: str, version: str, system: str, user: str, notes: str = "") -> None:
        async with session_scope() as session:
            session.add(PromptVersion(name=name, version=version, system=system, user=user, notes=notes))
            await session.flush()
            await self._refresh(session)

    async def start_rollout(self, name: str, canary: str, weight: float) -> Rollout:
        if (name, canary) not in self.templates:
            raise KeyError(f"unknown prompt version {name}:{canary}")
        if name in self.rollouts:
            raise ValueError(f"a rollout for {name} is already running")
        stable = self.stable[name]
        if canary == stable:
            raise ValueError("canary version is already stable")
        async with session_scope() as session:
            dep = Deployment(prompt_name=name, stable_version=stable, canary_version=canary, canary_weight=weight)
            session.add(dep)
            pv = (
                await session.execute(
                    select(PromptVersion).where(PromptVersion.name == name, PromptVersion.version == canary)
                )
            ).scalar_one()
            pv.status = "canary"
            await session.flush()
            await self._refresh(session)
        return self.rollouts[name]

    async def set_weight(self, name: str, weight: float) -> None:
        async with session_scope() as session:
            dep = (
                await session.execute(
                    select(Deployment).where(Deployment.prompt_name == name, Deployment.status == "running")
                )
            ).scalar_one()
            dep.canary_weight = weight
            await session.flush()
            await self._refresh(session)

    async def finish_rollout(self, name: str, outcome: str, analysis: dict[str, Any] | None = None) -> Rollout:
        """outcome: promoted | rolled_back | aborted."""
        rollout = self.rollouts[name]
        async with session_scope() as session:
            dep = await session.get(Deployment, rollout.id)
            assert dep is not None
            dep.status = outcome
            dep.ended_at = datetime.now(UTC)
            if analysis is not None:
                dep.last_analysis = analysis
            versions = {
                pv.version: pv
                for pv in (await session.execute(select(PromptVersion).where(PromptVersion.name == name))).scalars()
            }
            if outcome == "promoted":
                versions[rollout.stable].status = "available"
                versions[rollout.canary].status = "stable"
            elif outcome == "rolled_back":
                versions[rollout.canary].status = "rolled_back"
            else:
                versions[rollout.canary].status = "available"
            await session.flush()
            await self._refresh(session)
        return rollout

    async def save_analysis(self, name: str, analysis: dict[str, Any]) -> None:
        rollout = self.rollouts.get(name)
        if not rollout:
            return
        async with session_scope() as session:
            dep = await session.get(Deployment, rollout.id)
            if dep is not None:
                dep.last_analysis = analysis
