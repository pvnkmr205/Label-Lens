from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.ingest.config import load_config as load_data_config
from labellens.ingest.parse import LabelRecord
from labellens.ingest.validate import drug_key, format_drug_name


class TokenEncoding(Protocol):
    @property
    def ids(self) -> Sequence[int]: ...

    @property
    def offsets(self) -> Sequence[tuple[int, int]]: ...


class TokenizerProtocol(Protocol):
    def encode(self, text: str, add_special_tokens: bool = True) -> TokenEncoding: ...


@dataclass(frozen=True)
class ChunkConfig:
    data_config_path: str
    input_path: str
    output_path: str
    tokenizer_name: str
    tokenizer_cache_dir: str
    model_max_tokens: int
    max_tokens: int
    overlap_tokens: int
    special_tokens_overhead: int


class ChunkRecord(BaseModel):
    """One verbatim chunk from a single section of a single FDA drug label."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str = Field(min_length=1)
    drug: str = Field(min_length=1)
    brand: str
    section: str = Field(min_length=1)
    label_id: str = Field(min_length=1)
    set_id: str | None = None
    effective_time: str | None = None
    source_url: str
    chunk_index: int = Field(ge=0)
    token_count: int = Field(ge=1)
    text: str = Field(min_length=1)


@dataclass(frozen=True)
class ChunkSummary:
    input_path: str
    output_path: str
    labels_read: int
    chunk_count: int
    chunks_per_section: dict[str, int]
    min_tokens: int
    max_tokens: int
    median_tokens: int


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


def load_chunk_config(path: Path) -> ChunkConfig:
    """Load chunking settings from configs/index.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("chunk"), "chunk")

    model_max_tokens = _require_int(cfg, "model_max_tokens", "chunk")
    max_tokens = _require_int(cfg, "max_tokens", "chunk")
    overlap_tokens = _require_int(cfg, "overlap_tokens", "chunk")
    overhead = _require_int(cfg, "special_tokens_overhead", "chunk")

    if model_max_tokens <= 0:
        raise ValueError("chunk.model_max_tokens must be > 0")
    if overhead < 0:
        raise ValueError("chunk.special_tokens_overhead must be >= 0")
    if max_tokens <= overhead or max_tokens > model_max_tokens:
        raise ValueError(
            "chunk.max_tokens must be > special_tokens_overhead and <= model_max_tokens"
        )
    content_budget = max_tokens - overhead
    if overlap_tokens < 0 or overlap_tokens >= content_budget:
        raise ValueError(
            "chunk.overlap_tokens must be >= 0 and < (max_tokens - special_tokens_overhead)"
        )

    return ChunkConfig(
        data_config_path=_require_str(cfg, "data_config_path", "chunk"),
        input_path=_require_str(cfg, "input_path", "chunk"),
        output_path=_require_str(cfg, "output_path", "chunk"),
        tokenizer_name=_require_str(cfg, "tokenizer_name", "chunk"),
        tokenizer_cache_dir=_require_str(cfg, "tokenizer_cache_dir", "chunk"),
        model_max_tokens=model_max_tokens,
        max_tokens=max_tokens,
        overlap_tokens=overlap_tokens,
        special_tokens_overhead=overhead,
    )


