from __future__ import annotations

import shutil
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.config import Settings
from app.main import create_app


def make_settings(tmp: str, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "env": "test",
        "database_url": f"sqlite+aiosqlite:///{tmp}/test.db",
        "qdrant_path": Path(tmp) / "qdrant",
        "llm_mode": "mock",
        "embedding_backend": "hash",
        "control_loop_enabled": False,
        "eval_worker_enabled": False,
        "log_json": False,
        "log_level": "WARNING",
        "groq_api_key": None,
        "mock_limit_multiplier": 50.0,
    }
    base.update(overrides)
    return Settings(**base)


class AppHarness:
    def __init__(self, app: Any, client: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client

    @property
    def c(self) -> Any:
        return self.app.state.container


@pytest_asyncio.fixture(scope="module")
async def harness() -> AsyncIterator[AppHarness]:
    tmp = tempfile.mkdtemp(prefix="ballast-test-")
    app = create_app(make_settings(tmp))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=30) as client:
            yield AppHarness(app, client)
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture
def fake_clock() -> Any:
    class Clock:
        def __init__(self) -> None:
            self.t = 1_000_000.0

        def __call__(self) -> float:
            return self.t

        def advance(self, s: float) -> None:
            self.t += s

    return Clock()
