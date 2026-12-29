from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml

from labellens.index.bm25 import BM25Config, BM25Index, build_bm25_index
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import (
    EmbedderProtocol,
    IndexConfig,
    SearchResult,
    _require_int,
    _require_mapping,
    load_dense_index,
)


class SearchRetrieverProtocol(Protocol):
    @property
    def chunk_ids(self) -> tuple[str, ...]: ...

    def search(
        self, question: str, *, top_k: int | None = None
    ) -> list[SearchResult]: ...


@dataclass(frozen=True)
class HybridConfig:
    rrf_k: int
    dense_weight: float
    bm25_weight: float
    candidate_k: int


def _require_non_negative_float(
    mapping: dict[str, object], key: str, context: str
) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    num = float(value)
    if num < 0.0:
        raise ValueError(f"{context}.{key} must be >= 0")
    return num


def load_hybrid_config(path: Path) -> HybridConfig:
    """Load reciprocal rank fusion settings from configs/index.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("hybrid"), "hybrid")

    rrf_k = _require_int(cfg, "rrf_k", "hybrid")
    candidate_k = _require_int(cfg, "candidate_k", "hybrid")
    dense_weight = _require_non_negative_float(cfg, "dense_weight", "hybrid")
    bm25_weight = _require_non_negative_float(cfg, "bm25_weight", "hybrid")

    if rrf_k < 1:
        raise ValueError("hybrid.rrf_k must be >= 1")
    if candidate_k < 1:
        raise ValueError("hybrid.candidate_k must be >= 1")
    if dense_weight == 0.0 and bm25_weight == 0.0:
        raise ValueError("hybrid.dense_weight and bm25_weight cannot both be 0")

    return HybridConfig(
        rrf_k=rrf_k,
        dense_weight=dense_weight,
        bm25_weight=bm25_weight,
        candidate_k=candidate_k,
    )


def reciprocal_rank_fusion(
    dense_results: Sequence[SearchResult],
    bm25_results: Sequence[SearchResult],
    *,
    top_k: int,
    rrf_k: int = 60,
    dense_weight: float = 1.0,
    bm25_weight: float = 1.0,
) -> list[SearchResult]:
    """Merge ranked dense and BM25 lists using weighted Reciprocal Rank Fusion."""
    if top_k < 1:
        raise ValueError("top_k must be >= 1")
    if rrf_k < 1:
        raise ValueError("rrf_k must be >= 1")

    fused_scores: dict[str, float] = {}
    best_ranks: dict[str, int] = {}
    chunks_by_id: dict[str, object] = {}

    for weight, results in (
        (dense_weight, dense_results),
        (bm25_weight, bm25_results),
    ):
        if weight == 0.0:
            continue
        for item in results:
            cid = item.chunk.chunk_id
            chunks_by_id[cid] = item.chunk
            fused_scores[cid] = fused_scores.get(cid, 0.0) + (
                weight / (rrf_k + item.rank)
            )
            prev_best = best_ranks.get(cid)
            if prev_best is None or item.rank < prev_best:
                best_ranks[cid] = item.rank

    ordered_ids = sorted(
        fused_scores,
        key=lambda cid: (-fused_scores[cid], best_ranks[cid], cid),
    )
    return [
        SearchResult(
            rank=rank,
            score=fused_scores[cid],
            chunk=chunks_by_id[cid],  # type: ignore[arg-type]
        )
        for rank, cid in enumerate(ordered_ids[:top_k], start=1)
    ]


class HybridIndex:
    """Hybrid dense + BM25 retriever fused via Reciprocal Rank Fusion."""

    def __init__(
        self,
        *,
        dense_index: SearchRetrieverProtocol,
        bm25_index: BM25Index,
        index_config: IndexConfig,
        hybrid_config: HybridConfig,
    ) -> None:
        dense_ids = tuple(dense_index.chunk_ids)
        bm25_ids = bm25_index.chunk_ids
        if dense_ids != bm25_ids:
            raise ValueError(
                "Dense and BM25 indexes do not cover identical ordered chunk IDs"
            )
        self._dense = dense_index
        self._bm25 = bm25_index
        self._index_config = index_config
        self._hybrid_config = hybrid_config

    @property
    def chunk_ids(self) -> tuple[str, ...]:
        """Return aligned chunk IDs shared by dense and BM25."""
        return self._bm25.chunk_ids

    @property
    def chunks(self) -> tuple[ChunkRecord, ...]:
        """Return verified chunks shared by dense and BM25."""
        return self._bm25.chunks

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

        fetch_k = max(k, self._hybrid_config.candidate_k)
        if label_id is None:
            dense_results = self._dense.search(cleaned, top_k=fetch_k)
            bm25_results = self._bm25.search(cleaned, top_k=fetch_k)
        else:
            dense_results = self._dense.search(
                cleaned, top_k=fetch_k, label_id=label_id
            )
            bm25_results = self._bm25.search(cleaned, top_k=fetch_k, label_id=label_id)
        return reciprocal_rank_fusion(
            dense_results,
            bm25_results,
            top_k=k,
            rrf_k=self._hybrid_config.rrf_k,
            dense_weight=self._hybrid_config.dense_weight,
            bm25_weight=self._hybrid_config.bm25_weight,
        )


def load_hybrid_index(
    index_config: IndexConfig,
    bm25_config: BM25Config,
    hybrid_config: HybridConfig,
    *,
    embedder: EmbedderProtocol | None = None,
    index_dir_override: Path | None = None,
    chunks_path_override: Path | None = None,
    data_manifest_path_override: Path | None = None,
    corpus_path_override: Path | None = None,
) -> HybridIndex:
    """Load a verified dense index and build BM25 over those same chunks."""
    dense_index = load_dense_index(
        index_config,
        embedder=embedder,
        index_dir_override=index_dir_override,
        chunks_path_override=chunks_path_override,
        data_manifest_path_override=data_manifest_path_override,
        corpus_path_override=corpus_path_override,
    )
    bm25_index = build_bm25_index(
        dense_index.chunks,
        index_config,
        bm25_config,
    )
    return HybridIndex(
        dense_index=dense_index,
        bm25_index=bm25_index,
        index_config=index_config,
        hybrid_config=hybrid_config,
    )
