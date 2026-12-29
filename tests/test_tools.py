from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from labellens.index.bm25 import BM25Config, build_bm25_index
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import IndexConfig, build_index, load_dense_index
from labellens.index.hybrid import HybridConfig, HybridIndex
from labellens.tools import (
    DrugEntry,
    LabelToolkit,
    ListDrugsResult,
    SearchLabelsResult,
    SectionResult,
    ToolsConfig,
    get_section,
    list_drugs,
    load_tools_config,
    search_labels,
)


class _DummyTokenizer:
    def encode(self, text: str, add_special_tokens: bool = True):
        words = text.split()
        ids = list(range(len(words) + (2 if add_special_tokens else 0)))
        return type("Enc", (), {"ids": ids, "offsets": []})()


class _FakeEmbedder:
    def _vec(self, text: str) -> np.ndarray:
        low = text.lower()
        return np.array(
            [
                float(low.count("janumet")),
                float(low.count("renal")),
                float(low.count("warning")),
                float(low.count("lantus")),
                0.1,
            ],
            dtype=np.float32,
        )

    def embed_passages(self, texts):
        return np.vstack([self._vec(t) for t in texts])

    def embed_query(self, text):
        return self._vec(text)


def _chunk(
    chunk_id: str,
    *,
    label_id: str,
    drug: str,
    brand: str,
    section: str,
    chunk_index: int,
    text: str,
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        drug=drug,
        brand=brand,
        section=section,
        label_id=label_id,
        set_id=f"set-{label_id}",
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=chunk_index,
        token_count=20,
        text=text,
    )


