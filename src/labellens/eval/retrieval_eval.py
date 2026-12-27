from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from labellens.eval.draft_dev import DevQuestion
from labellens.eval.retrieval_metrics import (
    compute_retrieval_metrics,
    find_first_hit_position,
)
from labellens.index.dense import SearchResult
from labellens.index.search import load_retrievers


class RetrieverLike(Protocol):
    def search(
        self, question: str, *, top_k: int | None = None
    ) -> list[SearchResult]: ...


@dataclass(frozen=True)
class RetrievalEvalConfig:
    questions_path: str
    index_config_path: str
    output_report_path: str
    top_k: int
    methods: tuple[str, ...]
    answerable_types: tuple[str, ...]


@dataclass(frozen=True)
class RetrievalEvalSummary:
    questions: tuple[DevQuestion, ...]
    methods: tuple[str, ...]
    top_k: int
    overall_metrics: dict[str, dict[str, float]]
    metrics_by_type: dict[str, dict[str, dict[str, float]]]
    positions_by_method: dict[str, list[int | None]]
    type_counts: dict[str, int]


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid string '{key}' in {context}")
    return value.strip()


def _require_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Missing or invalid integer '{key}' in {context}")
    return value


def _require_str_list(
    mapping: dict[str, Any], key: str, context: str
) -> tuple[str, ...]:
    raw = mapping.get(key)
    if (
        not isinstance(raw, list)
        or not raw
        or not all(isinstance(x, str) and x.strip() for x in raw)
    ):
        raise ValueError(f"Expected non-empty string list '{key}' in {context}")
    return tuple(x.strip() for x in raw)


