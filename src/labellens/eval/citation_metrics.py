"""Did each variant cite the passages that hold the answer?"""


def score_citations(
    records: list[dict], gold: dict[str, list[str]]
) -> dict[str, dict]:
    """For each variant: questions, any_gold_cited and mean_gold_coverage.

    gold maps question_id to its gold chunk IDs.
    """
    totals: dict[str, dict] = {}

    for item in records:
        gold_ids = set(gold.get(item["question_id"], ()))
        if not gold_ids:
            continue

        variant = item["variant"]
        if variant not in totals:
            totals[variant] = {
                "questions": 0,
                "any_hits": 0,
                "coverage_sum": 0.0,
            }

        answered = item["outcome"] == "answer"
        cited_ids = set(item["cited_ids"]) if answered else set()
        overlap = cited_ids & gold_ids

        entry = totals[variant]
        entry["questions"] += 1
        if overlap:
            entry["any_hits"] += 1
        entry["coverage_sum"] += len(overlap) / len(gold_ids)

    scores: dict[str, dict] = {}
    for variant, entry in totals.items():
        n = entry["questions"]
        scores[variant] = {
            "questions": n,
            "any_gold_cited": entry["any_hits"],
            "mean_gold_coverage": entry["coverage_sum"] / n,
        }

    return scores