def _build_offline_toolkit(tmp_path: Path) -> LabelToolkit:
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"

    # Put 6 high-scoring JANUMET chunks + 5 METFORMIN chunks + 2 INSULIN GLARGINE chunks.
    # Intentionally write METFORMIN boxed_warning out of order to test chunk_index sorting.
    rows: list[ChunkRecord] = []
    for i in range(6):
        rows.append(
            _chunk(
                f"lbl-janumet:warnings_and_cautions:{i:04d}",
                label_id="lbl-janumet",
                drug="METFORMIN + SITAGLIPTIN",
                brand="JANUMET",
                section="warnings_and_cautions",
                chunk_index=i,
                text=f"JANUMET renal warning janumet renal warning details {i}.",
            )
        )
    for i in range(5):
        rows.append(
            _chunk(
                f"lbl-met:warnings_and_cautions:{4 - i:04d}",
                label_id="lbl-met",
                drug="METFORMIN",
                brand="Metformin Hydrochloride",
                section="warnings_and_cautions",
                chunk_index=4 - i,
                text=f"Metformin warning text chunk number {4 - i}.",
            )
        )
    rows.extend(
        [
            _chunk(
                "lbl-glargine:dosage_and_administration:0000",
                label_id="lbl-glargine",
                drug="INSULIN GLARGINE",
                brand="Lantus Solostar; Lantus",
                section="dosage_and_administration",
                chunk_index=0,
                text="Lantus once daily injection instructions.",
            ),
            _chunk(
                "lbl-glargine:dosage_and_administration:0001",
                label_id="lbl-glargine",
                drug="INSULIN GLARGINE",
                brand="Lantus Solostar; Lantus",
                section="dosage_and_administration",
                chunk_index=1,
                text="Lantus pen needle safety instructions.",
            ),
        ]
    )
    chunks_path.write_text(
        "\n".join(r.model_dump_json() for r in rows) + "\n", encoding="utf-8"
    )

    idx_cfg = IndexConfig(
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
    bm25_cfg = BM25Config(k1=1.5, b=0.75, epsilon=0.25)
    hybrid_cfg = HybridConfig(
        rrf_k=60, dense_weight=1.0, bm25_weight=1.0, candidate_k=5
    )

    embedder = _FakeEmbedder()
    build_index(idx_cfg, embedder=embedder, tokenizer=_DummyTokenizer())
    dense = load_dense_index(idx_cfg, embedder=embedder)
    bm25 = build_bm25_index(rows, idx_cfg, bm25_cfg)
    hybrid = HybridIndex(
        dense_index=dense,
        bm25_index=bm25,
        index_config=idx_cfg,
        hybrid_config=hybrid_cfg,
    )

    entries = [
        DrugEntry(
            generic_name="METFORMIN",
            brand_name="Metformin Hydrochloride",
            brand_names=["Metformin Hydrochloride"],
            label_id="lbl-met",
        ),
        DrugEntry(
            generic_name="METFORMIN + SITAGLIPTIN",
            brand_name="JANUMET",
            brand_names=["JANUMET"],
            label_id="lbl-janumet",
        ),
        DrugEntry(
            generic_name="INSULIN GLARGINE",
            brand_name="Lantus Solostar; Lantus",
            brand_names=["Lantus Solostar", "Lantus"],
            label_id="lbl-glargine",
        ),
    ]
    aliases = {
        "lbl-met": {"metformin hydrochloride"},
        "lbl-janumet": {"sitagliptin and metformin hydrochloride"},
        "lbl-glargine": {"insulin glargine", "lantus", "lantus solostar"},
    }
    tools_cfg = ToolsConfig(
        index_config_path="configs/index.yaml",
        data_config_path="configs/data.yaml",
        corpus_path="unused",
        chunks_path=str(chunks_path),
        search_top_k=5,
        max_search_top_k=10,
        max_section_chunks=3,
        max_drugs=10,
    )
    return LabelToolkit(
        config=tools_cfg,
        entries=entries,
        aliases_by_label=aliases,
        chunks=rows,
        hybrid_index=hybrid,
    )


def test_load_repo_tools_config_and_rejects_invalid_limits(tmp_path: Path):
    cfg = load_tools_config(Path("configs/tools.yaml"))
    assert cfg.search_top_k == 5
    assert cfg.max_search_top_k >= cfg.search_top_k
    assert cfg.max_section_chunks >= 20
    assert cfg.max_drugs >= 50

    bad = tmp_path / "tools.yaml"
    bad.write_text(
        Path("configs/tools.yaml")
        .read_text(encoding="utf-8")
        .replace("search_top_k: 5", "search_top_k: 99"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cannot exceed"):
        load_tools_config(bad)


def test_list_drugs_returns_typed_entries_and_enforces_limit(tmp_path: Path):
    tk = _build_offline_toolkit(tmp_path)
    res = list_drugs(toolkit=tk)
    assert isinstance(res, ListDrugsResult)
    assert res.total_count == 3
    assert res.truncated is False
    assert [(d.generic_name, d.label_id) for d in res.drugs] == [
        ("INSULIN GLARGINE", "lbl-glargine"),
        ("METFORMIN", "lbl-met"),
        ("METFORMIN + SITAGLIPTIN", "lbl-janumet"),
    ]

    limited_tk = replace(tk.config, max_drugs=2)
    tk_limited = LabelToolkit(
        config=limited_tk,
        entries=tk._entries,
        aliases_by_label={
            "lbl-met": set(),
            "lbl-janumet": set(),
            "lbl-glargine": set(),
        },
        chunks=[],
        hybrid_index=tk._hybrid,
    )
    capped = list_drugs(toolkit=tk_limited)
    assert len(capped.drugs) == 2
    assert capped.truncated is True
    assert capped.reason is not None


def test_search_labels_exact_drug_filter_excludes_combos_and_returns_top_k(
    tmp_path: Path,
):
    tk = _build_offline_toolkit(tmp_path)

    # Unfiltered search ranks JANUMET chunks at top 5
    global_res = search_labels("janumet renal warning", toolkit=tk)
    assert isinstance(global_res, SearchLabelsResult)
    assert len(global_res.hits) == 5
    assert all(h.label_id == "lbl-janumet" for h in global_res.hits)

    # Filtering by "metformin" (ignoring case) MUST NOT include JANUMET and MUST
    # still return all 5 METFORMIN chunks even though JANUMET dominated global top 5.
    met_res = search_labels("janumet renal warning", drug="MeTfOrMiN", toolkit=tk)
    assert met_res.matched_drug is not None
    assert met_res.matched_drug.label_id == "lbl-met"
    assert len(met_res.hits) == 5
    assert all(h.label_id == "lbl-met" for h in met_res.hits)
    assert all(h.drug == "METFORMIN" for h in met_res.hits)
    assert all(h.chunk_id.startswith("lbl-met:") for h in met_res.hits)

    # Exact brand name on multi-brand label ("Lantus") works
    lantus_res = search_labels("injection", drug="lantus", toolkit=tk)
    assert len(lantus_res.hits) == 2
    assert all(h.label_id == "lbl-glargine" for h in lantus_res.hits)

    # Unknown drug returns empty hits + reason, never another drug's text
    zituvio_res = search_labels("dosing", drug="Zituvio", toolkit=tk)
    assert zituvio_res.hits == []
    assert zituvio_res.matched_drug is None
    assert zituvio_res.reason is not None
    assert "Zituvio" in zituvio_res.reason


def test_get_section_returns_ordered_chunks_and_handles_missing_and_limits(
    tmp_path: Path,
):
    tk = _build_offline_toolkit(tmp_path)

    # Section chunks sorted in chunk_index order, truncated at configured max_section_chunks=3
    sec_res = get_section("metformin", "warnings_and_cautions", toolkit=tk)
    assert isinstance(sec_res, SectionResult)
    assert sec_res.matched_drug is not None
    assert sec_res.matched_drug.label_id == "lbl-met"
    assert [c.chunk_index for c in sec_res.chunks] == [0, 1, 2]
    assert [c.chunk_id for c in sec_res.chunks] == [
        "lbl-met:warnings_and_cautions:0000",
        "lbl-met:warnings_and_cautions:0001",
        "lbl-met:warnings_and_cautions:0002",
    ]
    assert sec_res.truncated is True
    assert sec_res.reason is not None

    # Exact brand name works & case-insensitive section works
    lantus_sec = get_section("Lantus", "DOSAGE_AND_ADMINISTRATION", toolkit=tk)
    assert [c.chunk_index for c in lantus_sec.chunks] == [0, 1]
    assert lantus_sec.truncated is False
    assert lantus_sec.reason is None

    # Missing section returns empty chunks + reason
    missing_sec = get_section("Lantus", "boxed_warning", toolkit=tk)
    assert missing_sec.chunks == []
    assert missing_sec.matched_drug is not None
    assert missing_sec.reason is not None

    # Unknown drug returns empty chunks + reason
    unknown = get_section("Zituvio", "dosage_and_administration", toolkit=tk)
    assert unknown.chunks == []
    assert unknown.matched_drug is None
    assert unknown.reason is not None
    assert "Zituvio" in unknown.reason


def test_toolkit_from_config_shares_verified_index_chunks_and_rejects_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import yaml

    from labellens.index import dense as dense_mod
    from labellens.ingest.parse import LabelRecord

    chunks_path = tmp_path / "chunks.jsonl"
    corpus_path = tmp_path / "corpus.jsonl"
    index_dir = tmp_path / "faiss"

    rec = LabelRecord(
        id="lbl-met",
        set_id="set-met",
        effective_time="20260101",
        brand_names=["Glucophage"],
        generic_names=["metformin hydrochloride"],
        substance_names=["METFORMIN HYDROCHLORIDE"],
        manufacturers=["Bristol Myers"],
        application_number="NDA020357",
        source_query="metformin",
        raw_file_path="unused.json",
        sections={"boxed_warning": ["WARNING: LACTIC ACIDOSIS."]},
    )
    chunk = _chunk(
        "lbl-met:boxed_warning:0000",
        label_id="lbl-met",
        drug="METFORMIN",
        brand="Glucophage",
        section="boxed_warning",
        chunk_index=0,
        text="WARNING: LACTIC ACIDOSIS.",
    )
    # Match chunk's set_id to corpus rec
    chunk = chunk.model_copy(update={"set_id": "set-met"})
    chunks_path.write_text(chunk.model_dump_json() + "\n", encoding="utf-8")
    corpus_path.write_text(rec.model_dump_json() + "\n", encoding="utf-8")

    idx_cfg = IndexConfig(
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
        corpus_path=str(corpus_path),
    )
    build_index(idx_cfg, embedder=_FakeEmbedder(), tokenizer=_DummyTokenizer())

    index_yaml = tmp_path / "index.yaml"
    index_yaml.write_text(
        yaml.safe_dump(
            {
                "index": {
                    "chunks_path": str(chunks_path),
                    "corpus_path": str(corpus_path),
                    "index_dir": str(index_dir),
                    "index_filename": "index.faiss",
                    "metadata_filename": "chunks.jsonl",
                    "manifest_filename": "manifest.json",
                    "model_name": "BAAI/bge-small-en-v1.5",
                    "model_cache_dir": str(index_dir / "cache"),
                    "tokenizer_name": "BAAI/bge-small-en-v1.5",
                    "tokenizer_cache_dir": str(index_dir / "tok"),
                    "model_max_tokens": 512,
                    "heading_max_words": 12,
                    "header_format": "Drug: {drug} | Brand: {brand} | Section: {section}\n{text}",
                    "batch_size": 8,
                    "query_instruction": "Represent this sentence for searching relevant passages: ",
                    "default_top_k": 5,
                },
                "bm25": {"k1": 1.5, "b": 0.75, "epsilon": 0.25},
                "hybrid": {
                    "rrf_k": 60,
                    "dense_weight": 1.0,
                    "bm25_weight": 1.0,
                    "candidate_k": 5,
                },
            }
        ),
        encoding="utf-8",
    )
    tools_yaml = tmp_path / "tools.yaml"
    tools_yaml.write_text(
        yaml.safe_dump(
            {
                "tools": {
                    "index_config_path": str(index_yaml),
                    "data_config_path": "configs/data.yaml",
                    "corpus_path": str(corpus_path),
                    "chunks_path": str(chunks_path),
                    "search_top_k": 5,
                    "max_search_top_k": 10,
                    "max_section_chunks": 10,
                    "max_drugs": 10,
                }
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(dense_mod, "FastEmbedder", lambda cfg: _FakeEmbedder())

    # 1. Matching files and hashes load cleanly and share indexed chunks
    tk = LabelToolkit.from_config(tools_yaml)
    assert tk.get_chunk(chunk.chunk_id) == tk._hybrid.chunks[0]

    # 2. Tampering chunks_path on disk fails verification even if index metadata wasn't touched
    orig_chunks = chunks_path.read_text(encoding="utf-8")
    chunks_path.write_text(
        chunk.model_copy(update={"brand": "OtherBrand"}).model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="make index"):
        LabelToolkit.from_config(tools_yaml)
    chunks_path.write_text(orig_chunks, encoding="utf-8")

    # 3. Changing corpus.jsonl without rebuilding index fails hash check
    orig_corpus = corpus_path.read_text(encoding="utf-8")
    corpus_path.write_text(
        rec.model_copy(update={"effective_time": "20990101"}).model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="corpus_sha256.*make index"):
        LabelToolkit.from_config(tools_yaml)
    corpus_path.write_text(orig_corpus, encoding="utf-8")

    # 4. Missing or mismatched corpus details in LabelToolkit constructor raise clear errors
    mismatched_rec = rec.model_copy(update={"set_id": "set-other"})
    with pytest.raises(ValueError, match="disagree with chunk"):
        LabelToolkit(
            config=load_tools_config(tools_yaml),
            entries=tk._entries,
            aliases_by_label={"lbl-met": {"metformin"}},
            chunks=[chunk],
            hybrid_index=tk._hybrid,
            corpus_records=[mismatched_rec],
        )
    with pytest.raises(ValueError, match="Missing corpus source details"):
        LabelToolkit(
            config=load_tools_config(tools_yaml),
            entries=tk._entries,
            aliases_by_label={"lbl-met": {"metformin"}},
            chunks=[chunk],
            hybrid_index=tk._hybrid,
            corpus_records=[],
        )
