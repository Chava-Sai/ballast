.DEFAULT_GOAL := help
export UV_LINK_MODE := copy
BACKEND := cd backend &&

help: ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

setup: ## Install backend (uv) and frontend (npm) dependencies
	$(BACKEND) uv sync
	cd frontend && npm ci

backend: ## Run the API on :8000 (mock mode unless GROQ_API_KEY is set)
	$(BACKEND) uv run uvicorn app.main:app --reload --port 8000

frontend: ## Run the Control Room on :3000
	cd frontend && npm run dev

test: ## Backend unit + integration tests
	$(BACKEND) uv run pytest -q

lint: ## Ruff + ESLint
	$(BACKEND) uv run ruff check app tests && uv run ruff format --check app tests
	cd frontend && npm run lint

typecheck: ## mypy + tsc
	$(BACKEND) uv run mypy app
	cd frontend && npx tsc --noEmit

eval: ## Offline evals (retrieval, answers, red team) vs baseline: the CI quality gate
	$(BACKEND) uv run python -m app.evals.offline --suite all

eval-live: ## Same suites against real Groq models, gated by evals/baseline.live.json (needs GROQ_API_KEY; ~2-10 min)
	$(BACKEND) uv run python -m app.evals.offline --suite all --mode live

simulate: ## Generate 5 minutes of realistic traffic against a running backend
	uv run --project backend python scripts/simulate_traffic.py --minutes 5

demo-canary: ## Start a bad prompt canary and drive traffic until the controller rolls it back
	uv run --project backend python scripts/simulate_traffic.py --minutes 4 --rps 0.8 --canary v3-elaborate

demo-chaos: ## Inject a Groq outage mid-run: watch breakers, fallback and degradation react
	uv run --project backend python scripts/simulate_traffic.py --minutes 3 --chaos-outage groq

benchmark: ## Reproducible benchmark report -> docs/benchmarks.md
	uv run --project backend python scripts/benchmark.py

e2e: ## Playwright end-to-end tests (reuses running servers, else starts them)
	cd frontend && npx playwright test

up: ## Full production-like stack (Postgres, Qdrant, Redis, Prometheus, Grafana, Phoenix)
	docker compose -f deploy/docker-compose.yml up --build -d

down: ## Stop the stack
	docker compose -f deploy/docker-compose.yml down
