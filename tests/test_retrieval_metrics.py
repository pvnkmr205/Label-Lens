from __future__ import annotations

import pytest

from labellens.eval.retrieval_metrics import (
    compute_retrieval_metrics,
    find_first_hit_position,
)


def test_positions_one_three_and_miss_match_metrics():
    sample_cases = [
        (["c1", "c2", "c3", "c4", "c5"], ["c1"]),
        (["c1", "c2", "c3", "c4", "c5"], ["c3"]),
        (["c1", "c2", "c3", "c4", "c5"], ["c9"]),
    ]

    positions = [
        find_first_hit_position(retrieved, gold, top_k=5)
        for retrieved, gold in sample_cases
    ]
    assert positions == [1, 3, None]

    metrics = compute_retrieval_metrics(positions)
    assert metrics == {"hit_rate": 0.6667, "mrr": 0.4444}


def test_gold_chunk_at_position_six_is_a_miss():
    retrieved = ["c1", "c2", "c3", "c4", "c5", "c6"]
    pos = find_first_hit_position(retrieved, ["c6"], top_k=5)
    assert pos is None
    assert compute_retrieval_metrics([pos]) == {"hit_rate": 0.0, "mrr": 0.0}


def test_multiple_gold_ids_returns_first_matching_rank():
    retrieved = ["c1", "c2", "c3", "c4", "c5"]
    assert find_first_hit_position(retrieved, ["c5", "c2"], top_k=5) == 2


def test_empty_gold_ids_raises_value_error():
    with pytest.raises(ValueError, match="gold_ids is empty"):
        find_first_hit_position(["c1", "c2"], [], top_k=5)


def test_empty_question_list_raises_value_error():
    with pytest.raises(ValueError, match="no questions to score"):
        compute_retrieval_metrics([])
