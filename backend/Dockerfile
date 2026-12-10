# syntax=docker/dockerfile:1.7
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 \
    BALLAST_MODELS_CACHE_DIR=/app/var/models
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app

# Dependencies first (cached layer), pinned by uv.lock
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY config ./config
RUN uv sync --frozen --no-dev

# Bake the ONNX models into the image: no runtime downloads, fast cold starts.
RUN uv run python -c "from app.rag.embeddings import FastEmbedBackend as B; \
B('BAAI/bge-small-en-v1.5','Qdrant/bm25','Xenova/ms-marco-MiniLM-L-6-v2','/app/var/models').warmup(); \
from app.gateway.tokens import count_tokens; count_tokens('warm')"

RUN useradd --create-home --uid 10001 ballast && chown -R ballast /app
USER ballast
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=40s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
