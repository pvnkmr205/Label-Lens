from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from labellens.eval.draft_dev import (
    DevQuestion,
    DevQuestionsConfig,
    load_dev_questions_config,
    validate_reviewed_dev_questions,
)
from labellens.eval.retrieval_metrics import (
    compute_retrieval_metrics,
    covers_all_groups,
    find_first_hit_position,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import (
    SearchResult,
    load_index_config,
    load_validated_index_chunks,
)
from labellens.index.search import load_retrievers


class RetrieverLike(Protocol):
    def search(
        self, question: str, *, top_k: int | None = None
    ) -> list[SearchResult]: ...


@dataclass(frozen=True)
class RetrievalEvalConfig:
    questions_path: str
    dev_config_path: str
    index_config_path: str
    output_report_path: str
    top_k: int
    methods: tuple[str, ...]
    answerable_types: tuple[str, ...]
    decision_note: str = ""


@dataclass(frozen=True)
class RetrievalEvalSummary:
    questions: tuple[DevQuestion, ...]
    methods: tuple[str, ...]
    top_k: int
    overall_metrics: dict[str, dict[str, float]]
    metrics_by_type: dict[str, dict[str, dict[str, float]]]
    positions_by_method: dict[str, list[int | None]]
    all_groups_by_method: dict[str, list[bool]]
    type_counts: dict[str, int]
    decision_note: str = ""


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

    raw_note = cfg.get("decision_note", "")
    if raw_note is None:
        raw_note = ""
    if not isinstance(raw_note, str):
        raise TypeError("retrieval_eval.decision_note must be a string")

    return RetrievalEvalConfig(
        questions_path=_require_str(cfg, "questions_path", "retrieval_eval"),
        dev_config_path=_require_str(cfg, "dev_config_path", "retrieval_eval"),
        index_config_path=_require_str(cfg, "index_config_path", "retrieval_eval"),
        output_report_path=_require_str(cfg, "output_report_path", "retrieval_eval"),
        top_k=top_k,
        methods=_require_str_list(cfg, "methods", "retrieval_eval"),
        answerable_types=_require_str_list(cfg, "answerable_types", "retrieval_eval"),
        decision_note=raw_note.strip(),
    )


def _compute_all_groups_rate(flags: Sequence[bool]) -> float:
    if not flags:
        raise ValueError("no questions to score")
    return round(sum(1 for flag in flags if flag) / len(flags), 4)


def _resolve_indexed_chunks_by_id(
    config: RetrievalEvalConfig,
    chunks_by_id: Mapping[str, ChunkRecord] | None,
) -> dict[str, ChunkRecord]:
    if chunks_by_id is not None:
        return dict(chunks_by_id)
    index_cfg = load_index_config(Path(config.index_config_path))
    indexed_chunks, _ = load_validated_index_chunks(index_cfg)
    return {c.chunk_id: c for c in indexed_chunks}


def load_validated_answerable_questions(
    questions_path: Path,
    answerable_types: Sequence[str],
    *,
    chunks_by_id: Mapping[str, ChunkRecord],
    dev_config: DevQuestionsConfig,
) -> list[DevQuestion]:
    """Load dev questions, run validate_reviewed_dev_questions, and filter answerable rows."""
    if not questions_path.is_file():
        raise FileNotFoundError(f"Dev questions file not found: {questions_path}")

    loaded = [
        DevQuestion.model_validate_json(line)
        for line in questions_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not loaded:
        raise ValueError(f"No questions found in {questions_path}")

    validate_reviewed_dev_questions(loaded, chunks_by_id, dev_config)

    allowed = set(answerable_types)
    selected = [q for q in loaded if q.type in allowed]
    if not selected:
        raise ValueError(f"No answerable questions found in {questions_path}")
    return selected


def evaluate_retrieval(
    config: RetrievalEvalConfig,
    *,
    dev_config: DevQuestionsConfig | None = None,
    chunks_by_id: Mapping[str, ChunkRecord] | None = None,
    retrievers: Mapping[str, RetrieverLike] | None = None,
) -> RetrievalEvalSummary:
    """Validate reviewed dev questions against indexed chunks and evaluate retrieval."""
    resolved_dev_cfg = (
        dev_config
        if dev_config is not None
        else load_dev_questions_config(Path(config.dev_config_path))
    )
    resolved_chunks = _resolve_indexed_chunks_by_id(config, chunks_by_id)
    questions = load_validated_answerable_questions(
        Path(config.questions_path),
        config.answerable_types,
        chunks_by_id=resolved_chunks,
        dev_config=resolved_dev_cfg,
    )
    resolved_retrievers = (
        dict(retrievers)
        if retrievers is not None
        else load_retrievers(Path(config.index_config_path), config.methods)
    )

    overall_metrics: dict[str, dict[str, float]] = {}
    metrics_by_type: dict[str, dict[str, dict[str, float]]] = {}
    positions_by_method: dict[str, list[int | None]] = {}
    all_groups_by_method: dict[str, list[bool]] = {}
    type_counts = {
        qtype: sum(1 for q in questions if q.type == qtype)
        for qtype in config.answerable_types
    }

    for method in config.methods:
        if method not in resolved_retrievers:
            raise KeyError(f"Missing retriever for method {method!r}")
        retriever = resolved_retrievers[method]
        positions: list[int | None] = []
        group_flags: list[bool] = []
        for q in questions:
            results = retriever.search(q.question, top_k=config.top_k)
            retrieved_ids = [item.chunk.chunk_id for item in results]
            pos = find_first_hit_position(
                retrieved_ids, q.gold_chunk_ids, top_k=config.top_k
            )
            all_covered = covers_all_groups(
                retrieved_ids, q.gold_chunk_ids, q.type, top_k=config.top_k
            )
            positions.append(pos)
            group_flags.append(all_covered)

        positions_by_method[method] = positions
        all_groups_by_method[method] = group_flags

        overall = compute_retrieval_metrics(positions)
        overall["all_groups_found"] = _compute_all_groups_rate(group_flags)
        overall_metrics[method] = overall

        per_type: dict[str, dict[str, float]] = {}
        for qtype in config.answerable_types:
            t_positions = [
                pos
                for q, pos in zip(questions, positions, strict=True)
                if q.type == qtype
            ]
            t_flags = [
                flag
                for q, flag in zip(questions, group_flags, strict=True)
                if q.type == qtype
            ]
            if t_positions:
                tm = compute_retrieval_metrics(t_positions)
                tm["all_groups_found"] = _compute_all_groups_rate(t_flags)
                per_type[qtype] = tm
        metrics_by_type[method] = per_type

    return RetrievalEvalSummary(
        questions=tuple(questions),
        methods=tuple(config.methods),
        top_k=config.top_k,
        overall_metrics=overall_metrics,
        metrics_by_type=metrics_by_type,
        positions_by_method=positions_by_method,
        all_groups_by_method=all_groups_by_method,
        type_counts=type_counts,
        decision_note=config.decision_note,
    )


def _format_review_status(questions: Sequence[DevQuestion]) -> str:
    n_total = len(questions)
    reviewed_count = sum(1 for q in questions if q.reviewed)
    reviewers = sorted({q.reviewed_by for q in questions if q.reviewed_by})
    reviewer_text = ", ".join(f"`{r}`" for r in reviewers) if reviewers else "none"
    return (
        f"{reviewed_count}/{n_total} evaluated questions marked "
        f"`reviewed=true` (`reviewed_by`: {reviewer_text})."
    )


def format_retrieval_report(summary: RetrievalEvalSummary) -> str:
    """Format neutral Markdown tables summarizing retrieval results."""
    n_total = len(summary.questions)
    k = summary.top_k
    methods_str = ", ".join(f"`{m}`" for m in summary.methods)
    lines: list[str] = [
        "# Retrieval Evaluation Results (Dev Split)",
        "",
        "## Scope and Notes",
        "",
        (
            f"- **Dataset:** `{n_total}` answerable development questions "
            f"({', '.join(f'{t}: {c}' for t, c in summary.type_counts.items())})."
        ),
        f"- **Review status:** {_format_review_status(summary.questions)}",
        (
            f"- **Scoring rules:** Top-{k} retrieval without LLM calls (same "
            f"{methods_str} search paths as `make search`). "
            f"`Hit Rate@{k}` and `MRR` treat **any one gold chunk ID in top {k} as a hit** "
            f"(scored by the first matching rank; `miss` when absent from top {k}). "
            f"`All Groups Found@{k}` (`covers_all_groups`) requires at least one hit per "
            f"distinct section (`multi_section`) or label (`two_drug_comparison`), and one "
            f"hit overall (`single_fact`)."
        ),
        "- **Test split:** Untouched (not used).",
    ]

    if summary.decision_note:
        lines.extend(["", "## Decision Note", "", summary.decision_note])

    lines.extend(
        [
            "",
            f"## Overall Metrics (`N = {n_total}`, `top_k = {k}`)",
            "",
            f"| Method | Hits | Misses | Hit Rate@{k} | MRR | All Groups | All Groups Found@{k} |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    for method in summary.methods:
        positions = summary.positions_by_method[method]
        flags = summary.all_groups_by_method[method]
        hits = sum(1 for p in positions if p is not None and p > 0)
        misses = n_total - hits
        group_hits = sum(1 for flag in flags if flag)
        m = summary.overall_metrics[method]
        lines.append(
            f"| `{method}` | {hits} | {misses} | {m['hit_rate']:.4f} | "
            f"{m['mrr']:.4f} | {group_hits}/{n_total} | {m['all_groups_found']:.4f} |"
        )

    lines.extend(
        [
            "",
            f"## Metrics by Question Type (`top_k = {k}`)",
            "",
            f"| Question Type | Count | Method | Hits | Hit Rate@{k} | MRR | All Groups | All Groups Found@{k} |",
            "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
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
            t_flags = [
                flag
                for q, flag in zip(
                    summary.questions, summary.all_groups_by_method[method], strict=True
                )
                if q.type == qtype
            ]
            t_hits = sum(1 for p in t_positions if p is not None and p > 0)
            t_group_hits = sum(1 for flag in t_flags if flag)
            tm = summary.metrics_by_type[method][qtype]
            lines.append(
                f"| `{qtype}` | {qcount} | `{method}` | {t_hits} | "
                f"{tm['hit_rate']:.4f} | {tm['mrr']:.4f} | "
                f"{t_group_hits}/{qcount} | {tm['all_groups_found']:.4f} |"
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
            all_ok = summary.all_groups_by_method[method][idx]
            if pos is None:
                pos_cells.append("miss")
            elif q.type == "single_fact" or all_ok:
                pos_cells.append(f"{pos} (all)")
            else:
                pos_cells.append(f"{pos} (partial)")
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
        print(
            f"  {method:6s} -> hit_rate={m['hit_rate']:.4f}, "
            f"mrr={m['mrr']:.4f}, all_groups_found={m['all_groups_found']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
