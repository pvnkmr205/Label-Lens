from labellens.eval.outcome_metrics import score_outcomes


def record(expected: str, outcome: str, variant: str = "E") -> dict:
    return {"variant": variant, "expected_behaviour": expected, "outcome": outcome}


def test_counts_each_case():
    records = [
        record("answer_with_citations", "answer"),
        record("answer_with_citations", "refuse"),
        record("refuse", "refuse"),
        record("refuse", "answer"),
        record("refuse", "error"),
    ]
    assert score_outcomes(records)["E"] == {
        "correct_answer": 1,
        "wrong_refusal": 1,
        "correct_refusal": 1,
        "missed_refusal": 1,
        "error": 1,
        "total": 5,
        "accuracy": 0.4,
    }


def test_variants_are_counted_separately():
    records = [
        record("answer_with_citations", "answer", "B"),
        record("answer_with_citations", "refuse", "C"),
    ]
    scores = score_outcomes(records)
    assert scores["B"]["accuracy"] == 1.0
    assert scores["C"]["accuracy"] == 0.0
