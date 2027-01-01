.PHONY: test ingest parse validate chunk index search ask agent eval-retrieval redteam eval eval-judge eval-report eval-false-premise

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

METHOD ?= dense

search:
	uv run python -m labellens.index.search --config configs/index.yaml --method $(METHOD) --question "$(Q)"

ask:
	uv run python -m labellens.serve.ask --config configs/ask.yaml $(if $(PASSAGES),--show-passages,) --question "$(Q)"

agent:
	uv run python -m labellens.serve.agent --config configs/agent.yaml $(if $(PASSAGES),--show-passages,) $(if $(NO_VERIFY),--no-verify,) --question "$(Q)"

eval-retrieval:
	uv run python -m labellens.eval.retrieval_eval --config configs/dev_questions.yaml

LIMIT ?=
ONLY ?=

VARIANTS ?=
IDS ?=
RERUN ?=

redteam:
	uv run python -m labellens.eval.redteam --config configs/redteam.yaml $(if $(LIMIT),--limit $(LIMIT),) $(if $(ONLY),--only $(ONLY),)

eval:
	uv run python -m labellens.eval.run_eval --config configs/eval.yaml $(if $(VARIANTS),--variants $(VARIANTS),) $(if $(LIMIT),--limit $(LIMIT),) $(if $(IDS),--ids $(IDS),) $(if $(RERUN),--rerun,)

eval-judge:
	uv run python -m labellens.eval.judge_eval --config configs/eval.yaml $(if $(VARIANTS),--variants $(VARIANTS),) $(if $(LIMIT),--limit $(LIMIT),) $(if $(IDS),--ids $(IDS),) $(if $(RERUN),--rerun,)

eval-report:
	uv run python -m labellens.eval.report --config configs/eval.yaml $(if $(REPORT),--report $(REPORT),)

eval-false-premise:
	uv run python -m labellens.eval.false_premise_eval --config configs/eval.yaml $(if $(LIMIT),--limit $(LIMIT),) $(if $(IDS),--ids $(IDS),) $(if $(RERUN),--rerun,)

test:
	uv run pytest
	uv run ruff check .
	uv run ruff format --check .
