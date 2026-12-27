from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from labellens.index import search as search_cli
from labellens.index.bm25 import BM25Config, build_bm25_index, load_bm25_index
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import IndexConfig, SearchResult, build_index
from labellens.index.hybrid import (
    HybridConfig,
    HybridIndex,
    load_hybrid_config,
    load_hybrid_index,
    reciprocal_rank_fusion,
)


class _DummyTokenizer:
    def encode(self, text: str, add_special_tokens: bool = True):
        words = text.split()
        ids = list(range(len(words) + (2 if add_special_tokens else 0)))
        return type("Enc", (), {"ids": ids, "offsets": []})()


class _KeywordEmbedder:
    def _vec(self, text: str) -> np.ndarray:
        low = text.lower()
        return np.array(
            [
                float("metformin" in low or "lactic" in low),
                float("januvia" in low or "kidney" in low),
                float("jardiance" in low or "infection" in low),
                0.1,
            ],
            dtype=np.float32,
        )

    def embed_passages(self, texts):
        return np.vstack([self._vec(t) for t in texts])

    def embed_query(self, text):
        return self._vec(text)


def _chunk(
    chunk_id: str, *, drug: str, brand: str, section: str, text: str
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
        token_count=20,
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


def test_load_repo_hybrid_config():
    cfg = load_hybrid_config(Path("configs/index.yaml"))
    assert cfg.rrf_k == 60
    assert cfg.dense_weight == 1.0
    assert cfg.bm25_weight == 1.0
    assert cfg.candidate_k == 50


def test_reciprocal_rank_fusion_merges_and_scores_deterministically():
    c1 = _chunk("c1", drug="D1", brand="B1", section="s", text="one")
    c2 = _chunk("c2", drug="D2", brand="B2", section="s", text="two")
    c3 = _chunk("c3", drug="D3", brand="B3", section="s", text="three")

    dense = [
        SearchResult(rank=1, score=0.9, chunk=c1),
        SearchResult(rank=2, score=0.8, chunk=c2),
    ]
    bm25 = [
        SearchResult(rank=1, score=15.0, chunk=c2),
        SearchResult(rank=2, score=10.0, chunk=c3),
    ]
    fused = reciprocal_rank_fusion(
        dense, bm25, top_k=3, rrf_k=60, dense_weight=1.0, bm25_weight=1.0
    )
    assert [r.chunk.chunk_id for r in fused] == ["c2", "c1", "c3"]
    assert fused[0].rank == 1
    assert fused[0].score == pytest.approx((1.0 / 62.0) + (1.0 / 61.0))
    assert fused[1].score == pytest.approx(1.0 / 61.0)
    assert fused[2].score == pytest.approx(1.0 / 62.0)


def test_hybrid_index_rejects_mismatched_chunk_ids():
    cfg = _index_cfg(Path("u.jsonl"), Path("u"))
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)
    hybrid_cfg = HybridConfig(
        rrf_k=60, dense_weight=1.0, bm25_weight=1.0, candidate_k=10
    )

    c1 = _chunk("c1", drug="D1", brand="B1", section="s", text="alpha")
    c2 = _chunk("c2", drug="D2", brand="B2", section="s", text="beta")

    class _FakeDense:
        chunk_ids = ("c1",)

        def search(self, question: str, *, top_k: int | None = None):
            return []

    bm25 = build_bm25_index([c1, c2], cfg, bm25_cfg)
    with pytest.raises(ValueError, match="identical ordered chunk IDs"):
        HybridIndex(
            dense_index=_FakeDense(),
            bm25_index=bm25,
            index_config=cfg,
            hybrid_config=hybrid_cfg,
        )


def test_load_hybrid_index_reuses_stale_checks_and_runs_search_cli(
    tmp_path: Path, monkeypatch, capsys
):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    rows = [
        _chunk(
            "met-1",
            drug="METFORMIN",
            brand="Metformin",
            section="boxed_warning",
            text="WARNING: LACTIC ACIDOSIS cases reported.",
        ),
        _chunk(
            "sit-1",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            text="JANUVIA 50 mg dose in moderate kidney impairment.",
        ),
        _chunk(
            "emp-1",
            drug="EMPAGLIFLOZIN",
            brand="Jardiance",
            section="warnings_and_cautions",
            text="Serious urinary tract and genital mycotic infections.",
        ),
    ]
    chunks_path.write_text(
        "\n".join(r.model_dump_json() for r in rows) + "\n", encoding="utf-8"
    )
    cfg = _index_cfg(chunks_path, index_dir)
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)
    hybrid_cfg = HybridConfig(
        rrf_k=60, dense_weight=1.0, bm25_weight=1.0, candidate_k=10
    )
    embedder = _KeywordEmbedder()

    build_index(cfg, embedder=embedder, tokenizer=_DummyTokenizer())

    with pytest.raises(ValueError, match="model"):
        load_hybrid_index(
            replace(cfg, model_name="other/model"),
            bm25_cfg,
            hybrid_cfg,
            embedder=embedder,
        )

    hybrid = load_hybrid_index(cfg, bm25_cfg, hybrid_cfg, embedder=embedder)
    assert hybrid.chunk_ids == ("met-1", "sit-1", "emp-1")
    results = hybrid.search("What is the Januvia dose in kidney impairment?", top_k=2)
    assert results[0].chunk.chunk_id == "sit-1"

    # CLI dispatch across dense, bm25, and hybrid without network
    yaml_path = tmp_path / "index.yaml"
    yaml_path.write_text(
        f"""index:
  chunks_path: "{chunks_path.as_posix()}"
  index_dir: "{index_dir.as_posix()}"
  index_filename: "index.faiss"
  metadata_filename: "chunks.jsonl"
  manifest_filename: "manifest.json"
  model_name: "BAAI/bge-small-en-v1.5"
  model_cache_dir: "{(index_dir / "cache").as_posix()}"
  tokenizer_name: "BAAI/bge-small-en-v1.5"
  tokenizer_cache_dir: "{(index_dir / "tok").as_posix()}"
  model_max_tokens: 512
  heading_max_words: 12
  header_format: "Drug: {{drug}} | Brand: {{brand}} | Section: {{section}}\\n{{text}}"
  batch_size: 8
  query_instruction: "Represent this sentence for searching relevant passages: "
  default_top_k: 5

bm25:
  k1: 1.5
  b: 0.75
  epsilon: 0.25

hybrid:
  rrf_k: 60
  dense_weight: 1.0
  bm25_weight: 1.0
  candidate_k: 10
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(search_cli, "load_dense_index", lambda c: hybrid._dense)
    monkeypatch.setattr(
        search_cli, "load_bm25_index", lambda c, b: load_bm25_index(c, b)
    )
    monkeypatch.setattr(search_cli, "load_hybrid_index", lambda c, b, h: hybrid)

    for method in ("dense", "bm25", "hybrid"):
        rc = search_cli.main(
            ["--config", str(yaml_path), "--method", method, "--question", "Januvia"]
        )
        assert rc == 0
        out = capsys.readouterr().out
        assert f"Method: {method}" in out
        assert "drug=SITAGLIPTIN" in out