def load_hf_tokenizer(config: ChunkConfig) -> TokenizerProtocol:
    """Download/cache and load the tokenizer.json without truncation or padding."""
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    cache_dir = Path(config.tokenizer_cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    tokenizer_path = hf_hub_download(
        repo_id=config.tokenizer_name,
        filename="tokenizer.json",
        cache_dir=str(cache_dir),
    )
    tokenizer = Tokenizer.from_file(tokenizer_path)
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


def _snap_end_to_word_boundary(
    offsets: Sequence[tuple[int, int]], start: int, end: int
) -> int:
    """Avoid ending inside a multi-token word when possible."""
    candidate = end
    while (
        candidate > start + 1
        and candidate < len(offsets)
        and offsets[candidate][0] == offsets[candidate - 1][1]
    ):
        candidate -= 1
    return candidate


def _snap_start_to_word_boundary(
    offsets: Sequence[tuple[int, int]], min_start: int, max_start: int
) -> int:
    """Advance overlap start to the beginning of a word when possible."""
    candidate = min_start
    while (
        candidate < max_start
        and candidate > 0
        and offsets[candidate][0] == offsets[candidate - 1][1]
    ):
        candidate += 1
    return candidate


def split_text_by_tokens(
    text: str,
    tokenizer: TokenizerProtocol,
    *,
    max_tokens: int,
    overlap_tokens: int,
    special_tokens_overhead: int = 2,
) -> list[tuple[str, int]]:
    """Split a single text block into verbatim slices measured in tokenizer tokens.

    Returns a list of (chunk_text, token_count_including_special_tokens).
    """
    stripped = text.strip()
    if not stripped:
        return []

    full_count = len(tokenizer.encode(stripped, add_special_tokens=True).ids)
    if full_count <= max_tokens:
        return [(stripped, full_count)]

    encoding = tokenizer.encode(stripped, add_special_tokens=False)
    offsets = [span for span in encoding.offsets if span[1] > span[0]]
    if not offsets:
        return []

    content_budget = max_tokens - special_tokens_overhead
    if content_budget <= 0:
        raise ValueError("max_tokens must exceed special_tokens_overhead")

    chunks: list[tuple[str, int]] = []
    start = 0
    total = len(offsets)

    while start < total:
        raw_end = min(start + content_budget, total)
        end = (
            raw_end
            if raw_end == total
            else _snap_end_to_word_boundary(offsets, start, raw_end)
        )

        # Ensure the verbatim slice fits max_tokens even if boundary re-tokenization adds tokens.
        chunk_text = ""
        token_count = 0
        while end > start:
            char_start = offsets[start][0]
            char_end = offsets[end - 1][1]
            candidate_text = stripped[char_start:char_end].strip()
            if not candidate_text:
                end -= 1
                continue
            candidate_count = len(
                tokenizer.encode(candidate_text, add_special_tokens=True).ids
            )
            if candidate_count <= max_tokens or end == start + 1:
                chunk_text = candidate_text
                token_count = candidate_count
                break
            end = _snap_end_to_word_boundary(offsets, start, end - 1)
            if end <= start:
                end = start + 1

        if chunk_text:
            chunks.append((chunk_text, token_count))

        if end >= total:
            break

        next_start = max(end - overlap_tokens, start + 1)
        if next_start < end:
            snapped_start = _snap_start_to_word_boundary(offsets, next_start, end)
            if snapped_start > start:
                next_start = snapped_start
        start = next_start

    return chunks


def _load_source_url(raw_file_path: str, cache: dict[str, str]) -> str:
    if raw_file_path in cache:
        return cache[raw_file_path]
    meta_path = Path(raw_file_path).with_suffix(".meta.json")
    source_url = ""
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        raw_url = meta.get("request_url")
        if isinstance(raw_url, str):
            source_url = raw_url
    cache[raw_file_path] = source_url
    return source_url


def chunk_label(
    record: LabelRecord,
    *,
    drug_name: str,
    source_url: str,
    tokenizer: TokenizerProtocol,
    max_tokens: int,
    overlap_tokens: int,
    special_tokens_overhead: int = 2,
) -> list[ChunkRecord]:
    """Chunk one label section by section without joining across sections."""
    brand = "; ".join(record.brand_names)
    chunks: list[ChunkRecord] = []

    for section, parts in record.sections.items():
        if not parts:
            continue
        section_chunk_idx = 0
        for part in parts:
            if not part.strip():
                continue
            pieces = split_text_by_tokens(
                part,
                tokenizer,
                max_tokens=max_tokens,
                overlap_tokens=overlap_tokens,
                special_tokens_overhead=special_tokens_overhead,
            )
            for piece_text, token_count in pieces:
                chunk_id = f"{record.id}:{section}:{section_chunk_idx:04d}"
                chunks.append(
                    ChunkRecord(
                        chunk_id=chunk_id,
                        drug=drug_name,
                        brand=brand,
                        section=section,
                        label_id=record.id,
                        set_id=record.set_id,
                        effective_time=record.effective_time,
                        source_url=source_url,
                        chunk_index=section_chunk_idx,
                        token_count=token_count,
                        text=piece_text,
                    )
                )
                section_chunk_idx += 1

    return chunks


def _median(values: Sequence[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) // 2


def chunk_corpus(
    chunk_config: ChunkConfig,
    *,
    tokenizer: TokenizerProtocol | None = None,
    input_path_override: Path | None = None,
    output_path_override: Path | None = None,
    salt_suffixes: Sequence[str] = (),
    inactive_ingredients: Sequence[str] = (),
) -> tuple[list[ChunkRecord], ChunkSummary]:
    """Read corpus.jsonl, chunk every label by section, and write chunks.jsonl."""
    input_path = (
        input_path_override
        if input_path_override is not None
        else Path(chunk_config.input_path)
    )
    output_path = (
        output_path_override
        if output_path_override is not None
        else Path(chunk_config.output_path)
    )
    if not input_path.is_file():
        raise FileNotFoundError(f"Corpus file not found: {input_path}")

    resolved_tokenizer = (
        tokenizer if tokenizer is not None else load_hf_tokenizer(chunk_config)
    )

    records = [
        LabelRecord.model_validate_json(line)
        for line in input_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not records:
        raise ValueError(f"No label records found in {input_path}")

    url_cache: dict[str, str] = {}
    all_chunks: list[ChunkRecord] = []

    for record in records:
        active = drug_key(
            record.substance_names,
            salt_suffixes=salt_suffixes,
            inactive_ingredients=inactive_ingredients,
        )
        drug_name = format_drug_name(active) if active else "UNKNOWN"
        source_url = _load_source_url(record.raw_file_path, url_cache)
        all_chunks.extend(
            chunk_label(
                record,
                drug_name=drug_name,
                source_url=source_url,
                tokenizer=resolved_tokenizer,
                max_tokens=chunk_config.max_tokens,
                overlap_tokens=chunk_config.overlap_tokens,
                special_tokens_overhead=chunk_config.special_tokens_overhead,
            )
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fh:
        for chunk in all_chunks:
            fh.write(chunk.model_dump_json())
            fh.write("\n")

    section_counts = dict(sorted(Counter(c.section for c in all_chunks).items()))
    token_counts = [c.token_count for c in all_chunks]
    summary = ChunkSummary(
        input_path=input_path.as_posix(),
        output_path=output_path.as_posix(),
        labels_read=len(records),
        chunk_count=len(all_chunks),
        chunks_per_section=section_counts,
        min_tokens=min(token_counts) if token_counts else 0,
        max_tokens=max(token_counts) if token_counts else 0,
        median_tokens=_median(token_counts),
    )
    return all_chunks, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Chunk corpus.jsonl by section and token length for bge-small."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/index.yaml"),
        help="Path to index YAML configuration file.",
    )
    args = parser.parse_args(argv)

    chunk_config = load_chunk_config(args.config)
    data_config = load_data_config(Path(chunk_config.data_config_path))
    salt_suffixes = data_config.validate.salt_suffixes if data_config.validate else ()
    inactive = data_config.validate.inactive_ingredients if data_config.validate else ()

    _, summary = chunk_corpus(
        chunk_config,
        salt_suffixes=salt_suffixes,
        inactive_ingredients=inactive,
    )

    print(f"Input: {summary.input_path} ({summary.labels_read} labels)")
    print(f"Output written: {summary.output_path} ({summary.chunk_count} chunks)")
    print(
        f"Token length range (incl. special tokens): "
        f"min={summary.min_tokens}, median={summary.median_tokens}, "
        f"max={summary.max_tokens} (limit={chunk_config.max_tokens}, "
        f"model_max={chunk_config.model_max_tokens})"
    )
    print("\nChunks per section:")
    for section, count in summary.chunks_per_section.items():
        print(f"  {section:28s}: {count:4d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
