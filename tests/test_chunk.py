from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from labellens.index.chunk import (
    ChunkConfig,
    ChunkRecord,
    chunk_corpus,
    chunk_label,
    load_chunk_config,
    split_text_by_tokens,
    strip_repeated_child_spans,
)
from labellens.ingest.parse import LabelRecord

_WORD_RE = re.compile(r"\S+")


@dataclass(frozen=True)
class _FakeEncoding:
    ids: list[int]
    offsets: list[tuple[int, int]]


class FakeTokenizer:
    """Offline word-level tokenizer with optional subword splitting on '-'."""

    def __init__(self, *, split_hyphens: bool = False):
        self.split_hyphens = split_hyphens

    def encode(self, text: str, add_special_tokens: bool = True) -> _FakeEncoding:
        ids: list[int] = []
        offsets: list[tuple[int, int]] = []
        for match in _WORD_RE.finditer(text):
            word = match.group(0)
            start = match.start()
            if self.split_hyphens and "-" in word:
                pos = start
                parts = re.split(r"(-)", word)
                for piece in parts:
                    if piece:
                        ids.append(hash(piece) & 0xFFFF)
                        offsets.append((pos, pos + len(piece)))
                        pos += len(piece)
            else:
                ids.append(hash(word) & 0xFFFF)
                offsets.append((start, match.end()))
        if add_special_tokens:
            return _FakeEncoding(
                ids=[101, *ids, 102], offsets=[(0, 0), *offsets, (0, 0)]
            )
        return _FakeEncoding(ids=ids, offsets=offsets)


def _label(
    label_id: str,
    *,
    sections: dict[str, list[str]],
    raw_file_path: str,
    brand: str = "BrandX",
    substances: list[str] | None = None,
) -> LabelRecord:
    return LabelRecord(
        id=label_id,
        set_id=f"set-{label_id}",
        effective_time="20260101",
        brand_names=[brand],
        generic_names=substances or ["METFORMIN"],
        substance_names=substances or ["METFORMIN HYDROCHLORIDE"],
        manufacturers=["Maker"],
        application_numbers=["NDA000001"],
        source_query="q",
        raw_file_path=raw_file_path,
        sections=sections,
    )


def test_load_repo_chunk_config_fits_bge_small_limit():
    cfg = load_chunk_config(Path("configs/index.yaml"))
    assert cfg.tokenizer_name == "BAAI/bge-small-en-v1.5"
    assert cfg.model_max_tokens == 512
    assert cfg.max_tokens <= cfg.model_max_tokens
    assert 0 < cfg.overlap_tokens < (cfg.max_tokens - cfg.special_tokens_overhead)


