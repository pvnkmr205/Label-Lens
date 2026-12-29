from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from labellens.index.bm25 import build_bm25_index, load_bm25_config, load_bm25_index
from labellens.index.dense import (
    format_search_results,
    load_dense_index,
    load_index_config,
)
from labellens.index.hybrid import HybridIndex, load_hybrid_config, load_hybrid_index


def load_retriever(config_path: Path, method: str) -> Any:
    """Load a single dense, bm25, or hybrid retriever using configs/index.yaml."""
    index_config = load_index_config(config_path)
    if method == "dense":
        return load_dense_index(index_config)
    if method == "bm25":
        bm25_config = load_bm25_config(config_path)
        return load_bm25_index(index_config, bm25_config)
    if method == "hybrid":
        bm25_config = load_bm25_config(config_path)
        hybrid_config = load_hybrid_config(config_path)
        return load_hybrid_index(index_config, bm25_config, hybrid_config)
    raise ValueError(f"Unsupported search method: {method!r}")


def load_retrievers(config_path: Path, methods: Sequence[str]) -> dict[str, Any]:
    """Load the requested retrievers, reusing dense/bm25 instances when hybrid is included."""
    index_config = load_index_config(config_path)
    method_set = set(methods)
    unknown = method_set - {"dense", "bm25", "hybrid"}
    if unknown:
        raise ValueError(f"Unsupported search method(s): {sorted(unknown)}")

    loaded: dict[str, Any] = {}
    if "dense" in method_set:
        loaded["dense"] = load_dense_index(index_config)
    if "bm25" in method_set:
        bm25_config = load_bm25_config(config_path)
        if "dense" in loaded:
            loaded["bm25"] = build_bm25_index(
                loaded["dense"].chunks, index_config, bm25_config
            )
        else:
            loaded["bm25"] = load_bm25_index(index_config, bm25_config)
    if "hybrid" in method_set:
        bm25_config = load_bm25_config(config_path)
        hybrid_config = load_hybrid_config(config_path)
        if "dense" in loaded and "bm25" in loaded:
            loaded["hybrid"] = HybridIndex(
                dense_index=loaded["dense"],
                bm25_index=loaded["bm25"],
                index_config=index_config,
                hybrid_config=hybrid_config,
            )
        elif "dense" in loaded:
            loaded["hybrid"] = HybridIndex(
                dense_index=loaded["dense"],
                bm25_index=build_bm25_index(
                    loaded["dense"].chunks, index_config, bm25_config
                ),
                index_config=index_config,
                hybrid_config=hybrid_config,
            )
        else:
            loaded["hybrid"] = load_hybrid_index(
                index_config, bm25_config, hybrid_config
            )
    return {m: loaded[m] for m in methods}


def run_search(
    *,
    config_path: Path,
    method: str,
    question: str,
    top_k: int | None = None,
) -> str:
    """Execute dense, bm25, or hybrid retrieval and return formatted results."""
    retriever = load_retriever(config_path, method)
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
