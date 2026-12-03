.DEFAULT_GOAL := help
PY ?= python3

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install: ## Install the package and dev tools (versions pinned by constraints.txt)
	$(PY) -m pip install -c constraints.txt -e ".[dev]"

lock: ## Re-resolve constraints.txt after changing dependencies in pyproject.toml
	uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 -o constraints.txt

lint: ## Ruff lint + format check
	ruff check . && ruff format --check .

typecheck: ## mypy --strict
	mypy

test: ## Tests on SQLite (set TEST_POSTGRES_URL to also run them on PostgreSQL)
	$(PY) -m pytest --cov --cov-report=term-missing

run: ## Local API on SQLite with hot reload: http://localhost:8000/docs
	contract-registry migrate
	uvicorn contract_registry.api.app:create_app --factory --reload

key: ## Issue a local admin API key
	contract-registry create-api-key --name local --scopes admin

up: ## API + PostgreSQL in Docker
	docker compose up --build -d

down: ## Stop the stack
	docker compose down

clean: ## Remove local DB and caches
	rm -rf registry.db .pytest_cache .mypy_cache .ruff_cache .coverage coverage.xml

.PHONY: help install lock lint typecheck test run key up down clean
