.PHONY: test ingest parse validate

ingest:
	uv run python -m labellens.ingest --config configs/data.yaml

parse:
	uv run python -m labellens.ingest.parse --config configs/data.yaml

validate:
	uv run python -m labellens.ingest.validate --config configs/data.yaml

test:
	uv run pytest
	uv run ruff check .
	uv run ruff format --check .
