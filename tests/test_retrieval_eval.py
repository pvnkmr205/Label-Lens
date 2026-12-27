from __future__ import annotations

from pathlib import Path

from labellens.eval.draft_dev import DevQuestion
from labellens.eval.retrieval_eval import (
    RetrievalEvalConfig,
    evaluate_retrieval,
    format_retrieval_report,
    load_retrieval_eval_config,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import SearchResult


def _chunk(chunk_id: str) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        drug="TEST",
        brand="TestBrand",
        section="warnings_and_cautions",
        label_id="lbl-1",
        set_id="set-1",
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=0,
        token_count=20,
        text="Test passage text.",
    )


class _FakeRetriever:
    def __init__(self, ranking_map: dict[str, list[str]]) -> None:
        self._ranking_map = ranking_map
        self.seen_top_ks: list[int | None] = []

    def search(self, question: str, *, top_k: int | None = None) -> list[SearchResult]:
        self.seen_top_ks.append(top_k)
        cids = self._ranking_map.get(question, [])
        limit = len(cids) if top_k is None else top_k
        return [
            SearchResult(rank=rank, score=1.0 / rank, chunk=_chunk(cid))
            for rank, cid in enumerate(cids[:limit], start=1)
        ]


def test_load_repo_retrieval_eval_config():
    cfg = load_retrieval_eval_config(Path("configs/dev_questions.yaml"))
    assert cfg.questions_path == "evals/dev_questions.jsonl"
    assert cfg.index_config_path == "configs/index.yaml"
    assert cfg.output_report_path == "docs/retrieval-results.md"
    assert cfg.top_k == 5
    assert cfg.methods == ("dense", "bm25", "hybrid")
    assert cfg.answerable_types == (
        "single_fact",
        "multi_section",
        "two_drug_comparison",
    )


def test_evaluate_retrieval_scores_only_answerable_types_and_formats_report(
    tmp_path: Path,
):
    questions = [
        DevQuestion(
            id="q-1",
            type="single_fact",
            question="Single question?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer 1.",
            gold_chunk_ids=["g1"],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="q-2",
            type="multi_section",
            question="Multi question?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer 2.",
            gold_chunk_ids=["g2a", "g2b"],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="q-3",
            type="two_drug_comparison",
            question="Compare question?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer 3.",
            gold_chunk_ids=["g3a", "g3b"],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="q-skip-1",
            type="unanswerable",
            question="Retail price?",
            expected_behaviour="decline_not_in_label",
            reference_answer="Not in label.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="q-skip-2",
            type="personal_advice",
            question="Should I stop?",
            expected_behaviour="decline_personal_advice",
            reference_answer="Ask doctor.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="q-skip-3",
            type="unclear_or_missing_drug",
            question="Zituvio?",
            expected_behaviour="decline_missing_or_unclear_drug",
            reference_answer="Missing.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="codex",
        ),
    ]
    q_path = tmp_path / "dev_questions.jsonl"
    q_path.write_text(
        "\n".join(q.model_dump_json() for q in questions) + "\n", encoding="utf-8"
    )

    cfg = RetrievalEvalConfig(
        questions_path=str(q_path),
        index_config_path="configs/index.yaml",
        output_report_path=str(tmp_path / "retrieval-results.md"),
        top_k=5,
        methods=("dense", "bm25", "hybrid"),
        answerable_types=("single_fact", "multi_section", "two_drug_comparison"),
    )

    fake_dense = _FakeRetriever(
        {
            "Single question?": ["g1", "x1"],
            "Multi question?": ["x1", "x2", "g2b"],
            "Compare question?": ["x1", "x2", "x3", "x4", "x5", "g3a"],  # pos 6 -> miss
        }
    )
    fake_bm25 = _FakeRetriever(
        {
            "Single question?": ["x1", "g1"],
            "Multi question?": ["x1"],
            "Compare question?": ["g3b"],
        }
    )
    fake_hybrid = _FakeRetriever(
        {
            "Single question?": ["g1"],
            "Multi question?": ["g2a"],
            "Compare question?": ["x1", "g3a"],
        }
    )

    summary = evaluate_retrieval(
        cfg,
        retrievers={"dense": fake_dense, "bm25": fake_bm25, "hybrid": fake_hybrid},
    )

    assert [q.id for q in summary.questions] == ["q-1", "q-2", "q-3"]
    assert fake_dense.seen_top_ks == [5, 5, 5]
    assert summary.positions_by_method["dense"] == [1, 3, None]
    assert summary.overall_metrics["dense"] == {"hit_rate": 0.6667, "mrr": 0.4444}
    assert summary.metrics_by_type["dense"]["single_fact"] == {
        "hit_rate": 1.0,
        "mrr": 1.0,
    }
    assert summary.metrics_by_type["dense"]["two_drug_comparison"] == {
        "hit_rate": 0.0,
        "mrr": 0.0,
    }
    assert summary.overall_metrics["hybrid"] == {"hit_rate": 1.0, "mrr": 0.8333}

    report = format_retrieval_report(summary)
    assert "AI-reviewed" in report
    assert "not human-checked" in report
    assert "Any one gold chunk ID appearing in top 5 counts as a hit" in report
    assert "| `q-3` | `two_drug_comparison` | 2 | miss | 1 | 2 |" in report
