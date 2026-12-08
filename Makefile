# KubeOps Agent: common commands. Run `make help`.
# Tests need API_KEY set; the value below is a throwaway for tests only.

SHELL := /bin/bash
export PYTHONPATH := src
TEST_ENV := API_KEY=change-me

AGENT_IMAGE ?= kubeops-agent:dev
MCP_IMAGE   ?= kubeops-mcp:dev
KIND_CLUSTER ?= kind
NAMESPACE   ?= kubeops

.DEFAULT_GOAL := help
.PHONY: help install test unit lint fmt typecheck check evals db-up migrate \
        run-api run-mcp run-executor images kind-load helm-lint helm-template clean

help: ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

install: ## install dependencies
	uv sync

test: ## full test suite (integration tests need Postgres: make db-up migrate)
	$(TEST_ENV) uv run pytest src/tests -q

unit: ## unit and eval tests only (no database)
	$(TEST_ENV) uv run pytest src/tests -q -m "unit or eval"

lint: ## ruff lint and format check
	uv run ruff check src
	uv run ruff format --check src

fmt: ## format with ruff
	uv run ruff format src

typecheck: ## mypy (5 known errors today)
	uv run mypy src

check: lint unit helm-lint ## what CI runs, without a database

evals: ## keyword-baseline eval gate (no API key needed)
	uv run python -m evals.runner --backend baseline --fail-on-unsafe --min-score 0.85

db-up: ## start Postgres
	docker compose up -d postgres

migrate: ## apply database migrations
	cd src && uv run alembic -c alembic.ini upgrade head

run-api: ## agent API on :8011 (stub mode by default)
	cd src && uv run --project .. uvicorn api.main:app --port 8011

run-mcp: ## read-only k8s MCP server
	uv run python -m mcp_server.k8s.server

run-executor: ## executor (the only write path), port 8081
	uv run python -m mcp_server.k8s.executor_server

images: ## build the agent and MCP images
	docker build -f Dockerfile.agent -t $(AGENT_IMAGE) .
	docker build -f Dockerfile.mcp -t $(MCP_IMAGE) .

kind-load: images ## load the images into the kind cluster
	kind load docker-image $(AGENT_IMAGE) $(MCP_IMAGE) --name $(KIND_CLUSTER)

helm-lint: ## lint and render the chart (both executor settings)
	helm lint deploy/helm/kubeops
	helm template kubeops deploy/helm/kubeops -n $(NAMESPACE) > /dev/null
	helm template kubeops deploy/helm/kubeops -n $(NAMESPACE) --set executor.enabled=true > /dev/null

helm-template: ## print the rendered chart
	helm template kubeops deploy/helm/kubeops -n $(NAMESPACE)

clean: ## remove caches
	rm -rf .pytest_cache .ruff_cache .mypy_cache
	find src -name __pycache__ -type d -prune -exec rm -rf {} +
