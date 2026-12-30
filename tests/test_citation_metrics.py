from labellens.eval.citation_metrics import score_citations

GOLD = {"q1": ["a", "b"], "q2": ["c"]}


def record(qid: str, outcome: str, cited: list[str]) -> dict:
    return {
        "question_id": qid,
        "variant": "E",
        "expected_behaviour": "answer_with_citations",
        "outcome": outcome,
        "cited_ids": cited,
    }


def test_coverage_and_skipped_questions():
    skipped = record("q3", "refuse", [])
    skipped["expected_behaviour"] = "decline_not_in_label"
    records = [record("q1", "answer", ["a", "x"]), record("q2", "refuse", []), skipped]
    assert score_citations(records, GOLD)["E"] == {
        "questions": 2,
        "any_gold_cited": 1,
        "mean_gold_coverage": 0.25,
    }


def test_error_scores_zero():
    scores = score_citations([record("q2", "error", ["c"])], GOLD)
    assert scores["E"]["any_gold_cited"] == 0