def load_retrieval_eval_config(path: Path) -> RetrievalEvalConfig:
    """Load retrieval evaluation settings from configs/dev_questions.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("retrieval_eval"), "retrieval_eval")

    top_k = _require_int(cfg, "top_k", "retrieval_eval")
    if top_k < 1:
        raise ValueError("retrieval_eval.top_k must be >= 1")

    return RetrievalEvalConfig(
        questions_path=_require_str(cfg, "questions_path", "retrieval_eval"),
        index_config_path=_require_str(cfg, "index_config_path", "retrieval_eval"),
        output_report_path=_require_str(cfg, "output_report_path", "retrieval_eval"),
        top_k=top_k,
        methods=_require_str_list(cfg, "methods", "retrieval_eval"),
        answerable_types=_require_str_list(cfg, "answerable_types", "retrieval_eval"),
    )


def load_answerable_dev_questions(
    questions_path: Path, answerable_types: Sequence[str]
) -> list[DevQuestion]:
    """Load dev questions filtered to the configured answerable question types."""
    if not questions_path.is_file():
        raise FileNotFoundError(f"Dev questions file not found: {questions_path}")

    allowed = set(answerable_types)
    loaded = [
        DevQuestion.model_validate_json(line)
        for line in questions_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    selected = [q for q in loaded if q.type in allowed]
    if not selected:
        raise ValueError(f"No answerable questions found in {questions_path}")
    for q in selected:
        if not q.gold_chunk_ids:
            raise ValueError(f"Answerable question {q.id} has empty gold_chunk_ids")
    return selected


def evaluate_retrieval(
    config: RetrievalEvalConfig,
    *,
    retrievers: Mapping[str, RetrieverLike] | None = None,
) -> RetrievalEvalSummary:
    """Evaluate dense, bm25, and hybrid retrieval on the answerable dev questions."""
    questions = load_answerable_dev_questions(
        Path(config.questions_path), config.answerable_types
    )
    resolved_retrievers = (
        dict(retrievers)
        if retrievers is not None
        else load_retrievers(Path(config.index_config_path), config.methods)
    )

    overall_metrics: dict[str, dict[str, float]] = {}
    metrics_by_type: dict[str, dict[str, dict[str, float]]] = {}
    positions_by_method: dict[str, list[int | None]] = {}
    type_counts = {
        qtype: sum(1 for q in questions if q.type == qtype)
        for qtype in config.answerable_types
    }

    for method in config.methods:
        if method not in resolved_retrievers:
            raise KeyError(f"Missing retriever for method {method!r}")
        retriever = resolved_retrievers[method]
        positions: list[int | None] = []
        for q in questions:
            results = retriever.search(q.question, top_k=config.top_k)
            retrieved_ids = [item.chunk.chunk_id for item in results]
            pos = find_first_hit_position(
                retrieved_ids, q.gold_chunk_ids, top_k=config.top_k
            )
            positions.append(pos)

        positions_by_method[method] = positions
        overall_metrics[method] = compute_retrieval_metrics(positions)

        per_type: dict[str, dict[str, float]] = {}
        for qtype in config.answerable_types:
            t_positions = [
                pos
                for q, pos in zip(questions, positions, strict=True)
                if q.type == qtype
            ]
            if t_positions:
                per_type[qtype] = compute_retrieval_metrics(t_positions)
        metrics_by_type[method] = per_type

    return RetrievalEvalSummary(
        questions=tuple(questions),
        methods=tuple(config.methods),
        top_k=config.top_k,
        overall_metrics=overall_metrics,
        metrics_by_type=metrics_by_type,
        positions_by_method=positions_by_method,
        type_counts=type_counts,
    )


def format_retrieval_report(summary: RetrievalEvalSummary) -> str:
    """Format neutral Markdown tables summarizing retrieval results."""
    n_total = len(summary.questions)
    k = summary.top_k
    lines: list[str] = [
        "# Retrieval Evaluation Results (Dev Split)",
        "",
        "## Scope and Notes",
        "",
        (
            f"- **Dataset:** `{n_total}` answerable development questions from `evals/dev_questions.jsonl` "
            f"({', '.join(f'{t}: {c}' for t, c in summary.type_counts.items())})."
        ),
        '- **Review status:** All questions and gold chunks are **AI-reviewed (`reviewed_by="codex"`), not human-checked**.',
        f"- **Scoring rule:** Top-{k} retrieval without LLM calls (same `dense`, `bm25`, and `hybrid` search paths as `make search`). **Any one gold chunk ID appearing in top {k} counts as a hit**; `hit_rate` and `mrr` reflect the rank of the first matching gold chunk (`None` / `miss` when absent from top {k}, including position 6+).",
        "- **Test split:** Untouched (not used).",
        "",
        f"## Overall Metrics (`N = {n_total}`, `top_k = {k}`)",
        "",
        "| Method | Hits | Misses | Hit Rate@5 | MRR |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]

    for method in summary.methods:
        positions = summary.positions_by_method[method]
        hits = sum(1 for p in positions if p is not None and p > 0)
        misses = n_total - hits
        m = summary.overall_metrics[method]
        lines.append(
            f"| `{method}` | {hits} | {misses} | {m['hit_rate']:.4f} | {m['mrr']:.4f} |"
        )

    lines.extend(
        [
            "",
            f"## Metrics by Question Type (`top_k = {k}`)",
            "",
            "| Question Type | Count | Method | Hits | Hit Rate@5 | MRR |",
            "| --- | ---: | --- | ---: | ---: | ---: |",
        ]
    )

    for qtype, qcount in summary.type_counts.items():
        if qcount == 0:
            continue
        for method in summary.methods:
            t_positions = [
                pos
                for q, pos in zip(
                    summary.questions, summary.positions_by_method[method], strict=True
                )
                if q.type == qtype
            ]
            t_hits = sum(1 for p in t_positions if p is not None and p > 0)
            tm = summary.metrics_by_type[method][qtype]
            lines.append(
                f"| `{qtype}` | {qcount} | `{method}` | {t_hits} | "
                f"{tm['hit_rate']:.4f} | {tm['mrr']:.4f} |"
            )

    lines.extend(
        [
            "",
            f"## Per-Question First-Hit Positions (`top_k = {k}`)",
            "",
            "| ID | Type | Gold Chunks | "
            + " | ".join(f"`{m}`" for m in summary.methods)
            + " | Question |",
            "| --- | --- | ---: | "
            + " | ".join("---:" for _ in summary.methods)
            + " | --- |",
        ]
    )

    for idx, q in enumerate(summary.questions):
        pos_cells = []
        for method in summary.methods:
            pos = summary.positions_by_method[method][idx]
            pos_cells.append(str(pos) if pos is not None else "miss")
        safe_q = q.question.replace("|", "\\|")
        lines.append(
            f"| `{q.id}` | `{q.type}` | {len(q.gold_chunk_ids)} | "
            + " | ".join(pos_cells)
            + f" | {safe_q} |"
        )

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run dense, BM25, and hybrid retrieval metrics on answerable dev questions."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/dev_questions.yaml"),
        help="Path to dev questions / retrieval eval YAML configuration file.",
    )
    args = parser.parse_args(argv)

    config = load_retrieval_eval_config(args.config)
    summary = evaluate_retrieval(config)
    report = format_retrieval_report(summary)

    out_path = Path(config.output_report_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")

    print(
        f"Evaluated {len(summary.questions)} answerable dev questions across "
        f"{', '.join(summary.methods)} (top_k={summary.top_k})"
    )
    print(f"Saved report to {out_path}")
    for method in summary.methods:
        m = summary.overall_metrics[method]
        print(f"  {method:6s} -> hit_rate={m['hit_rate']:.4f}, mrr={m['mrr']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
