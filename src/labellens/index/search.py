from __future__ import annotations

import argparse
import sys
from pathlib import Path

from labellens.index.bm25 import load_bm25_config, load_bm25_index
from labellens.index.dense import (
    format_search_results,
    load_dense_index,
    load_index_config,
)
from labellens.index.hybrid import load_hybrid_config, load_hybrid_index


def run_search(
    *,
    config_path: Path,
    method: str,
    question: str,
    top_k: int | None = None,
) -> str:
    """Execute dense, bm25, or hybrid retrieval and return formatted results."""
    index_config = load_index_config(config_path)
    if method == "dense":
        retriever = load_dense_index(index_config)
    elif method == "bm25":
        bm25_config = load_bm25_config(config_path)
        retriever = load_bm25_index(index_config, bm25_config)
    elif method == "hybrid":
        bm25_config = load_bm25_config(config_path)
        hybrid_config = load_hybrid_config(config_path)
        retriever = load_hybrid_index(index_config, bm25_config, hybrid_config)
    else:
        raise ValueError(f"Unsupported search method: {method!r}")

    results = retriever.search(question, top_k=top_k)
    return (
        f"Method: {method}\n"
        f"Question: {question.strip()}\n"
        f"{format_search_results(results, preview_chars=200)}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Search indexed drug label chunks with dense, bm25, or hybrid retrieval."
    )
    parser.add_argument(
        "question_pos",
        nargs="?",
        default=None,
        help="Question to search.",
    )
    parser.add_argument(
        "--question",
        dest="question_flag",
        default=None,
        help="Question to search (alternative to positional argument).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/index.yaml"),
        help="Path to index YAML configuration file.",
    )
    parser.add_argument(
        "--method",
        choices=("dense", "bm25", "hybrid"),
        default="dense",
        help="Retrieval method: dense, bm25, or hybrid (default: dense).",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Number of top chunks to display.",
    )
    args = parser.parse_args(argv)

    question = args.question_flag or args.question_pos
    if not question:
        print("Error: provide a question (positional or --question).", file=sys.stderr)
        return 1

    output = run_search(
        config_path=args.config,
        method=args.method,
        question=question,
        top_k=args.top_k,
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
