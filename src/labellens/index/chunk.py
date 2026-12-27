from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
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
    section_dedupe_children: dict[str, tuple[str, ...]] | None = None


_NON_WS_RE = re.compile(r"\S+")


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

    section_dedupe_children: dict[str, tuple[str, ...]] = {}
    if "section_dedupe_children" in cfg and cfg["section_dedupe_children"] is not None:
        dedupe_raw = _require_mapping(
            cfg["section_dedupe_children"], "chunk.section_dedupe_children"
        )
        for parent_name, children_raw in dedupe_raw.items():
            if not isinstance(parent_name, str) or not parent_name.strip():
                raise ValueError(
                    "Keys in 'chunk.section_dedupe_children' must be non-empty str"
                )
            if (
                not isinstance(children_raw, list)
                or not children_raw
                or not all(isinstance(c, str) and c.strip() for c in children_raw)
            ):
                raise ValueError(
                    "Values in 'chunk.section_dedupe_children' must be non-empty "
                    f"string lists (got invalid value for '{parent_name}')"
                )
            section_dedupe_children[parent_name.strip()] = tuple(
                c.strip() for c in children_raw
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
        section_dedupe_children=section_dedupe_children,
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
    prev_covered_end = 0

    while start < total:
        raw_end = min(start + content_budget, total)
        end = (
            raw_end
            if raw_end == total
            else _snap_end_to_word_boundary(offsets, start, raw_end)
        )

        # Ensure the verbatim slice fits max_tokens and leaves no characters lost at boundaries.
        chunk_text = ""
        token_count = 0
        used_char_end = prev_covered_end
        while end > start:
            char_start = 0 if start == 0 else offsets[start][0]
            if (
                char_start > prev_covered_end
                and stripped[prev_covered_end:char_start].strip()
            ):
                char_start = prev_covered_end
            char_end = len(stripped) if end == total else offsets[end - 1][1]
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
                used_char_end = char_end
                break
            end = _snap_end_to_word_boundary(offsets, start, end - 1)
            if end <= start:
                end = start + 1

        if chunk_text:
            chunks.append((chunk_text, token_count))
            found_at = stripped.find(
                chunk_text,
                max(0, (0 if start == 0 else offsets[start][0]) - len(chunk_text)),
            )
            if found_at != -1:
                prev_covered_end = max(prev_covered_end, found_at + len(chunk_text))
            else:
                prev_covered_end = max(prev_covered_end, used_char_end)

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


def strip_repeated_child_spans(
    parent_text: str, child_texts: Sequence[str]
) -> list[str]:
    """Remove word-aligned spans matching any child text (ignoring whitespace).

    Returns contiguous verbatim slices of `parent_text` that are not covered
    by any child text. Unique parent text is never dropped.
    """
    words = list(_NON_WS_RE.finditer(parent_text))
    if not words:
        return []
    if not child_texts:
        stripped = parent_text.strip()
        return [stripped] if stripped else []

    norm_parts: list[str] = []
    word_char_starts: list[int] = []
    cursor = 0
    for match in words:
        token = match.group(0)
        word_char_starts.append(cursor)
        norm_parts.append(token)
        cursor += len(token) + 1
    norm_parent = " ".join(norm_parts)
    start_to_word_idx = {pos: idx for idx, pos in enumerate(word_char_starts)}
    word_char_ends = [
        start + len(match.group(0))
        for start, match in zip(word_char_starts, words, strict=True)
    ]
    end_to_word_idx = {pos: idx for idx, pos in enumerate(word_char_ends)}

    covered = [False] * len(words)
    for child in child_texts:
        child_norm = " ".join(child.split())
        if not child_norm:
            continue
        search_from = 0
        while True:
            idx = norm_parent.find(child_norm, search_from)
            if idx == -1:
                break
            end_idx = idx + len(child_norm)
            start_word = start_to_word_idx.get(idx)
            end_word = end_to_word_idx.get(end_idx)
            if start_word is not None and end_word is not None:
                for w in range(start_word, end_word + 1):
                    covered[w] = True
            search_from = idx + 1

    if all(covered):
        return []
    if not any(covered):
        stripped = parent_text.strip()
        return [stripped] if stripped else []

    slices: list[str] = []
    run_start: int | None = None
    for idx, is_covered in enumerate(covered):
        if not is_covered and run_start is None:
            run_start = idx
        elif is_covered and run_start is not None:
            span = parent_text[words[run_start].start() : words[idx - 1].end()].strip()
            if span:
                slices.append(span)
            run_start = None
    if run_start is not None:
        span = parent_text[words[run_start].start() : words[-1].end()].strip()
        if span:
            slices.append(span)
    return slices


def chunk_label(
    record: LabelRecord,
    *,
    drug_name: str,
    source_url: str,
    tokenizer: TokenizerProtocol,
    max_tokens: int,
    overlap_tokens: int,
    special_tokens_overhead: int = 2,
    section_dedupe_children: Mapping[str, Sequence[str]] | None = None,
) -> list[ChunkRecord]:
    """Chunk one label section by section without joining across sections."""
    brand = "; ".join(record.brand_names)
    dedupe_map = section_dedupe_children or {}
    chunks: list[ChunkRecord] = []

    for section, parts in record.sections.items():
        if not parts:
            continue
        # Always match against the original un-stripped child section texts.
        child_texts: list[str] = []
        for child_section in dedupe_map.get(section, ()):
            child_texts.extend(record.sections.get(child_section, ()))

        section_chunk_idx = 0
        for part in parts:
            if not part.strip():
                continue
            deduped_parts = (
                strip_repeated_child_spans(part, child_texts) if child_texts else [part]
            )
            for deduped_part in deduped_parts:
                pieces = split_text_by_tokens(
                    deduped_part,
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
    seen_chunk_ids: set[str] = set()

    for record in records:
        active = drug_key(
            record.substance_names,
            salt_suffixes=salt_suffixes,
            inactive_ingredients=inactive_ingredients,
        )
        drug_name = format_drug_name(active) if active else "UNKNOWN"
        source_url = _load_source_url(record.raw_file_path, url_cache)
        label_chunks = chunk_label(
            record,
            drug_name=drug_name,
            source_url=source_url,
            tokenizer=resolved_tokenizer,
            max_tokens=chunk_config.max_tokens,
            overlap_tokens=chunk_config.overlap_tokens,
            special_tokens_overhead=chunk_config.special_tokens_overhead,
            section_dedupe_children=chunk_config.section_dedupe_children,
        )
        for chunk in label_chunks:
            if chunk.chunk_id in seen_chunk_ids:
                raise ValueError(f"Duplicate chunk_id detected: {chunk.chunk_id}")
            seen_chunk_ids.add(chunk.chunk_id)
        all_chunks.extend(label_chunks)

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
