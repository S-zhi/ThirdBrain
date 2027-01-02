.PHONY: setup demo demo-check serve doctor test lint typecheck docker-build docker-up docker-demo

setup:
	uv sync --locked

demo:
	uv run python -m src.cli.demo

demo-check:
	uv run python -m src.cli.demo --check

serve:
	uv run uvicorn src.main:app --host 127.0.0.1 --port 8000 $(if $(wildcard .env),--env-file .env)

doctor:
	uv run python -m src.cli.doctor

test:
	uv run pytest tests/unit

lint:
	uv run ruff check src tests

typecheck:
	uv run mypy .

docker-build:
	docker build -t thirdbrain:local .

docker-up:
	docker compose up --build

docker-demo:
	docker compose --profile demo up --build demo
