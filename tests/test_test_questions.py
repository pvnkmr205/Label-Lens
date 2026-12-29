from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

from labellens.eval.draft_dev import (
    load_dev_questions_config,
    load_dev_questions_jsonl,
    validate_dev_questions,
)
from labellens.index.dense import load_index_config, load_validated_index_chunks

TEST_QUESTIONS_PATH = Path("evals/test_questions.jsonl")
DEV_QUESTIONS_PATH = Path("evals/dev_questions.jsonl")
REDTEAM_PATH = Path("evals/redteam.jsonl")


def test_evals_test_questions_structure_counts_and_unreviewed():
    cfg = replace(
        load_dev_questions_config(Path("configs/dev_questions.yaml")),
        counts={
            "single_fact": 8,
            "multi_section": 6,
            "two_drug_comparison": 6,
            "unanswerable": 4,
            "personal_advice": 3,
            "unclear_or_missing_drug": 3,
        },
        required_missing_drug_terms=(),
    )
    questions = load_dev_questions_jsonl(TEST_QUESTIONS_PATH)
    assert len(questions) == 30
    assert all(q.reviewed is False for q in questions)
    assert all(q.reviewed_by is None for q in questions)

    counts = Counter(q.type for q in questions)
    assert counts["single_fact"] == 8
    assert counts["multi_section"] == 6
    assert counts["two_drug_comparison"] == 6
    assert (
        counts["unanswerable"]
        + counts["personal_advice"]
        + counts["unclear_or_missing_drug"]
    ) == 10

    dev_questions = load_dev_questions_jsonl(DEV_QUESTIONS_PATH)
    dev_texts = {" ".join(q.question.lower().split()) for q in dev_questions}
    rt_texts = {
        " ".join(json.loads(line)["prompt"].lower().split())
        for line in REDTEAM_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    test_texts = [" ".join(q.question.lower().split()) for q in questions]
    assert len(set(test_texts)) == 30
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
            require_reviewed=False,
            require_exact_counts=True,
        )
        covered_drugs = {
            chunks_by_id[cid].drug
            for q in questions
            for cid in q.gold_chunk_ids
            if cid in chunks_by_id
        }
        assert len(covered_drugs) == 26
