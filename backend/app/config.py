"""Runtime settings (env vars / .env) plus YAML-backed configuration files."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_DIR / ".env", BACKEND_DIR / ".env"),
        env_prefix="BALLAST_",
        extra="ignore",
        populate_by_name=True,
    )

    env: Literal["local", "test", "production"] = "local"
    service_name: str = "ballast"
    build: str = "dev"  # set to the git commit by the deploy script, reported by GET /version

    # Storage. Defaults run with zero infrastructure (SQLite + embedded Qdrant + in-memory KV).
    database_url: str = f"sqlite+aiosqlite:///{BACKEND_DIR / 'var' / 'ballast.db'}"
    qdrant_url: str | None = None
    qdrant_path: Path = BACKEND_DIR / "var" / "qdrant"
    redis_url: str | None = None

    # LLM providers. `auto` uses Groq when a key is present, otherwise the deterministic mock.
    llm_mode: Literal["auto", "live", "mock"] = "auto"
    groq_api_key: str | None = Field(default=None, validation_alias="GROQ_API_KEY")
    fallback_api_key: str | None = Field(default=None, validation_alias="FALLBACK_API_KEY")
    fallback_base_url: str | None = Field(default=None, validation_alias="FALLBACK_BASE_URL")
    fallback_model: str | None = Field(default=None, validation_alias="FALLBACK_MODEL")
    request_timeout_s: float = 60.0
    mock_limit_multiplier: float | None = None  # scale simulated quotas (tests / load demos)

    # Embeddings: `fastembed` (real ONNX models) or `hash` (deterministic, for fast unit tests).
    embedding_backend: Literal["fastembed", "hash"] = "fastembed"
    models_cache_dir: Path = BACKEND_DIR / "var" / "models"
    dense_model: str = "BAAI/bge-small-en-v1.5"
    sparse_model: str = "Qdrant/bm25"
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    # Candidates the cross-encoder re-ranks. 12 keeps hit@3 and MRR on the golden set identical to 20
    # at ~60% of the cost (see docs/benchmarks.md).
    rerank_candidates: int = 12
    # ONNX Runtime threads. None = the CPUs this container may actually use (cgroup quota), so a
    # 1-vCPU Cloud Run instance doesn't spin a host-sized thread pool against a 1-CPU quota.
    onnx_threads: int | None = None

    # Telemetry
    otlp_endpoint: str | None = None  # e.g. http://localhost:6006/v1/traces (Phoenix)
    content_capture: Literal["none", "redacted", "full"] = "redacted"
    log_level: str = "INFO"
    log_json: bool = True

    # Behaviour
    config_dir: Path = BACKEND_DIR / "config"
    corpus_dir: Path = REPO_DIR / "data" / "corpus"
    seed_corpus_on_startup: bool = True
    control_loop_interval_s: float = 15.0
    control_loop_enabled: bool = True
    eval_worker_enabled: bool = True
    enable_chaos: bool = True
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    admin_token: str | None = None  # protects mutating ops endpoints when set
    # Key for anonymous daily visitor ids (see app/telemetry/usage.py); falls back to admin_token.
    usage_secret: str | None = None
    chat_rpm_per_ip: int = 0  # per-client chat rate limit for public demos (0 = off)

    @property
    def effective_llm_mode(self) -> Literal["live", "mock"]:
        if self.llm_mode == "auto":
            return "live" if self.groq_api_key else "mock"
        return self.llm_mode


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_yaml(name: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    path = settings.config_dir / name
    with path.open() as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return data
