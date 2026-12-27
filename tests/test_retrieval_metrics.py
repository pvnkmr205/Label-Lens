from __future__ import annotations

import pytest

from labellens.eval.retrieval_metrics import (
    compute_retrieval_metrics,
    covers_all_groups,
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


def test_covers_all_groups_for_single_fact_multi_section_and_comparison():
    # single_fact: all gold IDs share one group; any one hit in top_k counts
    assert (
        covers_all_groups(
            ["l1:s1:0000", "x:s:0000"],
            ["l1:s1:0000", "l1:s2:0000"],
            "single_fact",
            top_k=5,
        )
        is True
    )
    assert (
        covers_all_groups(
            ["a:s:0", "b:s:0", "c:s:0", "d:s:0", "e:s:0", "l1:s1:0000"],
            ["l1:s1:0000"],
            "single_fact",
            top_k=5,
        )
        is False
    )

    # multi_section: must cover at least one chunk per distinct section
    multi_gold = [
        "l1:boxed_warning:0000",
        "l1:boxed_warning:0001",
        "l1:indications_and_usage:0000",
    ]
    assert (
        covers_all_groups(
            ["l1:boxed_warning:0000", "x:y:0000"],
            multi_gold,
            "multi_section",
            top_k=5,
        )
        is False
    )
    assert (
        covers_all_groups(
            ["l1:boxed_warning:0001", "x:y:0000", "l1:indications_and_usage:0000"],
            multi_gold,
            "multi_section",
            top_k=5,
        )
        is True
    )

    # two_drug_comparison: must cover at least one chunk per distinct label_id
    comp_gold = [
        "l1:warnings_and_cautions:0000",
        "l1:warnings_and_cautions:0001",
        "l2:warnings_and_cautions:0000",
    ]
    assert (
        covers_all_groups(
            ["l1:warnings_and_cautions:0000", "l1:warnings_and_cautions:0001"],
            comp_gold,
            "two_drug_comparison",
            top_k=5,
        )
        is False
    )
    assert (
        covers_all_groups(
            ["l1:warnings_and_cautions:0001", "l2:warnings_and_cautions:0000"],
            comp_gold,
            "two_drug_comparison",
            top_k=5,
        )
        is True
    )


def test_covers_all_groups_validates_inputs():
    with pytest.raises(ValueError, match="gold_ids is empty"):
        covers_all_groups(["l1:s:0"], [], "single_fact", top_k=5)
    with pytest.raises(ValueError, match="unknown question_type"):
        covers_all_groups(["l1:s:0"], ["l1:s:0"], "unanswerable", top_k=5)
    with pytest.raises(ValueError, match="invalid chunk_id"):
        covers_all_groups(["bad-id"], ["bad-id"], "single_fact", top_k=5)
