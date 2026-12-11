.PHONY: help install lint format typecheck test test-unit test-integration check audit lock db-up db-down migrate migration

help:
	@echo Targets: install lint format typecheck test test-unit test-integration check audit lock db-up db-down migrate migration

install:
	python -m pip install --upgrade pip
	python -m pip install -e ".[dev]"
	pre-commit install

lint:
	ruff check .
	ruff format --check .

format:
	ruff check --fix .
	ruff format .

typecheck:
	mypy

test:
	pytest

test-unit:
	pytest -m "not integration"

test-integration:
	pytest -m integration

# Everything CI runs, in the same order.
check: lint typecheck test

# Known vulnerabilities in the exact versions the image installs.
audit:
	pip-audit --strict -r deploy/requirements.lock

# Re-pin the image's dependencies (after changing pyproject.toml, or to pick up fixes).
# Needs pip-tools: python -m pip install pip-tools
lock:
	pip-compile --quiet --strip-extras --extra mysql --extra oracle --extra snowflake \
		--extra sqlserver --no-emit-index-url --upgrade -o deploy/requirements.lock pyproject.toml

db-up:
	docker compose up -d

db-down:
	docker compose down

# Apply all migrations to the database in LUMIDA_DATABASE_URL (.env).
migrate:
	alembic upgrade head

# Generate a new migration from model changes: make migration m="add foo"
migration:
	alembic revision --autogenerate -m "$(m)"
