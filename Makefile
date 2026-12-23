.PHONY: test ingest

ingest:
	uv run python -m labellens.ingest --config configs/data.yaml

test:
	uv run pytest
	uv run ruff check .
	uv run ruff format --check .
