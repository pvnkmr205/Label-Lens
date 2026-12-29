from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from labellens.index.bm25 import (
    BM25Config,
    build_bm25_index,
    load_bm25_config,
    load_bm25_index,
    tokenize_for_bm25,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import IndexConfig, build_index, load_dense_index


class _DummyTokenizer:
    def encode(self, text: str, add_special_tokens: bool = True):
        words = text.split()
        ids = list(range(len(words) + (2 if add_special_tokens else 0)))
        return type("Enc", (), {"ids": ids, "offsets": []})()


class _DummyEmbedder:
    def embed_passages(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32)

    def embed_query(self, text):
        return np.ones(4, dtype=np.float32)


def _chunk(
    chunk_id: str,
    *,
    drug: str,
    brand: str,
    section: str,
    text: str,
    token_count: int = 20,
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


def _index_cfg(chunks_path: Path, index_dir: Path) -> IndexConfig:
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
        model_max_tokens=512,
        heading_max_words=12,
        header_format="Drug: {drug} | Brand: {brand} | Section: {section}\n{text}",
        batch_size=8,
        query_instruction="Represent this sentence for searching relevant passages: ",
        default_top_k=5,
    )


def test_load_repo_bm25_config():
    cfg = load_bm25_config(Path("configs/index.yaml"))
    assert cfg.k1 == 1.5
    assert cfg.b == 0.75
    assert cfg.epsilon == 0.25


def test_tokenize_for_bm25_preserves_drug_names_and_doses():
    tokens = tokenize_for_bm25(
        "Drug: GLYBURIDE + METFORMIN | Brand: Humulin R U-500 | "
        "Section: dosage_and_administration\n"
        "DPP-4, GLP-1, SGLT-2, and GIP/GLP-1 agonists: take 2.5 mg/1000 mg, "
        "12.5mg, or 50/1000 daily (eGFR < 30 mL/min/1.73 m2) with glyburide-metformin."
    )
    assert "dpp-4" in tokens
    assert "glp-1" in tokens
    assert "sglt-2" in tokens
    assert "gip/glp-1" in tokens
    assert "glyburide-metformin" in tokens
    assert "u-500" in tokens
    assert "2.5" in tokens
    assert "12.5mg" in tokens
    assert "50/1000" in tokens
    assert "ml/min/1.73" in tokens
    assert "dosage" in tokens and "administration" in tokens


def test_bm25_indexes_same_header_and_matches_small_corpus_and_empty_hits():
    cfg = _index_cfg(Path("unused.jsonl"), Path("unused"))
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)
    rows = [
        _chunk(
            "met-1",
            drug="METFORMIN",
            brand="Metformin Hydrochloride",
            section="boxed_warning",
            text="WARNING: LACTIC ACIDOSIS risk.",
        ),
        _chunk(
            "sit-1",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            text="Recommended dose is 50 mg or 25 mg in kidney impairment.",
        ),
    ]
    bm25 = build_bm25_index(rows, cfg, bm25_cfg)

    # Query matching only the header section/brand should still hit sit-1 cleanly
    header_hits = bm25.search("JANUVIA dosage", top_k=5)
    assert header_hits
    assert header_hits[0].chunk.chunk_id == "sit-1"
    assert header_hits[0].rank == 1

    # Query matching both chunks even when df == N/2 still returns results
    shared_hits = bm25.search("drug", top_k=5)
    assert len(shared_hits) == 2

    # Unmatched query returns no results
    assert bm25.search("zituvio nonexistent", top_k=5) == []


