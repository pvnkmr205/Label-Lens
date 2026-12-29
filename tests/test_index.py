from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from labellens.index.chunk import ChunkRecord
from labellens.index.dense import (
    IndexConfig,
    build_index,
    format_passage_for_embedding,
    format_search_results,
    load_dense_index,
    load_index_config,
)

_WORD_RE = re.compile(r"\S+")


@dataclass(frozen=True)
class _FakeEncoding:
    ids: list[int]
    offsets: list[tuple[int, int]]


class FakeTokenizer:
    def encode(self, text: str, add_special_tokens: bool = True) -> _FakeEncoding:
        ids: list[int] = []
        offsets: list[tuple[int, int]] = []
        for match in _WORD_RE.finditer(text):
            ids.append(hash(match.group(0).lower()) & 0xFFFF)
            offsets.append((match.start(), match.end()))
        if add_special_tokens:
            return _FakeEncoding(
                ids=[101, *ids, 102], offsets=[(0, 0), *offsets, (0, 0)]
            )
        return _FakeEncoding(ids=ids, offsets=offsets)


class FakeEmbedder:
    """Deterministic keyword-bag embedder recording passage and query inputs."""

    VOCAB = (
        "metformin",
        "lactic",
        "acidosis",
        "januvia",
        "sitagliptin",
        "kidney",
        "jardiance",
        "infection",
        "represent",
        "searching",
    )

    def __init__(self) -> None:
        self.embedded_passages: list[str] = []
        self.embedded_queries: list[str] = []

    def _vectorize(self, text: str) -> np.ndarray:
        lower = text.lower()
        vec = np.array(
            [float(lower.count(word)) for word in self.VOCAB], dtype=np.float32
        )
        if float(np.linalg.norm(vec)) == 0.0:
            vec[0] = 1.0
        return vec

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        self.embedded_passages.extend(texts)
        return np.vstack([self._vectorize(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        self.embedded_queries.append(text)
        return self._vectorize(text)


def _index_cfg(
    chunks_path: Path,
    index_dir: Path,
    *,
    model_max_tokens: int = 512,
    heading_max_words: int = 12,
    header_format: str = "Drug: {drug} | Brand: {brand} | Section: {section}\n{text}",
) -> IndexConfig:
    return IndexConfig(
        chunks_path=str(chunks_path),
        index_dir=str(index_dir),
        index_filename="index.faiss",
        metadata_filename="chunks.jsonl",
        manifest_filename="manifest.json",
        model_name="BAAI/bge-small-en-v1.5",
        model_cache_dir=str(index_dir / "cache"),
        tokenizer_name="BAAI/bge-small-en-v1.5",
        tokenizer_cache_dir=str(index_dir / "tok"),
        model_max_tokens=model_max_tokens,
        heading_max_words=heading_max_words,
        header_format=header_format,
        batch_size=8,
        query_instruction="Represent this sentence for searching relevant passages: ",
        default_top_k=5,
    )


def _chunk(
    chunk_id: str,
    *,
    drug: str,
    brand: str,
    section: str,
    token_count: int,
    text: str,
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        drug=drug,
        brand=brand,
        section=section,
        label_id="lbl-1",
        set_id="set-1",
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=0,
        token_count=token_count,
        text=text,
    )


def test_load_repo_index_config():
    cfg = load_index_config(Path("configs/index.yaml"))
    assert cfg.model_name == "BAAI/bge-small-en-v1.5"
    assert cfg.model_max_tokens == 512
    assert cfg.heading_max_words == 12
    assert "{text}" in cfg.header_format
    assert (
        cfg.query_instruction
        == "Represent this sentence for searching relevant passages: "
    )
    assert cfg.default_top_k == 5
    assert cfg.data_manifest_path == "data/raw/openfda/20261223T083517Z/manifest.json"
    assert cfg.corpus_path == "data/processed/corpus.jsonl"


def test_build_index_skips_headings_prepends_header_and_keeps_text_unchanged(
    tmp_path: Path,
):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    rows = [
        _chunk(
            "head-1",
            drug="GLYBURIDE",
            brand="Glyburide",
            section="precautions",
            token_count=3,
            text="PRECAUTIONS",
        ),
        _chunk(
            "met-1",
            drug="METFORMIN",
            brand="Metformin Hydrochloride",
            section="boxed_warning",
            token_count=20,
            text="WARNING: LACTIC ACIDOSIS risk.",
        ),
        _chunk(
            "sit-1",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            token_count=18,
            text="JANUVIA kidney dosage guidance.",
        ),
    ]
    original_chunks_text = "\n".join(r.model_dump_json() for r in rows) + "\n"
    chunks_path.write_text(original_chunks_text, encoding="utf-8")

    cfg = _index_cfg(chunks_path, index_dir)
    embedder = FakeEmbedder()
    summary = build_index(cfg, embedder=embedder, tokenizer=FakeTokenizer())

    # Input chunks.jsonl is untouched.
    assert chunks_path.read_text(encoding="utf-8") == original_chunks_text
    assert summary.total_chunks_read == 3
    assert summary.indexed_count == 2
    assert summary.skipped_count == 1
    assert [s.chunk_id for s in summary.skipped_chunks] == ["head-1"]

    # Passages embedded with header, NO query instruction.
    assert len(embedder.embedded_passages) == 2
    assert embedder.embedded_passages[0] == format_passage_for_embedding(rows[1])
    assert embedder.embedded_passages[0].startswith(
        "Drug: METFORMIN | Brand: Metformin Hydrochloride | Section: boxed_warning\n"
    )
    assert all(
        not p.startswith(cfg.query_instruction) for p in embedder.embedded_passages
    )

    # Stored text in index metadata remains completely unchanged.
    stored = [
        ChunkRecord.model_validate_json(line)
        for line in (index_dir / "chunks.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [c.chunk_id for c in stored] == ["met-1", "sit-1"]
    assert stored[0].text == "WARNING: LACTIC ACIDOSIS risk."
    manifest = json.loads((index_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["skipped_count"] == 1


def test_build_index_rejects_passage_exceeding_model_max_tokens(tmp_path: Path):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    chunk = _chunk(
        "too-long",
        drug="METFORMIN",
        brand="Brand",
        section="boxed_warning",
        token_count=12,
        text=" ".join(["word"] * 10),
    )
    chunks_path.write_text(chunk.model_dump_json() + "\n", encoding="utf-8")
    cfg = _index_cfg(chunks_path, index_dir, model_max_tokens=15)

    with pytest.raises(ValueError, match="exceeding model_max_tokens=15"):
        build_index(cfg, embedder=FakeEmbedder(), tokenizer=FakeTokenizer())


def test_search_prepends_bge_instruction_only_to_queries_and_ranks_matches(
    tmp_path: Path,
):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    long_text = "Jardiance infection warning: " + ("x" * 240)
    rows = [
        _chunk(
            "met-1",
            drug="METFORMIN",
            brand="Metformin",
            section="boxed_warning",
            token_count=20,
            text="WARNING: LACTIC ACIDOSIS cases reported.",
        ),
        _chunk(
            "sit-1",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            token_count=20,
            text="JANUVIA kidney dosing recommendation.",
        ),
        _chunk(
            "emp-1",
            drug="EMPAGLIFLOZIN",
            brand="Jardiance",
            section="warnings_and_cautions",
            token_count=20,
            text=long_text,
        ),
    ]
    chunks_path.write_text(
        "\n".join(r.model_dump_json() for r in rows) + "\n", encoding="utf-8"
    )

    cfg = _index_cfg(chunks_path, index_dir)
    embedder = FakeEmbedder()
    build_index(cfg, embedder=embedder, tokenizer=FakeTokenizer())

    dense = load_dense_index(cfg, embedder=embedder)
    results = dense.search("What infections does Jardiance warn about?", top_k=2)

    assert len(results) == 2
    assert results[0].chunk.chunk_id == "emp-1"
    assert results[0].rank == 1
    expected_query = (
        "Represent this sentence for searching relevant passages: "
        "What infections does Jardiance warn about?"
    )
    assert embedder.embedded_queries == [expected_query]

    formatted = format_search_results(results, preview_chars=200)
    assert "drug=EMPAGLIFLOZIN" in formatted
    assert "section=warnings_and_cautions" in formatted
    assert "score=" in formatted
    assert ("x" * 240) not in formatted


def test_build_and_load_index_verify_manifest_hash_model_and_header(tmp_path: Path):
    from dataclasses import replace

    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    rows = [
        _chunk(
            "met-1",
            drug="METFORMIN",
            brand="Metformin",
            section="boxed_warning",
            token_count=15,
            text="WARNING: LACTIC ACIDOSIS risk in patients.",
        )
    ]
    chunks_path.write_text(rows[0].model_dump_json() + "\n", encoding="utf-8")

    cfg = _index_cfg(chunks_path, index_dir)
    embedder = FakeEmbedder()
    build_index(cfg, embedder=embedder, tokenizer=FakeTokenizer())

    manifest = json.loads((index_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "chunks_sha256" in manifest and len(manifest["chunks_sha256"]) == 64
    assert manifest["model_name"] == cfg.model_name
    assert manifest["header_format"] == cfg.header_format

    # Mismatched model name
    with pytest.raises(ValueError, match="model"):
        load_dense_index(replace(cfg, model_name="other/embedder"), embedder=embedder)

    # Mismatched header format
    with pytest.raises(ValueError, match="header"):
        load_dense_index(
            replace(cfg, header_format="Drug={drug} | {text}"), embedder=embedder
        )

    # Modified chunks.jsonl (hash mismatch)
    chunks_path.write_text(
        rows[0].model_copy(update={"text": "Modified text."}).model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="chunks"):
        load_dense_index(cfg, embedder=embedder)


def test_build_index_skips_only_headings_never_short_sentences(tmp_path: Path):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    rows = [
        _chunk(
            "h-1",
            drug="GLYBURIDE",
            brand="Glyburide",
            section="precautions",
            token_count=3,
            text="PRECAUTIONS",
        ),
        _chunk(
            "h-2",
            drug="METFORMIN",
            brand="Metformin",
            section="pregnancy",
            token_count=5,
            text="8.1 Pregnancy",
        ),
        _chunk(
            "h-3",
            drug="SITAGLIPTIN",
            brand="Januvia",
            section="use_in_specific_populations",
            token_count=7,
            text="8 USE IN SPECIFIC POPULATIONS",
        ),
        _chunk(
            "s-1",
            drug="METFORMIN",
            brand="Metformin",
            section="contraindications",
            token_count=6,
            text="Avoid use in severe renal disease.",
        ),
        _chunk(
            "s-2",
            drug="SITAGLIPTIN",
            brand="Januvia",
            section="dosage_and_administration",
            token_count=6,
            text="Take once daily with meals.",
        ),
    ]
    chunks_path.write_text(
        "\n".join(r.model_dump_json() for r in rows) + "\n", encoding="utf-8"
    )
    cfg = _index_cfg(chunks_path, index_dir)
    embedder = FakeEmbedder()
    summary = build_index(cfg, embedder=embedder, tokenizer=FakeTokenizer())

    assert [s.chunk_id for s in summary.skipped_chunks] == ["h-1", "h-2", "h-3"]
    assert summary.indexed_count == 2


def test_build_and_load_index_reject_duplicate_chunk_ids(tmp_path: Path):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    c1 = _chunk(
        "dup-id",
        drug="METFORMIN",
        brand="Metformin",
        section="boxed_warning",
        token_count=12,
        text="Lactic acidosis warning sentence one.",
    )
    c2 = _chunk(
        "dup-id",
        drug="METFORMIN",
        brand="Metformin",
        section="warnings",
        token_count=12,
        text="Lactic acidosis warning sentence two.",
    )
    chunks_path.write_text(
        c1.model_dump_json() + "\n" + c2.model_dump_json() + "\n", encoding="utf-8"
    )
    cfg = _index_cfg(chunks_path, index_dir)
    with pytest.raises(ValueError, match="Duplicate chunk_id"):
        build_index(cfg, embedder=FakeEmbedder(), tokenizer=FakeTokenizer())

    # Also reject duplicates if index metadata file was tampered with
    chunks_path.write_text(c1.model_dump_json() + "\n", encoding="utf-8")
    embedder = FakeEmbedder()
    build_index(cfg, embedder=embedder, tokenizer=FakeTokenizer())
    stored_path = index_dir / cfg.metadata_filename
    stored_path.write_text(
        c1.model_dump_json() + "\n" + c2.model_dump_json() + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Duplicate chunk_id"):
        load_dense_index(cfg, embedder=embedder)


def test_index_hash_binding_checks_all_files_and_bm25_shares_verified_chunks(
    tmp_path: Path,
):
    from dataclasses import replace

    from labellens.index.bm25 import BM25Config, load_bm25_index
    from labellens.index.hybrid import HybridConfig, load_hybrid_index

    chunks_path = tmp_path / "chunks.jsonl"
    data_manifest_path = tmp_path / "data_manifest.json"
    index_dir = tmp_path / "faiss"

    data_manifest_path.write_text('{"run_id": "20261223T083517Z"}\n', encoding="utf-8")
    row1 = _chunk(
        "met-1",
        drug="METFORMIN",
        brand="Metformin",
        section="boxed_warning",
        token_count=15,
        text="WARNING: LACTIC ACIDOSIS risk in renal impairment.",
    )
    row2 = _chunk(
        "sit-1",
        drug="SITAGLIPTIN",
        brand="Januvia",
        section="dosage_and_administration",
        token_count=14,
        text="Recommended dose is 100 mg once daily.",
    )
    chunks_path.write_text(
        row1.model_dump_json() + "\n" + row2.model_dump_json() + "\n",
        encoding="utf-8",
    )

    corpus_path = tmp_path / "corpus.jsonl"
    corpus_path.write_text('{"id": "lbl-1"}\n', encoding="utf-8")

    cfg = replace(
        _index_cfg(chunks_path, index_dir),
        data_manifest_path=str(data_manifest_path),
        corpus_path=str(corpus_path),
    )
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)
    hybrid_cfg = HybridConfig(
        rrf_k=60, dense_weight=1.0, bm25_weight=1.0, candidate_k=10
    )
    embedder = FakeEmbedder()
    summary = build_index(cfg, embedder=embedder, tokenizer=FakeTokenizer())

    assert len(summary.chunks_sha256) == 64
    assert (
        summary.data_manifest_sha256 is not None
        and len(summary.data_manifest_sha256) == 64
    )
    assert summary.corpus_sha256 is not None and len(summary.corpus_sha256) == 64
    assert len(summary.index_sha256) == 64
    assert len(summary.metadata_sha256) == 64
    assert summary.indexed_count == 2

    # 1. Matching hashes: dense, BM25, and hybrid load cleanly; BM25 shares verified chunks
    dense = load_dense_index(cfg, embedder=embedder)
    bm25 = load_bm25_index(cfg, bm25_cfg)
    hybrid = load_hybrid_index(cfg, bm25_cfg, hybrid_cfg, embedder=embedder)
    assert dense.chunk_ids == ("met-1", "sit-1")
    assert bm25.chunks == dense.chunks
    assert hybrid.chunks == dense.chunks
    assert hybrid._bm25.chunks == hybrid._dense.chunks

    manifest_path = index_dir / cfg.manifest_filename
    original_manifest = manifest_path.read_text(encoding="utf-8")
    original_chunks = chunks_path.read_text(encoding="utf-8")
    original_dm = data_manifest_path.read_text(encoding="utf-8")
    original_corpus = corpus_path.read_text(encoding="utf-8")
    original_index_bytes = (index_dir / cfg.index_filename).read_bytes()
    original_metadata = (index_dir / cfg.metadata_filename).read_text(encoding="utf-8")

    # 2. Changed model name
    with pytest.raises(ValueError, match="make index"):
        load_dense_index(replace(cfg, model_name="other/model"), embedder=embedder)

    # 3. Changed source chunks file
    chunks_path.write_text(
        row1.model_copy(update={"text": "Changed source text."}).model_dump_json()
        + "\n"
        + row2.model_dump_json()
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="make index"):
        load_dense_index(cfg, embedder=embedder)
    chunks_path.write_text(original_chunks, encoding="utf-8")

    # 4. Changed raw data manifest
    data_manifest_path.write_text('{"run_id": "different"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="make index"):
        load_dense_index(cfg, embedder=embedder)
    data_manifest_path.write_text(original_dm, encoding="utf-8")

    # 4b. Changed corpus source file
    corpus_path.write_text('{"id": "lbl-changed"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="corpus_sha256.*make index"):
        load_dense_index(cfg, embedder=embedder)
    corpus_path.write_text(original_corpus, encoding="utf-8")

    # 5. Changed index.faiss bytes
    (index_dir / cfg.index_filename).write_bytes(
        original_index_bytes[:-1] + bytes([original_index_bytes[-1] ^ 0xFF])
    )
    with pytest.raises(ValueError, match="index_sha256.*make index"):
        load_dense_index(cfg, embedder=embedder)
    with pytest.raises(ValueError, match="index_sha256.*make index"):
        load_bm25_index(cfg, bm25_cfg)
    (index_dir / cfg.index_filename).write_bytes(original_index_bytes)

    # 6. Changed index metadata file (same count and unique IDs, different contents)
    (index_dir / cfg.metadata_filename).write_text(
        row2.model_dump_json() + "\n" + row1.model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="metadata_sha256.*make index"):
        load_dense_index(cfg, embedder=embedder)
    (index_dir / cfg.metadata_filename).write_text(original_metadata, encoding="utf-8")

    # 7. Missing hash records (one at a time)
    for field in (
        "chunks_sha256",
        "data_manifest_sha256",
        "corpus_sha256",
        "index_sha256",
        "metadata_sha256",
        "indexed_count",
    ):
        tampered = json.loads(original_manifest)
        del tampered[field]
        manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
        with pytest.raises(ValueError, match="make index"):
            load_dense_index(cfg, embedder=embedder)
        manifest_path.write_text(original_manifest, encoding="utf-8")

    # 8. Missing manifest file itself
    manifest_path.unlink()
    with pytest.raises(ValueError, match="make index"):
        load_dense_index(cfg, embedder=embedder)
