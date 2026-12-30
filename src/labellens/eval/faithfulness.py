"""What share of each variant's claims do its cited passages support?"""


def score_faithfulness(rows: list[dict]) -> dict[str, dict]:
    """For each variant: answers, errors, claims, supported and faithfulness.

    Rows whose status is "error" add to errors only.
    faithfulness is None when a variant has no judged claims.
    """
    scores: dict[str, dict] = {}

    for row in rows:
        variant = row["variant"]
        if variant not in scores:
            scores[variant] = {
                "answers": 0,
                "errors": 0,
                "claims": 0,
                "supported": 0,
            }

        entry = scores[variant]
        if row.get("status") == "error":
            entry["errors"] += 1
            continue

        entry["answers"] += 1
        for claim in row["claims"]:
            entry["claims"] += 1
            if claim["supported"] is True:
                entry["supported"] += 1

    for entry in scores.values():
        total_claims = entry["claims"]
        entry["faithfulness"] = (
            entry["supported"] / total_claims if total_claims > 0 else None
        )

    return scores
