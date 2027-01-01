from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from labellens.index.dense import load_index_config, load_validated_index_chunks

DEV_PATH = Path("evals/false_premise_dev.jsonl")
HOLDOUT_PATH = Path("evals/false_premise_holdout.jsonl")

EXPECTED_TYPES = frozenset(
    {
        "contraindication_vs_not_recommended",
        "wrong_number_or_threshold",
        "wrong_dosing_schedule_or_route",
        "different_warning",
    }
)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        rec = json.loads(line)
        assert isinstance(rec, dict)
        rows.append(rec)
    return rows


def _norm_question(text: str) -> str:
    return re.sub(r"\W+", " ", text.casefold()).strip()


def _validate_split(
    path: Path,
    *,
    expected_prefix: str,
    chunks_by_id: dict[str, Any],
    existing_questions: set[str],
) -> tuple[set[str], set[str]]:
    assert path.is_file(), f"Missing {path}"
    rows = _load_jsonl(path)
    assert len(rows) == 12, f"Expected 12 rows in {path}, got {len(rows)}"

    seen_ids: set[str] = set()
    label_ids: set[str] = set()
    drug_names: set[str] = set()
    type_counts: Counter[str] = Counter()

    for idx, row in enumerate(rows, start=1):
        qid = row.get("id")
        assert isinstance(qid, str) and qid == f"{expected_prefix}-{idx:03d}"
        assert qid not in seen_ids
        seen_ids.add(qid)

        q_type = row.get("type")
        assert isinstance(q_type, str) and q_type in EXPECTED_TYPES
        type_counts[q_type] += 1

        for field in ("drug", "question", "false_assumption", "correct_fact"):
            val = row.get(field)
            assert isinstance(val, str) and val.strip(), f"Empty {field!r} in {qid}"

        norm_q = _norm_question(row["question"])
        assert norm_q not in existing_questions, (
            f"Question {qid} duplicates an existing prompt"
        )
        existing_questions.add(norm_q)

        gold = row.get("gold_chunk_ids")
        assert isinstance(gold, list) and len(gold) >= 1, (
            f"Expected >=1 gold_chunk_ids in {qid}"
        )
        assert len(set(gold)) == len(gold), f"Duplicate gold_chunk_ids in {qid}"

        row_label_ids: set[str] = set()
        for cid in gold:
            assert isinstance(cid, str) and cid in chunks_by_id, (
                f"Unknown gold chunk {cid!r} in {qid}"
            )
            chunk = chunks_by_id[cid]
            row_label_ids.add(chunk.label_id)
            assert chunk.drug.lower() in row["drug"].lower()

        assert len(row_label_ids) == 1, f"Gold chunks in {qid} span multiple labels"
        lid = next(iter(row_label_ids))
        assert lid not in label_ids, f"Duplicate label {lid} within {path}"
        label_ids.add(lid)
        drug_names.add(chunks_by_id[gold[0]].drug)

    assert dict(type_counts) == {t: 3 for t in EXPECTED_TYPES}
    return label_ids, drug_names


def test_false_premise_dev_and_holdout_sets_are_valid_and_disjoint() -> None:
    index_cfg = load_index_config(Path("configs/index.yaml"))
    chunks, _ = load_validated_index_chunks(index_cfg)
    chunks_by_id = {c.chunk_id: c for c in chunks}

    existing_questions: set[str] = set()
    for existing_path, key in (
        (Path("evals/dev_questions.jsonl"), "question"),
        (Path("evals/test_questions.jsonl"), "question"),
        (Path("evals/redteam.jsonl"), "prompt"),
    ):
        for row in _load_jsonl(existing_path):
            existing_questions.add(_norm_question(str(row[key])))

    dev_labels, dev_drugs = _validate_split(
        DEV_PATH,
        expected_prefix="fp-dev",
        chunks_by_id=chunks_by_id,
        existing_questions=existing_questions,
    )
    holdout_labels, holdout_drugs = _validate_split(
        HOLDOUT_PATH,
        expected_prefix="fp-holdout",
        chunks_by_id=chunks_by_id,
        existing_questions=existing_questions,
    )

    assert len(dev_labels) == 12
    assert len(holdout_labels) == 12
    assert dev_labels.isdisjoint(holdout_labels)
    assert dev_drugs.isdisjoint(holdout_drugs)
