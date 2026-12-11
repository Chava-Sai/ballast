# Hugging Face Spaces / Cloud Run image: backend + demo corpus (pre-indexed) in one container.
# Build context is the repository root:  docker build -f deploy/huggingface/Dockerfile .
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 \
    BALLAST_MODELS_CACHE_DIR=/app/var/models BALLAST_CORPUS_DIR=/app/data/corpus \
    BALLAST_CHAT_RPM_PER_IP=6 BALLAST_ENV=production
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
RUN useradd --create-home --uid 1000 user
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/app ./app
COPY backend/config ./config
COPY data ./data
RUN uv sync --frozen --no-dev && uv run python -c "from app.rag.embeddings import FastEmbedBackend as B; \
B('BAAI/bge-small-en-v1.5','Qdrant/bm25','Xenova/ms-marco-MiniLM-L-6-v2','/app/var/models').warmup()" \
    && BALLAST_LLM_MODE=mock BALLAST_LOG_LEVEL=WARNING uv run python -m app.prebuild \
    && chown -R user /app
USER user
EXPOSE 7860
CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860", "--proxy-headers"]
