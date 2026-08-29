.PHONY: install run-dev test-unit lint

install:
	uv sync --all-extras

run-dev:
	uv run uvicorn api.index:app --host 0.0.0.0 --port 5000 --reload

test-unit:
	uv run pytest tests/unit -m unit

test-integration:
	uv run pytest tests/integration -m integration

test:
	uv run pytest

lint:
	uv run pylint api