def test_load_chunk_config_rejects_invalid_overlap(tmp_path: Path):
    bad_cfg = tmp_path / "index.yaml"
    bad_cfg.write_text(
        """chunk:
  data_config_path: "configs/data.yaml"
  input_path: "data/processed/corpus.jsonl"
  output_path: "data/processed/chunks.jsonl"
  tokenizer_name: "BAAI/bge-small-en-v1.5"
  tokenizer_cache_dir: ".cache/tokenizers"
  model_max_tokens: 512
  max_tokens: 10
  overlap_tokens: 9
  special_tokens_overhead: 2
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="overlap_tokens"):
        load_chunk_config(bad_cfg)


def test_split_text_by_tokens_preserves_verbatim_and_overlaps():
    tok = FakeTokenizer()
    words = [f"Word{i}" for i in range(25)]
    text = "  " + " ".join(words) + "  "

    pieces = split_text_by_tokens(
        text, tok, max_tokens=12, overlap_tokens=3, special_tokens_overhead=2
    )
    assert len(pieces) == 4
    for piece_text, count in pieces:
        assert piece_text in text  # exact casing/substring preserved
        assert count <= 12

    first_words = pieces[0][0].split()
    second_words = pieces[1][0].split()
    assert first_words[-3:] == second_words[:3]


def test_split_text_snaps_to_word_boundary_with_subwords():
    tok = FakeTokenizer(split_hyphens=True)
    text = "alpha beta-gamma-delta epsilon zeta eta theta"
    # Note: 'beta-gamma-delta' splits into 3 tokens; snapping avoids cutting mid-word.
    pieces = split_text_by_tokens(
        text, tok, max_tokens=6, overlap_tokens=1, special_tokens_overhead=2
    )
    assert all(count <= 6 for _, count in pieces)
    assert all(piece in text for piece, _ in pieces)
    assert pieces[0][0] == "alpha"


def test_chunk_label_never_joins_sections_and_keeps_metadata():
    tok = FakeTokenizer()
    record = _label(
        "lbl-1",
        raw_file_path="data/raw/x/page_0001.json",
        sections={
            "boxed_warning": ["Boxed text one two."],
            "warnings": [],
            "indications_and_usage": ["Use text A.", "Use text B."],
        },
    )
    chunks = chunk_label(
        record,
        drug_name="METFORMIN",
        source_url="https://api.fda.gov/drug/label.json?search=test",
        tokenizer=tok,
        max_tokens=12,
        overlap_tokens=2,
        special_tokens_overhead=2,
    )
    assert len(chunks) == 3
    assert [c.chunk_id for c in chunks] == [
        "lbl-1:boxed_warning:0000",
        "lbl-1:indications_and_usage:0000",
        "lbl-1:indications_and_usage:0001",
    ]
    assert [c.section for c in chunks] == [
        "boxed_warning",
        "indications_and_usage",
        "indications_and_usage",
    ]
    assert all(c.drug == "METFORMIN" for c in chunks)
    assert all(c.brand == "BrandX" for c in chunks)
    assert all(c.label_id == "lbl-1" for c in chunks)
    assert all(c.set_id == "set-lbl-1" for c in chunks)
    assert all(c.effective_time == "20260101" for c in chunks)
    assert all(
        c.source_url == "https://api.fda.gov/drug/label.json?search=test"
        for c in chunks
    )


def test_chunk_corpus_isolates_labels_and_writes_jsonl(tmp_path: Path):
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    raw_page = raw_dir / "page_0001.json"
    raw_page.write_text("{}", encoding="utf-8")
    (raw_dir / "page_0001.meta.json").write_text(
        json.dumps({"request_url": "https://api.fda.gov/drug/label.json?search=ok"}),
        encoding="utf-8",
    )

    corpus_path = tmp_path / "corpus.jsonl"
    chunks_path = tmp_path / "chunks.jsonl"
    labels = [
        _label(
            "l1",
            raw_file_path=str(raw_page),
            brand="DrugA",
            substances=["ACARBOSE"],
            sections={"indications_and_usage": ["Label one text."]},
        ),
        _label(
            "l2",
            raw_file_path=str(raw_page),
            brand="DrugB",
            substances=["MIGLITOL"],
            sections={"indications_and_usage": ["Label two text."]},
        ),
    ]
    corpus_path.write_text(
        "\n".join(lbl.model_dump_json() for lbl in labels) + "\n", encoding="utf-8"
    )

    cfg = ChunkConfig(
        data_config_path="configs/data.yaml",
        input_path=str(corpus_path),
        output_path=str(chunks_path),
        tokenizer_name="BAAI/bge-small-en-v1.5",
        tokenizer_cache_dir=str(tmp_path / "cache"),
        model_max_tokens=512,
        max_tokens=20,
        overlap_tokens=4,
        special_tokens_overhead=2,
    )
    chunks, summary = chunk_corpus(
        cfg,
        tokenizer=FakeTokenizer(),
        salt_suffixes=("HYDROCHLORIDE",),
        inactive_ingredients=("WATER",),
    )

    assert summary.labels_read == 2
    assert summary.chunk_count == 2
    assert summary.chunks_per_section == {"indications_and_usage": 2}
    assert chunks[0].drug == "ACARBOSE"
    assert chunks[1].drug == "MIGLITOL"
    assert "Label two" not in chunks[0].text
    assert "Label one" not in chunks[1].text

    lines = chunks_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    loaded = [ChunkRecord.model_validate_json(line) for line in lines]
    assert [c.chunk_id for c in loaded] == [
        "l1:indications_and_usage:0000",
        "l2:indications_and_usage:0000",
    ]
    assert loaded[0].source_url == "https://api.fda.gov/drug/label.json?search=ok"


def test_strip_repeated_child_spans_ignores_whitespace_and_keeps_unique_text():
    parent = (
        "8 USE IN SPECIFIC POPULATIONS\n"
        "8.1  Pregnancy\tRisk summary text.\n"
        "8.2 Lactation Unique lactation guidance.\n"
        "8.4 Pediatric Use Not established."
    )
    children = [
        "8.1 Pregnancy Risk summary text.",
        "8.4 Pediatric Use   Not   established.",
    ]
    kept = strip_repeated_child_spans(parent, children)
    assert kept == [
        "8 USE IN SPECIFIC POPULATIONS",
        "8.2 Lactation Unique lactation guidance.",
    ]


def test_strip_repeated_child_spans_does_not_match_partial_words():
    parent = "prefix alphabeta suffix"
    assert strip_repeated_child_spans(parent, ["alpha"]) == [parent]


def test_chunk_label_dedupes_nested_sections_without_losing_text():
    tok = FakeTokenizer()
    record = _label(
        "nested-1",
        raw_file_path="data/raw/x/page_0001.json",
        sections={
            "use_in_specific_populations": [
                "8.1 Pregnancy Header. Risk details. 8.2 Lactation Unique."
            ],
            "pregnancy": ["8.1 Pregnancy Header. Risk details."],
            "risks": ["Risk details."],
        },
    )
    dedupe = {
        "use_in_specific_populations": ("pregnancy", "risks"),
        "pregnancy": ("risks",),
    }
    chunks = chunk_label(
        record,
        drug_name="TEST",
        source_url="https://api.fda.gov/drug/label.json",
        tokenizer=tok,
        max_tokens=50,
        overlap_tokens=5,
        section_dedupe_children=dedupe,
    )
    by_section = {c.section: c.text for c in chunks}
    assert by_section["risks"] == "Risk details."
    assert by_section["pregnancy"] == "8.1 Pregnancy Header."
    assert by_section["use_in_specific_populations"] == "8.2 Lactation Unique."


def test_repo_chunk_config_includes_section_dedupe_rules():
    cfg = load_chunk_config(Path("configs/index.yaml"))
    assert cfg.section_dedupe_children is not None
    assert "pregnancy" in cfg.section_dedupe_children["use_in_specific_populations"]
    assert "general_precautions" in cfg.section_dedupe_children["precautions"]


def test_split_text_by_tokens_covers_every_non_ws_char_with_zero_overlap_and_gaps():
    class _SkippingTokenizer:
        """Tokenizer that drops '~' characters from token offsets."""

        def encode(self, text: str, add_special_tokens: bool = True) -> _FakeEncoding:
            ids: list[int] = []
            offsets: list[tuple[int, int]] = []
            for match in re.finditer(r"[^\s~]+", text):
                ids.append(hash(match.group(0)) & 0xFFFF)
                offsets.append((match.start(), match.end()))
            if add_special_tokens:
                return _FakeEncoding(
                    ids=[101, *ids, 102], offsets=[(0, 0), *offsets, (0, 0)]
                )
            return _FakeEncoding(ids=ids, offsets=offsets)

    text = "~ alpha beta ~ gamma delta ~ epsilon ~"
    pieces = split_text_by_tokens(
        text,
        _SkippingTokenizer(),
        max_tokens=4,
        overlap_tokens=0,
        special_tokens_overhead=2,
    )
    covered = [False] * len(text)
    pos = 0
    for chunk_text, _ in pieces:
        idx = text.find(chunk_text, pos)
        assert idx != -1
        for k in range(idx, idx + len(chunk_text)):
            covered[k] = True
        pos = idx + 1

    uncovered_non_ws = [
        text[i] for i, ok in enumerate(covered) if not ok and not text[i].isspace()
    ]
    assert uncovered_non_ws == []


def test_chunk_corpus_rejects_duplicate_chunk_ids(tmp_path: Path):
    corpus_path = tmp_path / "corpus.jsonl"
    chunks_path = tmp_path / "chunks.jsonl"
    raw1 = tmp_path / "raw1.json"
    raw1.with_suffix(".meta.json").write_text("{}", encoding="utf-8")

    labels = [
        _label(
            "dup-label",
            raw_file_path=str(raw1),
            sections={"indications_and_usage": ["Glycemic control indication one."]},
        ),
        _label(
            "dup-label",
            raw_file_path=str(raw1),
            sections={"indications_and_usage": ["Glycemic control indication two."]},
        ),
    ]
    corpus_path.write_text(
        "\n".join(lbl.model_dump_json() for lbl in labels) + "\n", encoding="utf-8"
    )
    cfg = ChunkConfig(
        data_config_path="configs/data.yaml",
        input_path=str(corpus_path),
        output_path=str(chunks_path),
        tokenizer_name="BAAI/bge-small-en-v1.5",
        tokenizer_cache_dir=str(tmp_path / "cache"),
        model_max_tokens=512,
        max_tokens=20,
        overlap_tokens=4,
        special_tokens_overhead=2,
    )
    with pytest.raises(ValueError, match="Duplicate chunk_id"):
        chunk_corpus(
            cfg,
            tokenizer=FakeTokenizer(),
            salt_suffixes=("HYDROCHLORIDE",),
            inactive_ingredients=("WATER",),
        )
