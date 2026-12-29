from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

import faiss
import numpy as np
import yaml

from labellens.index.chunk import (
    ChunkConfig,
    ChunkRecord,
    TokenizerProtocol,
    load_hf_tokenizer,
)


class EmbedderProtocol(Protocol):
    def embed_passages(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


DEFAULT_HEADER_FORMAT = "Drug: {drug} | Brand: {brand} | Section: {section}\n{text}"
_SECTION_NUM_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*\s+")
_TITLE_STOPWORDS = frozenset(
    {"in", "of", "and", "or", "the", "for", "with", "to", "by", "on", "at", "a", "an"}
)


@dataclass(frozen=True)
class IndexConfig:
    chunks_path: str
    index_dir: str
    index_filename: str
    metadata_filename: str
    manifest_filename: str
    model_name: str
    model_cache_dir: str
    tokenizer_name: str
    tokenizer_cache_dir: str
    model_max_tokens: int
    heading_max_words: int
    header_format: str
    batch_size: int
    query_instruction: str
    default_top_k: int
    data_manifest_path: str | None = None
    corpus_path: str | None = None


@dataclass(frozen=True)
class SkippedChunkInfo:
    chunk_id: str
    drug: str
    section: str
    token_count: int
    text: str


@dataclass(frozen=True)
class IndexSummary:
    chunks_path: str
    chunks_sha256: str
    index_dir: str
    model_name: str
    header_format: str
    dimension: int
    total_chunks_read: int
    indexed_count: int
    skipped_count: int
    skipped_chunks: list[SkippedChunkInfo]
    max_embedded_tokens: int
    build_seconds: float
    index_size_bytes: int
    data_manifest_path: str | None = None
    data_manifest_sha256: str | None = None
    corpus_path: str | None = None
    corpus_sha256: str | None = None
    index_sha256: str = ""
    metadata_sha256: str = ""


@dataclass(frozen=True)
class SearchResult:
    rank: int
    score: float
    chunk: ChunkRecord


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


def load_index_config(path: Path) -> IndexConfig:
    """Load vector index settings from configs/index.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("index"), "index")

    model_max_tokens = _require_int(cfg, "model_max_tokens", "index")
    heading_max_words = _require_int(cfg, "heading_max_words", "index")
    batch_size = _require_int(cfg, "batch_size", "index")
    default_top_k = _require_int(cfg, "default_top_k", "index")

    if model_max_tokens <= 0:
        raise ValueError("index.model_max_tokens must be > 0")
    if heading_max_words < 1:
        raise ValueError("index.heading_max_words must be >= 1")
    if batch_size < 1:
        raise ValueError("index.batch_size must be >= 1")
    if default_top_k < 1:
        raise ValueError("index.default_top_k must be >= 1")

    header_format = cfg.get("header_format")
    if not isinstance(header_format, str) or "{text}" not in header_format:
        raise ValueError(
            "Missing or invalid 'header_format' containing '{text}' in index"
        )

    query_instruction = cfg.get("query_instruction")
    if not isinstance(query_instruction, str) or not query_instruction:
        raise ValueError("Missing or invalid string 'query_instruction' in index")

    raw_data_manifest = cfg.get("data_manifest_path")
    data_manifest_path = (
        _require_str(cfg, "data_manifest_path", "index")
        if raw_data_manifest is not None
        else None
    )
    raw_corpus = cfg.get("corpus_path")
    corpus_path = (
        _require_str(cfg, "corpus_path", "index") if raw_corpus is not None else None
    )

    return IndexConfig(
        chunks_path=_require_str(cfg, "chunks_path", "index"),
        index_dir=_require_str(cfg, "index_dir", "index"),
        index_filename=_require_str(cfg, "index_filename", "index"),
        metadata_filename=_require_str(cfg, "metadata_filename", "index"),
        manifest_filename=_require_str(cfg, "manifest_filename", "index"),
        model_name=_require_str(cfg, "model_name", "index"),
        model_cache_dir=_require_str(cfg, "model_cache_dir", "index"),
        tokenizer_name=_require_str(cfg, "tokenizer_name", "index"),
        tokenizer_cache_dir=_require_str(cfg, "tokenizer_cache_dir", "index"),
        model_max_tokens=model_max_tokens,
        heading_max_words=heading_max_words,
        header_format=header_format,
        batch_size=batch_size,
        query_instruction=query_instruction,
        default_top_k=default_top_k,
        data_manifest_path=data_manifest_path,
        corpus_path=corpus_path,
    )


def _l2_normalize(vectors: np.ndarray) -> np.ndarray:
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 0.0, norms, 1.0)
    return (arr / norms).astype(np.float32, copy=False)


class FastEmbedder:
    """CPU-only fastembed wrapper for BGE passage and query embeddings."""

    def __init__(self, config: IndexConfig) -> None:
        from fastembed import TextEmbedding

        cache_dir = Path(config.model_cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._batch_size = config.batch_size
        self._model = TextEmbedding(
            model_name=config.model_name,
            cache_dir=str(cache_dir),
            providers=["CPUExecutionProvider"],
        )

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        vectors = list(self._model.embed(list(texts), batch_size=self._batch_size))
        return _l2_normalize(np.vstack(vectors))

    def embed_query(self, text: str) -> np.ndarray:
        vectors = list(self._model.embed([text], batch_size=1))
        return _l2_normalize(np.vstack(vectors))[0]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _validate_unique_chunk_ids(chunks: Sequence[ChunkRecord]) -> None:
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.chunk_id in seen:
            raise ValueError(f"Duplicate chunk_id detected: {chunk.chunk_id}")
        seen.add(chunk.chunk_id)


def is_heading_chunk(text: str, *, max_words: int = 12) -> bool:
    """Return True only for standalone section/subsection headings, never sentences."""
    s = text.strip()
    if not s or "\n" in s:
        return False
    if s[-1] in ".!?;:":
        return False

    m = _SECTION_NUM_PREFIX_RE.match(s)
    body = s[m.end() :].strip() if m is not None else s
    if not body or any(ch in body for ch in ".!?;:"):
        return False
    if not any(ch.isalpha() for ch in body):
        return False

    words = body.split()
    if not (1 <= len(words) <= max_words):
        return False

    for idx, word in enumerate(words):
        alpha = re.sub(r"[^A-Za-z]", "", word)
        if not alpha:
            continue
        if alpha.isupper():
            continue
        if alpha[0].isupper() and (len(alpha) == 1 or alpha[1:].islower()):
            continue
        if idx > 0 and word.lower() in _TITLE_STOPWORDS:
            continue
        return False
    return True


def format_passage_for_embedding(
    chunk: ChunkRecord,
    header_format: str = DEFAULT_HEADER_FORMAT,
) -> str:
    """Build the passage string using the configured header format."""
    return header_format.format(
        drug=chunk.drug,
        brand=chunk.brand,
        section=chunk.section,
        text=chunk.text,
    )


def _tokenizer_from_index_config(config: IndexConfig) -> TokenizerProtocol:
    dummy_chunk_cfg = ChunkConfig(
        data_config_path="",
        input_path="",
        output_path="",
        tokenizer_name=config.tokenizer_name,
        tokenizer_cache_dir=config.tokenizer_cache_dir,
        model_max_tokens=config.model_max_tokens,
        max_tokens=config.model_max_tokens,
        overlap_tokens=0,
        special_tokens_overhead=2,
    )
    return load_hf_tokenizer(dummy_chunk_cfg)


def _hash_optional_input(
    config_value: str | None,
    override: Path | None,
    *,
    label: str,
) -> tuple[str | None, str | None]:
    resolved = (
        override
        if override is not None
        else (Path(config_value) if config_value is not None else None)
    )
    if resolved is None:
        return None, None
    if not resolved.is_file():
        raise FileNotFoundError(f"{label} file not found: {resolved}")
    return resolved.as_posix(), _sha256_file(resolved)


def build_index(
    config: IndexConfig,
    *,
    embedder: EmbedderProtocol | None = None,
    tokenizer: TokenizerProtocol | None = None,
    chunks_path_override: Path | None = None,
    index_dir_override: Path | None = None,
    data_manifest_path_override: Path | None = None,
    corpus_path_override: Path | None = None,
) -> IndexSummary:
    """Embed non-heading chunks with metadata headers and save a FAISS CPU index."""
    started = time.perf_counter()
    chunks_path = (
        chunks_path_override
        if chunks_path_override is not None
        else Path(config.chunks_path)
    )
    index_dir = (
        index_dir_override if index_dir_override is not None else Path(config.index_dir)
    )
    if not chunks_path.is_file():
        raise FileNotFoundError(f"Chunks file not found: {chunks_path}")
    data_manifest_path_str, data_manifest_sha256 = _hash_optional_input(
        config.data_manifest_path,
        data_manifest_path_override,
        label="Data manifest",
    )
    corpus_path_str, corpus_sha256 = _hash_optional_input(
        config.corpus_path,
        corpus_path_override,
        label="Corpus",
    )

    all_chunks = [
        ChunkRecord.model_validate_json(line)
        for line in chunks_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not all_chunks:
        raise ValueError(f"No chunks found in {chunks_path}")
    _validate_unique_chunk_ids(all_chunks)
    chunks_sha256 = _sha256_file(chunks_path)

    resolved_tokenizer = (
        tokenizer if tokenizer is not None else _tokenizer_from_index_config(config)
    )
    resolved_embedder = embedder if embedder is not None else FastEmbedder(config)

    indexed_chunks: list[ChunkRecord] = []
    skipped_chunks: list[SkippedChunkInfo] = []
    passage_texts: list[str] = []
    max_embedded_tokens = 0

    for chunk in all_chunks:
        if is_heading_chunk(chunk.text, max_words=config.heading_max_words):
            skipped_chunks.append(
                SkippedChunkInfo(
                    chunk_id=chunk.chunk_id,
                    drug=chunk.drug,
                    section=chunk.section,
                    token_count=chunk.token_count,
                    text=chunk.text,
                )
            )
            continue

        passage = format_passage_for_embedding(chunk, config.header_format)
        total_tokens = len(
            resolved_tokenizer.encode(passage, add_special_tokens=True).ids
        )
        if total_tokens > config.model_max_tokens:
            raise ValueError(
                f"Chunk {chunk.chunk_id} with header has {total_tokens} tokens, "
                f"exceeding model_max_tokens={config.model_max_tokens}"
            )
        max_embedded_tokens = max(max_embedded_tokens, total_tokens)

        indexed_chunks.append(chunk)
        passage_texts.append(passage)

    if not indexed_chunks:
        raise ValueError(f"All {len(all_chunks)} chunks were identified as headings")

    matrix = _l2_normalize(resolved_embedder.embed_passages(passage_texts))
    if matrix.shape[0] != len(indexed_chunks):
        raise ValueError(
            f"Embedder returned {matrix.shape[0]} vectors for {len(indexed_chunks)} chunks"
        )
    dim = int(matrix.shape[1])

    faiss_index = faiss.IndexFlatIP(dim)
    faiss_index.add(matrix)

    index_dir.mkdir(parents=True, exist_ok=True)
    index_path = index_dir / config.index_filename
    metadata_path = index_dir / config.metadata_filename
    manifest_path = index_dir / config.manifest_filename

    faiss.write_index(faiss_index, str(index_path))
    with metadata_path.open("w", encoding="utf-8", newline="\n") as fh:
        for chunk in indexed_chunks:
            fh.write(chunk.model_dump_json())
            fh.write("\n")

    build_seconds = round(time.perf_counter() - started, 3)
    index_size_bytes = index_path.stat().st_size
    index_sha256 = _sha256_file(index_path)
    metadata_sha256 = _sha256_file(metadata_path)

    summary = IndexSummary(
        chunks_path=chunks_path.as_posix(),
        chunks_sha256=chunks_sha256,
        index_dir=index_dir.as_posix(),
        model_name=config.model_name,
        header_format=config.header_format,
        dimension=dim,
        total_chunks_read=len(all_chunks),
        indexed_count=len(indexed_chunks),
        skipped_count=len(skipped_chunks),
        skipped_chunks=skipped_chunks,
        max_embedded_tokens=max_embedded_tokens,
        build_seconds=build_seconds,
        index_size_bytes=index_size_bytes,
        data_manifest_path=data_manifest_path_str,
        data_manifest_sha256=data_manifest_sha256,
        corpus_path=corpus_path_str,
        corpus_sha256=corpus_sha256,
        index_sha256=index_sha256,
        metadata_sha256=metadata_sha256,
    )
    manifest_path.write_text(
        json.dumps(asdict(summary), indent=2) + "\n", encoding="utf-8"
    )
    return summary


class DenseIndex:
    """Loaded FAISS dense index + aligned chunk metadata."""

    def __init__(
        self,
        *,
        faiss_index: faiss.Index,
        chunks: Sequence[ChunkRecord],
        config: IndexConfig,
        embedder: EmbedderProtocol,
    ) -> None:
        self._index = faiss_index
        self._chunks = list(chunks)
        self._config = config
        self._embedder = embedder

    @property
    def chunks(self) -> tuple[ChunkRecord, ...]:
        """Return indexed chunks in FAISS row order."""
        return tuple(self._chunks)

    @property
    def chunk_ids(self) -> tuple[str, ...]:
        """Return indexed chunk IDs in FAISS row order."""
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
        k = top_k if top_k is not None else self._config.default_top_k
        if k < 1:
            raise ValueError("top_k must be >= 1")
        total_chunks = len(self._chunks)
        if total_chunks == 0:
            return []

        prefixed_query = f"{self._config.query_instruction}{cleaned}"
        query_vec = _l2_normalize(self._embedder.embed_query(prefixed_query))
        search_k = total_chunks if label_id is not None else min(k, total_chunks)
        scores, indices = self._index.search(query_vec, search_k)

        results: list[SearchResult] = []
        for idx, score in zip(indices[0].tolist(), scores[0].tolist(), strict=True):
            if idx < 0 or idx >= total_chunks:
                continue
            chunk = self._chunks[idx]
            if label_id is not None and chunk.label_id != label_id:
                continue
            results.append(
                SearchResult(rank=len(results) + 1, score=float(score), chunk=chunk)
            )
            if len(results) >= k:
                break
        return results


def _require_manifest_sha256(manifest: dict[str, Any], field: str) -> str:
    value = manifest.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"Index manifest missing hash record '{field}'; run make index"
        )
    return value


def _verify_optional_manifest_hash(
    config_value: str | None,
    manifest: dict[str, Any],
    override: Path | None,
    *,
    path_key: str,
    hash_key: str,
    label: str,
) -> None:
    resolved: Path | None
    if override is not None:
        resolved = override
    elif config_value is not None:
        resolved = Path(config_value)
    else:
        recorded = manifest.get(path_key)
        resolved = (
            Path(recorded) if isinstance(recorded, str) and recorded.strip() else None
        )

    if resolved is not None:
        if not resolved.is_file():
            raise ValueError(f"{label} file not found ({resolved}); run make index")
        expected_sha256 = _require_manifest_sha256(manifest, hash_key)
        actual_sha256 = _sha256_file(resolved)
        if expected_sha256 != actual_sha256:
            raise ValueError(f"Index manifest {hash_key} mismatch; run make index")
    elif manifest.get(hash_key) is not None:
        raise ValueError(
            f"Index manifest missing {path_key} for recorded {hash_key}; run make index"
        )


def load_validated_index_chunks(
    config: IndexConfig,
    *,
    index_dir_override: Path | None = None,
    chunks_path_override: Path | None = None,
    data_manifest_path_override: Path | None = None,
    corpus_path_override: Path | None = None,
) -> tuple[list[ChunkRecord], dict[str, Any]]:
    """Verify manifest freshness, index file hashes, and duplicate IDs."""
    index_dir = (
        index_dir_override if index_dir_override is not None else Path(config.index_dir)
    )
    chunks_path = (
        chunks_path_override
        if chunks_path_override is not None
        else Path(config.chunks_path)
    )
    index_path = index_dir / config.index_filename
    metadata_path = index_dir / config.metadata_filename
    manifest_path = index_dir / config.manifest_filename
    if not index_path.is_file():
        raise FileNotFoundError(f"FAISS index not found ({index_path}); run make index")
    if not metadata_path.is_file():
        raise FileNotFoundError(
            f"Index metadata not found ({metadata_path}); run make index"
        )
    if not manifest_path.is_file():
        raise ValueError(f"Index manifest missing ({manifest_path}); run make index")
    if not chunks_path.is_file():
        raise ValueError(
            f"Source chunks file not found ({chunks_path}); run make index"
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise TypeError("Invalid index manifest format; run make index")

    if manifest.get("model_name") != config.model_name:
        raise ValueError(
            f"Index manifest model_name mismatch: index has {manifest.get('model_name')!r}, "
            f"config has {config.model_name!r}; run make index"
        )
    if manifest.get("header_format") != config.header_format:
        raise ValueError(
            f"Index manifest header_format mismatch: index has {manifest.get('header_format')!r}, "
            f"config has {config.header_format!r}; run make index"
        )

    expected_chunks_sha256 = _require_manifest_sha256(manifest, "chunks_sha256")
    actual_chunks_sha256 = _sha256_file(chunks_path)
    if expected_chunks_sha256 != actual_chunks_sha256:
        raise ValueError("Index manifest chunks_sha256 mismatch; run make index")

    _verify_optional_manifest_hash(
        config.data_manifest_path,
        manifest,
        data_manifest_path_override,
        path_key="data_manifest_path",
        hash_key="data_manifest_sha256",
        label="Data manifest",
    )
    _verify_optional_manifest_hash(
        config.corpus_path,
        manifest,
        corpus_path_override,
        path_key="corpus_path",
        hash_key="corpus_sha256",
        label="Corpus",
    )

    chunks = [
        ChunkRecord.model_validate_json(line)
        for line in metadata_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    _validate_unique_chunk_ids(chunks)

    expected_index_sha256 = _require_manifest_sha256(manifest, "index_sha256")
    actual_index_sha256 = _sha256_file(index_path)
    if expected_index_sha256 != actual_index_sha256:
        raise ValueError("Index manifest index_sha256 mismatch; run make index")

    expected_metadata_sha256 = _require_manifest_sha256(manifest, "metadata_sha256")
    actual_metadata_sha256 = _sha256_file(metadata_path)
    if expected_metadata_sha256 != actual_metadata_sha256:
        raise ValueError("Index manifest metadata_sha256 mismatch; run make index")

    expected_count = manifest.get("indexed_count")
    if expected_count is None:
        raise ValueError("Index manifest missing 'indexed_count'; run make index")
    if isinstance(expected_count, bool) or not isinstance(expected_count, int):
        raise TypeError("Index manifest invalid 'indexed_count'; run make index")
    if expected_count != len(chunks):
        raise ValueError(
            f"Index manifest indexed_count mismatch ({expected_count} != {len(chunks)}); run make index"
        )
    return chunks, manifest


def load_dense_index(
    config: IndexConfig,
    *,
    embedder: EmbedderProtocol | None = None,
    index_dir_override: Path | None = None,
    chunks_path_override: Path | None = None,
    data_manifest_path_override: Path | None = None,
    corpus_path_override: Path | None = None,
) -> DenseIndex:
    """Load an existing FAISS CPU index and aligned ChunkRecords from disk."""
    index_dir = (
        index_dir_override if index_dir_override is not None else Path(config.index_dir)
    )
    index_path = index_dir / config.index_filename
    if not index_path.is_file():
        raise FileNotFoundError(f"FAISS index not found ({index_path}); run make index")

    chunks, _ = load_validated_index_chunks(
        config,
        index_dir_override=index_dir_override,
        chunks_path_override=chunks_path_override,
        data_manifest_path_override=data_manifest_path_override,
        corpus_path_override=corpus_path_override,
    )
    faiss_index = faiss.read_index(str(index_path))
    if faiss_index.ntotal != len(chunks):
        raise ValueError(
            f"FAISS index count ({faiss_index.ntotal}) != metadata count ({len(chunks)}); run make index"
        )
    resolved_embedder = embedder if embedder is not None else FastEmbedder(config)
    return DenseIndex(
        faiss_index=faiss_index,
        chunks=chunks,
        config=config,
        embedder=resolved_embedder,
    )


def format_search_results(
    results: Sequence[SearchResult], *, preview_chars: int = 200
) -> str:
    """Format top-k results with drug, section, score, and a 200-char text preview."""
    if not results:
        return "(no matching chunks)"
    lines: list[str] = []
    for item in results:
        snippet = " ".join(item.chunk.text.split())[:preview_chars]
        lines.append(
            f"[{item.rank}] drug={item.chunk.drug} | section={item.chunk.section} | "
            f"score={item.score:.4f}\n    {snippet}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build or query the CPU FAISS dense index over chunks.jsonl."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_parser = subparsers.add_parser("build", help="Build the FAISS index.")
    build_parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/index.yaml"),
        help="Path to index YAML configuration file.",
    )

    search_parser = subparsers.add_parser("search", help="Query the FAISS index.")
    search_parser.add_argument(
        "question_pos",
        nargs="?",
        default=None,
        help="Question to search.",
    )
    search_parser.add_argument(
        "--question",
        dest="question_flag",
        default=None,
        help="Question to search (alternative to positional argument).",
    )
    search_parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/index.yaml"),
        help="Path to index YAML configuration file.",
    )
    search_parser.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Number of top chunks to display.",
    )

    args = parser.parse_args(argv)
    config = load_index_config(args.config)

    if args.command == "build":
        summary = build_index(config)
        print(f"Input chunks: {summary.chunks_path} ({summary.total_chunks_read})")
        print(
            f"Index written: {summary.index_dir}/{config.index_filename} "
            f"({summary.indexed_count} vectors, dim={summary.dimension}, "
            f"{summary.index_size_bytes} bytes, built in {summary.build_seconds:.2f}s)"
        )
        print(f"Max embedded tokens (with header): {summary.max_embedded_tokens}")
        print(f"Skipped heading-only chunks: {summary.skipped_count}")
        for skipped in summary.skipped_chunks:
            print(
                f"  {skipped.chunk_id} | {skipped.drug} | {skipped.section} | "
                f"tokens={skipped.token_count} | {skipped.text!r}"
            )
        return 0

    question = args.question_flag or args.question_pos
    if not question:
        print("Error: provide a question (positional or --question).", file=sys.stderr)
        return 1

    dense_index = load_dense_index(config)
    results = dense_index.search(question, top_k=args.top_k)
    print(f"Question: {question}")
    print(format_search_results(results, preview_chars=200))
    return 0


if __name__ == "__main__":
    sys.exit(main())
