from collections import defaultdict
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


def covers_all_groups(
    retrieved_ids: Sequence[str],
    gold_ids: Iterable[str],
    question_type: str,
    top_k: int = 5,
) -> bool:
    """Check whether every gold chunk group has at least one hit in the top K results.

    Chunk IDs follow the format ``label_id:section:number``. Gold IDs are grouped by:
    - ``single_fact``: all gold IDs belong to a single group.
    - ``multi_section``: grouped by ``section``.
    - ``two_drug_comparison``: grouped by ``label_id``.

    Args:
        retrieved_ids: Ordered sequence of chunk IDs returned by the retriever.
        gold_ids: Collection of ground-truth (correct) chunk IDs for the question.
        question_type: One of ``"single_fact"``, ``"multi_section"``, or
            ``"two_drug_comparison"``.
        top_k: Maximum number of top results to inspect (defaults to 5).

    Returns:
        True if every group of gold IDs has at least one matching chunk ID in the
        top K retrieved results; False otherwise.

    Raises:
        ValueError: If gold_ids is empty, question_type is unknown, or a chunk ID
            does not match the ``label_id:section:number`` format.
    """
    gold_set = set(gold_ids)
    if not gold_set:
        raise ValueError("gold_ids is empty; only score answerable questions")

    valid_types = {"single_fact", "multi_section", "two_drug_comparison"}
    if question_type not in valid_types:
        raise ValueError(
            f"unknown question_type {question_type!r}; "
            f"expected one of {sorted(valid_types)}"
        )

    groups: dict[str, set[str]] = defaultdict(set)
    for chunk_id in gold_set:
        parts = chunk_id.split(":")
        if len(parts) != 3:
            raise ValueError(
                f"invalid chunk_id {chunk_id!r}; expected 'label_id:section:number'"
            )
        label_id, section, _ = parts

        if question_type == "single_fact":
            key = "all"
        elif question_type == "multi_section":
            key = section
        else:  # two_drug_comparison
            key = label_id

        groups[key].add(chunk_id)

    top_k_set = set(retrieved_ids[:top_k])
    return all(bool(group_ids & top_k_set) for group_ids in groups.values())
