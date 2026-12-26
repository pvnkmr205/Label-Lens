.PHONY: test ingest parse validate chunk index search

ingest:
	uv run python -m labellens.ingest --config configs/data.yaml

parse:
	uv run python -m labellens.ingest.parse --config configs/data.yaml

validate:
	uv run python -m labellens.ingest.validate --config configs/data.yaml

chunk:
	uv run python -m labellens.index.chunk --config configs/index.yaml

index:
	uv run python -m labellens.index.dense build --config configs/index.yaml

search:
	uv run python -m labellens.index.dense search --config configs/index.yaml --question "$(Q)"

test:
	uv run pytest
	uv run ruff check .
	uv run ruff format --check .
