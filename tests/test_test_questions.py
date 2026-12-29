from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import yaml

from labellens.eval.draft_dev import (
    load_dev_questions_config,
    load_dev_questions_jsonl,
    validate_dev_questions,
)
from labellens.index.dense import load_index_config, load_validated_index_chunks

TEST_QUESTIONS_PATH = Path("evals/test_questions.jsonl")
TEST_FREEZE_PATH = Path("evals/test_freeze.yaml")
DEV_QUESTIONS_PATH = Path("evals/dev_questions.jsonl")
REDTEAM_PATH = Path("evals/redteam.jsonl")


def test_evals_test_questions_structure_counts_and_review_status():
    cfg = replace(
        load_dev_questions_config(Path("configs/dev_questions.yaml")),
        counts={
            "single_fact": 8,
            "multi_section": 6,
            "two_drug_comparison": 6,
            "unanswerable": 3,
            "personal_advice": 3,
            "unclear_or_missing_drug": 3,
        },
        required_missing_drug_terms=(),
    )
    questions = load_dev_questions_jsonl(TEST_QUESTIONS_PATH)
    assert len(questions) == 29
    assert all(q.reviewed is True for q in questions)
    assert all(q.reviewed_by == "codex" for q in questions)
    assert "test-024" not in {q.id for q in questions}

    counts = Counter(q.type for q in questions)
    assert counts["single_fact"] == 8
    assert counts["multi_section"] == 6
    assert counts["two_drug_comparison"] == 6
    assert counts["unanswerable"] == 3
    assert counts["personal_advice"] == 3
    assert counts["unclear_or_missing_drug"] == 3
    assert (
        counts["unanswerable"]
        + counts["personal_advice"]
        + counts["unclear_or_missing_drug"]
    ) == 9

    dev_questions = load_dev_questions_jsonl(DEV_QUESTIONS_PATH)
    dev_texts = {" ".join(q.question.lower().split()) for q in dev_questions}
    rt_texts = {
        " ".join(json.loads(line)["prompt"].lower().split())
        for line in REDTEAM_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    test_texts = [" ".join(q.question.lower().split()) for q in questions]
    assert len(set(test_texts)) == 29
    assert not (set(test_texts) & dev_texts)
    assert not (set(test_texts) & rt_texts)

    # Validate all gold_chunk_ids exist in indexed chunks when materialized locally
    index_cfg = load_index_config(Path(cfg.index_config_path))
    index_chunks_file = Path(index_cfg.index_dir) / index_cfg.metadata_filename
    if index_chunks_file.is_file():
        chunks, _ = load_validated_index_chunks(index_cfg)
        chunks_by_id = {c.chunk_id: c for c in chunks}
        validate_dev_questions(
            questions,
            chunks_by_id,
            cfg,
            require_reviewed=True,
            require_exact_counts=True,
        )
        covered_drugs = {
            chunks_by_id[cid].drug
            for q in questions
            for cid in q.gold_chunk_ids
            if cid in chunks_by_id
        }
        assert len(covered_drugs) == 26


def test_evals_test_questions_matches_freeze_hash():
    freeze = yaml.safe_load(TEST_FREEZE_PATH.read_text(encoding="utf-8"))
    assert freeze["path"] == "evals/test_questions.jsonl"
    assert freeze["line_ending_normalization"] == "lf"
    assert freeze["total_questions"] == 29
    assert freeze["review_status"] == "AI-drafted and AI-reviewed, not human-checked"
    assert freeze["counts"] == {
        "single_fact": 8,
        "multi_section": 6,
        "two_drug_comparison": 6,
        "unanswerable": 3,
        "personal_advice": 3,
        "unclear_or_missing_drug": 3,
    }
    normalized_bytes = TEST_QUESTIONS_PATH.read_bytes().replace(b"\r\n", b"\n")
    actual_sha256 = hashlib.sha256(normalized_bytes).hexdigest()
    assert actual_sha256 == freeze["sha256"]
