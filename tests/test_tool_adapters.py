from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from labellens.agent.loop import AgentLimits, ToolResult, run_agent
from labellens.index.bm25 import BM25Config, build_bm25_index
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import IndexConfig, build_index, load_dense_index
from labellens.index.hybrid import HybridConfig, HybridIndex
from labellens.tools import (
    DrugEntry,
    LabelToolkit,
    ListDrugsResult,
    SearchHit,
    SearchLabelsResult,
    SectionChunk,
    SectionResult,
    ToolsConfig,
    adapt_list_drugs_result,
    adapt_search_labels_result,
    adapt_section_result,
    build_agent_tools,
    load_agent_limits,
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
            [float("lactic" in low or "acidosis" in low), float("dose" in low), 0.1],
            dtype=np.float32,
        )

    def embed_passages(self, texts):
        return np.vstack([self._vec(t) for t in texts])

    def embed_query(self, text):
        return self._vec(text)


def test_load_repo_agent_limits_config(tmp_path: Path):
    limits = load_agent_limits(Path("configs/agent.yaml"))
    assert limits == AgentLimits(max_lookups=6, max_empty_searches=2, max_tokens=16000)

    bad = tmp_path / "agent.yaml"
    bad.write_text(
        "agent:\n  max_lookups: 0\n  max_empty_searches: 2\n  max_tokens: 100\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="max_lookups"):
        load_agent_limits(bad)


def test_direct_tool_result_adapters_include_chunk_id_dicts():
    list_res = adapt_list_drugs_result(
        ListDrugsResult(
            drugs=[
                DrugEntry(
                    generic_name="METFORMIN",
                    brand_name="Metformin Hydrochloride",
                    brand_names=["Metformin Hydrochloride"],
                    label_id="lbl-met",
                )
            ],
            total_count=1,
        )
    )
    assert isinstance(list_res, ToolResult)
    assert len(list_res.items) == 1
    assert "chunk_id" in list_res.items[0]
    assert list_res.items[0]["generic_name"] == "METFORMIN"

    search_res = adapt_search_labels_result(
        SearchLabelsResult(
            query="lactic acidosis",
            hits=[
                SearchHit(
                    rank=1,
                    score=0.03,
                    chunk_id="lbl-met:boxed_warning:0000",
                    label_id="lbl-met",
                    drug="METFORMIN",
                    brand="Metformin Hydrochloride",
                    section="boxed_warning",
                    chunk_index=0,
                    text="WARNING: LACTIC ACIDOSIS.",
                )
            ],
        )
    )
    assert search_res.items == [
        {
            "rank": 1,
            "score": 0.03,
            "chunk_id": "lbl-met:boxed_warning:0000",
            "label_id": "lbl-met",
            "drug": "METFORMIN",
            "brand": "Metformin Hydrochloride",
            "section": "boxed_warning",
            "chunk_index": 0,
            "text": "WARNING: LACTIC ACIDOSIS.",
        }
    ]

    sec_res = adapt_section_result(
        SectionResult(
            drug="Januvia",
            section="dosage_and_administration",
            chunks=[
                SectionChunk(
                    chunk_id="lbl-jan:dosage_and_administration:0000",
                    label_id="lbl-jan",
                    drug="SITAGLIPTIN",
                    brand="JANUVIA",
                    section="dosage_and_administration",
                    chunk_index=0,
                    token_count=15,
                    text="100 mg once daily.",
                )
            ],
        )
    )
    assert len(sec_res.items) == 1
    assert sec_res.items[0]["chunk_id"] == "lbl-jan:dosage_and_administration:0000"


def test_build_agent_tools_integrates_real_tools_with_run_agent(tmp_path: Path):
    chunks_path = tmp_path / "chunks.jsonl"
    index_dir = tmp_path / "faiss"
    rows = [
        ChunkRecord(
            chunk_id="lbl-met:boxed_warning:0000",
            drug="METFORMIN",
            brand="Metformin Hydrochloride",
            section="boxed_warning",
            label_id="lbl-met",
            set_id="set-met",
            effective_time="20260101",
            source_url="https://api.fda.gov/drug/label.json",
            chunk_index=0,
            token_count=20,
            text="WARNING: LACTIC ACIDOSIS may occur.",
        ),
        ChunkRecord(
            chunk_id="lbl-jan:dosage_and_administration:0000",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            label_id="lbl-jan",
            set_id="set-jan",
            effective_time="20260101",
            source_url="https://api.fda.gov/drug/label.json",
            chunk_index=0,
            token_count=15,
            text="Recommended dose of JANUVIA is 100 mg once daily.",
        ),
    ]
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
    build_index(idx_cfg, embedder=_FakeEmbedder(), tokenizer=_DummyTokenizer())
    dense = load_dense_index(idx_cfg, embedder=_FakeEmbedder())
    bm25 = build_bm25_index(rows, idx_cfg, BM25Config(k1=1.5, b=0.75, epsilon=0.25))
    hybrid = HybridIndex(
        dense_index=dense,
        bm25_index=bm25,
        index_config=idx_cfg,
        hybrid_config=HybridConfig(
            rrf_k=60, dense_weight=1.0, bm25_weight=1.0, candidate_k=10
        ),
    )
    tk = LabelToolkit(
        config=ToolsConfig(
            index_config_path="configs/index.yaml",
            data_config_path="configs/data.yaml",
            corpus_path="unused",
            chunks_path=str(chunks_path),
            search_top_k=5,
            max_search_top_k=10,
            max_section_chunks=10,
            max_drugs=10,
        ),
        entries=[
            DrugEntry(
                generic_name="METFORMIN",
                brand_name="Metformin Hydrochloride",
                brand_names=["Metformin Hydrochloride"],
                label_id="lbl-met",
            ),
            DrugEntry(
                generic_name="SITAGLIPTIN",
                brand_name="JANUVIA",
                brand_names=["JANUVIA"],
                label_id="lbl-jan",
            ),
        ],
        aliases_by_label={"lbl-met": set(), "lbl-jan": set()},
        chunks=rows,
        hybrid_index=hybrid,
    )

    tools = build_agent_tools(toolkit=tk)
    assert all("chunk_id" in item for item in tools.list_drugs().items)

    actions = iter(
        [
            {
                "action": "search_labels",
                "query": "lactic acidosis",
                "drug": "metformin",
            },
            {
                "action": "get_section",
                "drug": "Januvia",
                "section": "dosage_and_administration",
            },
            {
                "action": "final_answer",
                "kind": "answer",
                "answer": "Metformin warns of lactic acidosis; Januvia dose is 100 mg daily.",
                "cited_ids": [
                    "lbl-met:boxed_warning:0000",
                    "lbl-jan:dosage_and_administration:0000",
                ],
            },
        ]
    )
    res = run_agent(
        "Compare metformin warning and Januvia dosing",
        lambda q, s: next(actions),
        tools,
        limits=load_agent_limits(Path("configs/agent.yaml")),
    )
    assert res.outcome == "answer"
    assert res.cited_ids == [
        "lbl-met:boxed_warning:0000",
        "lbl-jan:dosage_and_administration:0000",
    ]
