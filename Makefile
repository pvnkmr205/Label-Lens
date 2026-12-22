.PHONY: test

test:
	uv run pytest
	uv run ruff check .
	uv run ruff format --check .
