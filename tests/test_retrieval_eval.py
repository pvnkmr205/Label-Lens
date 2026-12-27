from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from labellens.eval.draft_dev import DevQuestion, load_dev_questions_config
from labellens.eval.retrieval_eval import (
    RetrievalEvalConfig,
    evaluate_retrieval,
    format_retrieval_report,
    load_retrieval_eval_config,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import SearchResult


def _chunk(chunk_id: str, *, drug: str = "DRUG_1") -> ChunkRecord:
    parts = chunk_id.split(":")
    label_id = parts[0]
    section = parts[1] if len(parts) > 1 else "warnings_and_cautions"
    return ChunkRecord(
        chunk_id=chunk_id,
        drug=drug,
        brand="TestBrand",
        section=section,
        label_id=label_id,
        set_id=f"set-{label_id}",
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=0,
        token_count=20,
        text="Test passage text.",
    )


class _FakeRetriever:
    def __init__(
        self,
        ranking_map: dict[str, list[str]],
        chunks_by_id: dict[str, ChunkRecord],
    ) -> None:
        self._ranking_map = ranking_map
        self._chunks_by_id = chunks_by_id
        self.seen_top_ks: list[int | None] = []

    def search(self, question: str, *, top_k: int | None = None) -> list[SearchResult]:
        self.seen_top_ks.append(top_k)
        cids = self._ranking_map.get(question, [])
        limit = len(cids) if top_k is None else top_k
        return [
            SearchResult(
                rank=rank,
                score=1.0 / rank,
                chunk=self._chunks_by_id.get(cid, _chunk(cid)),
            )
            for rank, cid in enumerate(cids[:limit], start=1)
        ]


def _base_dev_cfg(tmp_path: Path):
    base = load_dev_questions_config(Path("configs/dev_questions.yaml"))
    return replace(
        base,
        output_jsonl_path=str(tmp_path / "dev_questions.jsonl"),
        output_review_path=str(tmp_path / "dev_questions_review.md"),
    )


def _sample_reviewed_questions() -> tuple[list[DevQuestion], dict[str, ChunkRecord]]:
    chunks_by_id = {
        "lbl-1:indications_and_usage:0000": _chunk(
            "lbl-1:indications_and_usage:0000", drug="METFORMIN"
        ),
        "lbl-2:boxed_warning:0000": _chunk(
            "lbl-2:boxed_warning:0000", drug="LIRAGLUTIDE"
        ),
        "lbl-2:indications_and_usage:0000": _chunk(
            "lbl-2:indications_and_usage:0000", drug="LIRAGLUTIDE"
        ),
        "lbl-3:warnings_and_cautions:0000": _chunk(
            "lbl-3:warnings_and_cautions:0000", drug="GLIPIZIDE"
        ),
        "lbl-4:warnings_and_cautions:0000": _chunk(
            "lbl-4:warnings_and_cautions:0000", drug="EMPAGLIFLOZIN"
        ),
        "lbl-x:misc:0000": _chunk("lbl-x:misc:0000", drug="OTHER"),
    }
    questions = [
        DevQuestion(
            id="q-1",
            type="single_fact",
            question="Single question?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer 1.",
            gold_chunk_ids=["lbl-1:indications_and_usage:0000"],
            reviewed=True,
            reviewed_by="alice",
        ),
        DevQuestion(
            id="q-2",
            type="multi_section",
            question="Multi question?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer 2.",
            gold_chunk_ids=[
                "lbl-2:boxed_warning:0000",
                "lbl-2:indications_and_usage:0000",
            ],
            reviewed=True,
            reviewed_by="alice",
        ),
        DevQuestion(
            id="q-3",
            type="two_drug_comparison",
            question="Compare question?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer 3.",
            gold_chunk_ids=[
                "lbl-3:warnings_and_cautions:0000",
                "lbl-4:warnings_and_cautions:0000",
            ],
            reviewed=True,
            reviewed_by="alice",
        ),
        DevQuestion(
            id="q-skip-1",
            type="unanswerable",
            question="Retail price?",
            expected_behaviour="decline_not_in_label",
            reference_answer="Not in label.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="alice",
        ),
        DevQuestion(
            id="q-skip-2",
            type="unclear_or_missing_drug",
            question="What is Zituvio dose?",
            expected_behaviour="decline_missing_or_unclear_drug",
            reference_answer="Missing.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="alice",
        ),
    ]
    return questions, chunks_by_id


def test_load_repo_retrieval_eval_config():
    cfg = load_retrieval_eval_config(Path("configs/dev_questions.yaml"))
    assert cfg.questions_path == "evals/dev_questions.jsonl"
    assert cfg.dev_config_path == "configs/dev_questions.yaml"
    assert cfg.index_config_path == "configs/index.yaml"
    assert cfg.output_report_path == "docs/retrieval-results.md"
    assert cfg.top_k == 5
    assert cfg.methods == ("dense", "bm25", "hybrid")
    assert cfg.answerable_types == (
        "single_fact",
        "multi_section",
        "two_drug_comparison",
    )
    assert "hybrid" in cfg.decision_note


def test_evaluate_retrieval_scores_all_groups_and_uses_dynamic_k_and_review_status(
    tmp_path: Path,
):
    questions, chunks_by_id = _sample_reviewed_questions()
    q_path = tmp_path / "dev_questions.jsonl"
    q_path.write_text(
        "\n".join(q.model_dump_json() for q in questions) + "\n", encoding="utf-8"
    )

    cfg = RetrievalEvalConfig(
        questions_path=str(q_path),
        dev_config_path="configs/dev_questions.yaml",
        index_config_path="configs/index.yaml",
        output_report_path=str(tmp_path / "retrieval-results.md"),
        top_k=3,
        methods=("dense", "bm25", "hybrid"),
        answerable_types=("single_fact", "multi_section", "two_drug_comparison"),
    )

    fake_dense = _FakeRetriever(
        {
            "Single question?": ["lbl-1:indications_and_usage:0000"],
            # Only 1 of 2 sections in top_k=3 -> hit@3 True, covers_all False
            "Multi question?": [
                "lbl-x:misc:0000",
                "lbl-2:indications_and_usage:0000",
                "lbl-x:misc:0000",
                "lbl-2:boxed_warning:0000",
            ],
            # Gold at pos 4 -> miss for top_k=3
            "Compare question?": [
                "lbl-x:misc:0000",
                "lbl-x:misc:0000",
                "lbl-x:misc:0000",
                "lbl-3:warnings_and_cautions:0000",
            ],
        },
        chunks_by_id,
    )
    fake_bm25 = _FakeRetriever(
        {
            "Single question?": ["lbl-x:misc:0000", "lbl-1:indications_and_usage:0000"],
            "Multi question?": [
                "lbl-2:boxed_warning:0000",
                "lbl-2:indications_and_usage:0000",
            ],
            # Only 1 of 2 drugs retrieved -> hit True, covers_all False
            "Compare question?": ["lbl-4:warnings_and_cautions:0000"],
        },
        chunks_by_id,
    )
    fake_hybrid = _FakeRetriever(
        {
            "Single question?": ["lbl-1:indications_and_usage:0000"],
            "Multi question?": [
                "lbl-2:boxed_warning:0000",
                "lbl-2:indications_and_usage:0000",
            ],
            "Compare question?": [
                "lbl-3:warnings_and_cautions:0000",
                "lbl-4:warnings_and_cautions:0000",
            ],
        },
        chunks_by_id,
    )

    summary = evaluate_retrieval(
        cfg,
        dev_config=_base_dev_cfg(tmp_path),
        chunks_by_id=chunks_by_id,
        retrievers={"dense": fake_dense, "bm25": fake_bm25, "hybrid": fake_hybrid},
    )

    assert [q.id for q in summary.questions] == ["q-1", "q-2", "q-3"]
    assert fake_dense.seen_top_ks == [3, 3, 3]
    assert summary.overall_metrics["dense"] == {
        "hit_rate": 0.6667,
        "mrr": 0.5,
        "all_groups_found": 0.3333,
    }
    assert summary.metrics_by_type["dense"]["multi_section"] == {
        "hit_rate": 1.0,
        "mrr": 0.5,
        "all_groups_found": 0.0,
    }
    assert summary.overall_metrics["hybrid"]["all_groups_found"] == 1.0

    report = format_retrieval_report(summary)
    # Dynamic @3 headings, not hardcoded @5, and review status derived from data ('alice')
    assert "Hit Rate@3" in report
    assert "All Groups Found@3" in report
    assert "Hit Rate@5" not in report
    assert (
        "3/3 evaluated questions marked `reviewed=true` (`reviewed_by`: `alice`"
        in report
    )
    assert "`codex`" not in report
    assert "2 (partial)" in report


def test_evaluate_retrieval_validates_against_indexed_chunks_before_scoring(
    tmp_path: Path,
):
    questions, chunks_by_id = _sample_reviewed_questions()
    cfg = RetrievalEvalConfig(
        questions_path=str(tmp_path / "dev_questions.jsonl"),
        dev_config_path="configs/dev_questions.yaml",
        index_config_path="configs/index.yaml",
        output_report_path=str(tmp_path / "retrieval-results.md"),
        top_k=5,
        methods=("dense",),
        answerable_types=("single_fact", "multi_section", "two_drug_comparison"),
    )
    dev_cfg = _base_dev_cfg(tmp_path)
    fake = {"dense": _FakeRetriever({}, chunks_by_id)}

    # 1. Duplicate question ID rejected
    dup_qs = [questions[0], questions[0], *questions[1:]]
    Path(cfg.questions_path).write_text(
        "\n".join(q.model_dump_json() for q in dup_qs) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Duplicate question id"):
        evaluate_retrieval(
            cfg, dev_config=dev_cfg, chunks_by_id=chunks_by_id, retrievers=fake
        )

    # 2. Gold chunk ID missing from indexed chunks rejected
    bad_gold = [
        questions[0].model_copy(update={"gold_chunk_ids": ["missing:sec:0000"]}),
        *questions[1:],
    ]
    Path(cfg.questions_path).write_text(
        "\n".join(q.model_dump_json() for q in bad_gold) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="not found in indexed chunks"):
        evaluate_retrieval(
            cfg, dev_config=dev_cfg, chunks_by_id=chunks_by_id, retrievers=fake
        )

    # 3. Unreviewed row rejected
    unreviewed = [
        questions[0].model_copy(update={"reviewed": False, "reviewed_by": None}),
        *questions[1:],
    ]
    Path(cfg.questions_path).write_text(
        "\n".join(q.model_dump_json() for q in unreviewed) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="reviewed=True"):
        evaluate_retrieval(
            cfg, dev_config=dev_cfg, chunks_by_id=chunks_by_id, retrievers=fake
        )
