from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from rank_bm25 import BM25Okapi

from labellens.index.chunk import ChunkRecord
from labellens.index.dense import (
    IndexConfig,
    SearchResult,
    _require_mapping,
    _validate_unique_chunk_ids,
    format_passage_for_embedding,
    load_validated_index_chunks,
)

# Keeps hyphen/slash drug names (dpp-4, glp-1, sglt-2, gip/glp-1, glyburide-metformin),
# comparison operators (<, >, <=, >=, normalized from ≤ and ≥), and decimal/ratio
# doses (2.5, 12.5, 2.5mg, 50/1000, ml/min/1.73, u-500) intact, while stripping
# trailing sentence periods and separating section underscores.
_BM25_TOKEN_RE = re.compile(r"<=|>=|[<>]|[a-z0-9]+(?:[-/][a-z0-9]+|\.[0-9]+[a-z]*)*")


@dataclass(frozen=True)
class BM25Config:
    k1: float
    b: float
    epsilon: float


def _require_float(mapping: dict[str, Any], key: str, context: str) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    return float(value)


def load_bm25_config(path: Path) -> BM25Config:
    """Load BM25 settings from configs/index.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("bm25"), "bm25")

    k1 = _require_float(cfg, "k1", "bm25")
    b = _require_float(cfg, "b", "bm25")
    epsilon = _require_float(cfg, "epsilon", "bm25")
    if k1 <= 0.0:
        raise ValueError("bm25.k1 must be > 0")
    if not (0.0 <= b <= 1.0):
        raise ValueError("bm25.b must be in [0, 1]")
    if epsilon < 0.0:
        raise ValueError("bm25.epsilon must be >= 0")

    return BM25Config(k1=k1, b=b, epsilon=epsilon)


def tokenize_for_bm25(text: str) -> list[str]:
    """Tokenize drug label text keeping drug names, doses, and comparison signs intact."""
    normalized = (
        text.lower()
        .replace("_", " ")
        .replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2013", " ")
        .replace("\u2014", " ")
        .replace("\u2264", "<=")
        .replace("\u2265", ">=")
    )
    return _BM25_TOKEN_RE.findall(normalized)


class BM25Index:
    """In-memory rank_bm25 index aligned to the FAISS-indexed ChunkRecords."""

    def __init__(
        self,
        *,
        chunks: Sequence[ChunkRecord],
        index_config: IndexConfig,
        bm25_config: BM25Config,
    ) -> None:
        if not chunks:
            raise ValueError("Cannot build BM25 index from empty chunks")
        _validate_unique_chunk_ids(chunks)
        self._chunks = list(chunks)
        self._index_config = index_config
        self._bm25_config = bm25_config
        self._tokenized_corpus = [
            tokenize_for_bm25(
                format_passage_for_embedding(chunk, index_config.header_format)
            )
            for chunk in self._chunks
        ]
        self._doc_token_sets = [set(tokens) for tokens in self._tokenized_corpus]
        self._bm25 = BM25Okapi(
            self._tokenized_corpus,
            k1=bm25_config.k1,
            b=bm25_config.b,
            epsilon=bm25_config.epsilon,
        )

    @property
    def chunks(self) -> tuple[ChunkRecord, ...]:
        """Return indexed chunks in corpus order."""
        return tuple(self._chunks)

    @property
    def chunk_ids(self) -> tuple[str, ...]:
        """Return indexed chunk IDs in corpus order."""
        return tuple(c.chunk_id for c in self._chunks)

    def search(
        self,
        question: str,
        *,
        top_k: int | None = None,
        label_id: str | None = None,
    ) -> list[SearchResult]:
        cleaned = question.strip()
        if not cleaned:
            raise ValueError("Question must not be empty")
        k = top_k if top_k is not None else self._index_config.default_top_k
        if k < 1:
            raise ValueError("top_k must be >= 1")

        query_tokens = tokenize_for_bm25(cleaned)
        if not query_tokens:
            return []
        query_set = set(query_tokens)

        scores = self._bm25.get_scores(query_tokens)
        matching_indices = [
            idx
            for idx, doc_tokens in enumerate(self._doc_token_sets)
            if (label_id is None or self._chunks[idx].label_id == label_id)
            and (query_set & doc_tokens)
        ]
        if not matching_indices:
            return []

        matching_indices.sort(
            key=lambda idx: (
                -float(scores[idx]),
                -len(query_set & self._doc_token_sets[idx]),
                self._chunks[idx].chunk_id,
            )
        )
        return [
            SearchResult(rank=rank, score=float(scores[idx]), chunk=self._chunks[idx])
            for rank, idx in enumerate(matching_indices[:k], start=1)
        ]


def build_bm25_index(
    chunks: Sequence[ChunkRecord],
    index_config: IndexConfig,
    bm25_config: BM25Config,
) -> BM25Index:
    """Build a BM25Index over validated unique chunks using the index header format."""
    return BM25Index(
        chunks=chunks,
        index_config=index_config,
        bm25_config=bm25_config,
    )


def load_bm25_index(
    index_config: IndexConfig,
    bm25_config: BM25Config,
    *,
    index_dir_override: Path | None = None,
    chunks_path_override: Path | None = None,
) -> BM25Index:
    """Load BM25 over the exact FAISS-indexed chunks after manifest/ID checks."""
    chunks, _ = load_validated_index_chunks(
        index_config,
        index_dir_override=index_dir_override,
        chunks_path_override=chunks_path_override,
    )
    return build_bm25_index(chunks, index_config, bm25_config)
