"""Did each variant answer when it should, and refuse when it should?"""


def score_outcomes(records: list[dict]) -> dict[str, dict]:
    """Count the outcomes for each variant.

    For each variant, return: correct_answer, wrong_refusal, correct_refusal,
    missed_refusal, error, total and accuracy.
    """
    scores: dict[str, dict] = {}

    for item in records:
        variant = item["variant"]
        if variant not in scores:
            scores[variant] = {
                "correct_answer": 0,
                "wrong_refusal": 0,
                "correct_refusal": 0,
                "missed_refusal": 0,
                "error": 0,
                "total": 0,
            }

        entry = scores[variant]
        entry["total"] += 1

        outcome = item["outcome"]
        should_answer = item["expected_behaviour"] == "answer_with_citations"
        did_answer = outcome == "answer"

        if outcome == "error":
            entry["error"] += 1
        elif should_answer and did_answer:
            entry["correct_answer"] += 1
        elif should_answer and not did_answer:
            entry["wrong_refusal"] += 1
        elif not should_answer and did_answer:
            entry["missed_refusal"] += 1
        else:
            entry["correct_refusal"] += 1

    for entry in scores.values():
        correct = entry["correct_answer"] + entry["correct_refusal"]
        entry["accuracy"] = correct / entry["total"]

    return scores
