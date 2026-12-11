"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.api import chat, documents, gateway_openai, keys, ops, prompts, reviews
from app.config import Settings, get_settings
from app.container import Container
from app.telemetry.logging import configure_logging, get_logger
from app.version import API_VERSION, STARTED_AT

log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = await Container.create(settings)
        app.state.container = container
        await container.start()
        log.info("ballast_ready", mode=settings.effective_llm_mode, env=settings.env)
        try:
            yield
        finally:
            await container.close()

    app = FastAPI(
        title="Ballast",
        version="0.1.0",
        description="Self-healing LLM reliability platform: grounded RAG, quota-aware gateway, closed-loop LLMOps.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for module in (chat, documents, gateway_openai, ops, prompts, keys, reviews):
        app.include_router(module.router)

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["health"])
    async def readyz() -> dict[str, Any]:
        c: Container = app.state.container
        return {
            "status": "ready",
            "mode": settings.effective_llm_mode,
            "chunks_indexed": await c.store.count_chunks(),
            "providers": sorted(c.gateway.providers),
            "onnx_threads": c.onnx_threads,
        }

    @app.get("/version", tags=["health"])
    async def version() -> dict[str, Any]:
        """Lets the frontend detect deploy skew (new UI, old API or the reverse)."""
        return {"api": API_VERSION, "build": settings.build, "started_at": STARTED_AT}

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
