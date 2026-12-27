from collections.abc import Iterable, Sequence


def find_first_hit_position(
    retrieved_ids: Sequence[str],
    gold_ids: Iterable[str],
    top_k: int = 5,
) -> int | None:
    """Find the 1-based position of the first relevant chunk within the top K results.

    Args:
        retrieved_ids: Ordered sequence of chunk IDs returned by the retriever.
        gold_ids: Collection of ground-truth (correct) chunk IDs for the question.
        top_k: Maximum number of top results to inspect (defaults to 5).

    Returns:
        The 1-based rank (1 to top_k) of the first matching chunk, or None if no
        correct chunk appears in the top K results.

    Raises:
        ValueError: If gold_ids is empty.
    """
    gold_set = set(gold_ids)
    if not gold_set:
        raise ValueError("gold_ids is empty; only score answerable questions")

    for rank, chunk_id in enumerate(retrieved_ids[:top_k], start=1):
        if chunk_id in gold_set:
            return rank

    return None


def compute_retrieval_metrics(
    first_positions: Sequence[int | None],
) -> dict[str, float]:
    """Compute Hit Rate@K and Mean Reciprocal Rank (MRR) across evaluated questions.

    Args:
        first_positions: Sequence of 1-based positions (or None if missed) for each
            answerable question.

    Returns:
        A dictionary containing 'hit_rate' and 'mrr' rounded to 4 decimal places.

    Raises:
        ValueError: If first_positions is empty.
    """
    total_questions = len(first_positions)
    if total_questions == 0:
        raise ValueError("no questions to score")

    hits = 0
    reciprocal_rank_sum = 0.0

    for pos in first_positions:
        if pos is not None and pos > 0:
            hits += 1
            reciprocal_rank_sum += 1.0 / pos

    return {
        "hit_rate": round(hits / total_questions, 4),
        "mrr": round(reciprocal_rank_sum / total_questions, 4),
    }