def test_load_bm25_index_matches_faiss_ids_and_reuses_stale_and_duplicate_checks(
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
            brand="Metformin",
            section="boxed_warning",
            text="WARNING: LACTIC ACIDOSIS cases reported.",
        ),
        _chunk(
            "emp-1",
            drug="EMPAGLIFLOZIN",
            brand="Jardiance",
            section="warnings_and_cautions",
            text="Genitourinary infections and urosepsis warning.",
        ),
    ]
    chunks_path.write_text(
        "\n".join(r.model_dump_json() for r in rows) + "\n", encoding="utf-8"
    )
    cfg = _index_cfg(chunks_path, index_dir)
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)

    build_index(cfg, embedder=_DummyEmbedder(), tokenizer=_DummyTokenizer())
    dense = load_dense_index(cfg, embedder=_DummyEmbedder())
    bm25 = load_bm25_index(cfg, bm25_cfg)

    # Exact same chunk IDs as FAISS (heading head-1 excluded)
    assert bm25.chunk_ids == dense.chunk_ids == ("met-1", "emp-1")

    # Stale checks: model mismatch, header_format mismatch, chunks.jsonl hash mismatch
    with pytest.raises(ValueError, match="model"):
        load_bm25_index(replace(cfg, model_name="other/model"), bm25_cfg)
    with pytest.raises(ValueError, match="header"):
        load_bm25_index(replace(cfg, header_format="{drug}\n{text}"), bm25_cfg)

    saved_chunks = chunks_path.read_text(encoding="utf-8")
    chunks_path.write_text(
        rows[1].model_copy(update={"text": "Changed text."}).model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="chunks"):
        load_bm25_index(cfg, bm25_cfg)

    # Restore valid chunks.jsonl, inject duplicate chunk_id into index metadata
    chunks_path.write_text(saved_chunks, encoding="utf-8")
    dup_chunk = rows[1].model_copy(update={"text": "Duplicate row."})
    (index_dir / cfg.metadata_filename).write_text(
        rows[1].model_dump_json() + "\n" + dup_chunk.model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate chunk_id"):
        load_bm25_index(cfg, bm25_cfg)

    # Direct build_bm25_index also rejects duplicate chunk IDs
    with pytest.raises(ValueError, match="Duplicate chunk_id"):
        build_bm25_index([rows[1], dup_chunk], cfg, bm25_cfg)


def test_tokenize_for_bm25_preserves_and_normalizes_comparison_signs():
    assert tokenize_for_bm25("<30") == ["<", "30"]
    assert tokenize_for_bm25("< 30") == ["<", "30"]
    assert tokenize_for_bm25("eGFR <30 mL/min") == tokenize_for_bm25("eGFR < 30 mL/min")

    assert tokenize_for_bm25(">5") == [">", "5"]
    assert tokenize_for_bm25("> 5") == [">", "5"]

    assert tokenize_for_bm25("<=45") == ["<=", "45"]
    assert tokenize_for_bm25("<= 45") == ["<=", "45"]
    assert tokenize_for_bm25("≤45") == ["<=", "45"]
    assert tokenize_for_bm25("≤ 45") == ["<=", "45"]

    assert tokenize_for_bm25(">=30") == [">=", "30"]
    assert tokenize_for_bm25(">= 30") == [">=", "30"]
    assert tokenize_for_bm25("≥30") == [">=", "30"]
    assert tokenize_for_bm25("≥ 30") == [">=", "30"]

    assert tokenize_for_bm25("eGFR ≥30 to <45") == [
        "egfr",
        ">=",
        "30",
        "to",
        "<",
        "45",
    ]


def test_bm25_search_matches_normalized_comparison_operators():
    cfg = _index_cfg(Path("unused.jsonl"), Path("unused"))
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)
    rows = [
        _chunk(
            "lt-30",
            drug="EMPAGLIFLOZIN",
            brand="Jardiance",
            section="indications_and_usage",
            text="Not recommended when eGFR <30 mL/min.",
        ),
        _chunk(
            "ge-30",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            text="Use 50 mg when eGFR ≥ 30 and ≤ 45 mL/min.",
        ),
        _chunk(
            "other-1",
            drug="METFORMIN",
            brand="Metformin",
            section="warnings",
            text="Lactic acidosis risk increases with hepatic impairment.",
        ),
        _chunk(
            "other-2",
            drug="PIOGLITAZONE",
            brand="Actos",
            section="boxed_warning",
            text="Thiazolidinediones may cause or exacerbate congestive heart failure.",
        ),
    ]
    bm25 = build_bm25_index(rows, cfg, bm25_cfg)

    hits_lt_spaced = bm25.search("< 30", top_k=5)
    hits_lt_compact = bm25.search("<30", top_k=5)
    assert [h.chunk.chunk_id for h in hits_lt_spaced] == [
        h.chunk.chunk_id for h in hits_lt_compact
    ]
    assert hits_lt_spaced[0].chunk.chunk_id == "lt-30"
    assert [h.score for h in hits_lt_spaced] == pytest.approx(
        [h.score for h in hits_lt_compact]
    )

    hits_ge = bm25.search("eGFR >=30 <=45", top_k=5)
    assert hits_ge and hits_ge[0].chunk.chunk_id == "ge-30"

    # ">" only appears in neither doc -> empty hits cleanly (not matched by ">=")
    assert bm25.search("> 999", top_k=5) == []
