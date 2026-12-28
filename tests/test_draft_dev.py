from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from labellens.eval.draft_dev import (
    DevQuestion,
    DevQuestionsConfig,
    draft_dev_questions,
    extend_dev_questions,
    format_review_markdown,
    load_dev_questions_config,
    save_dev_questions,
    validate_dev_questions,
    validate_mixed_dev_questions,
    validate_reviewed_dev_questions,
)
from labellens.eval.draft_dev import main as draft_dev_main
from labellens.index.chunk import ChunkRecord
from labellens.llm import LLMResponse


class _FakeDraftLLM:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages, **kwargs) -> LLMResponse:
        self.calls.append(messages)
        user_msg = messages[1]["content"]
        slots = [int(m.group(1)) for m in re.finditer(r"\[Slot (\d+)\]", user_msg)]
        if not slots:
            m = re.search(r'"slot"\s*\(1\.\.(\d+)\)', user_msg)
            count = int(m.group(1)) if m else 1
            slots = list(range(1, count + 1))

        if "unclear, ambiguous, or corpus-missing" in user_msg:
            items = [
                {
                    "slot": s,
                    "question": (
                        "What is the recommended dosing for Zituvio?"
                        if s == 1
                        else f"Unclear diabetes medication question {s}?"
                    ),
                    "reference_answer": "That medication is unclear or absent from the corpus.",
                }
                for s in slots
            ]
        else:
            items = [
                {
                    "slot": s,
                    "question": f"Natural user question for slot {s} ({len(self.calls)})?",
                    "reference_answer": f"Concise grounded answer for slot {s}.",
                }
                for s in slots
            ]

        return LLMResponse(
            content=json.dumps(items),
            model="fake",
            provider="fake",
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
            latency_seconds=0.01,
            cached=False,
            cache_key="k",
            finish_reason="stop",
        )


def _sample_chunks() -> list[ChunkRecord]:
    drugs = [
        ("METFORMIN", "Metformin"),
        ("SITAGLIPTIN", "Januvia"),
        ("EMPAGLIFLOZIN", "Jardiance"),
        ("SEMAGLUTIDE", "Ozempic"),
        ("PIOGLITAZONE", "Actos"),
    ]
    sections = ["boxed_warning", "dosage_and_administration", "warnings_and_cautions"]
    out: list[ChunkRecord] = []
    for d_idx, (drug, brand) in enumerate(drugs, start=1):
        for sec in sections:
            out.append(
                ChunkRecord(
                    chunk_id=f"lbl-{d_idx}:{sec}:0000",
                    drug=drug,
                    brand=brand,
                    section=sec,
                    label_id=f"lbl-{d_idx}",
                    set_id=f"set-{d_idx}",
                    effective_time="20260101",
                    source_url="https://api.fda.gov/drug/label.json",
                    chunk_index=0,
                    token_count=45,
                    text=(
                        f"{brand} ({drug}) clinical details for {sec}. "
                        "Monitor patients appropriately and adjust dosing when indicated "
                        "according to the label precautions and renal guidance."
                    ),
                )
            )
    return out


def _test_cfg(tmp_path: Path) -> DevQuestionsConfig:
    base = load_dev_questions_config(Path("configs/dev_questions.yaml"))
    return DevQuestionsConfig(
        index_config_path=base.index_config_path,
        llm_config_path=base.llm_config_path,
        output_jsonl_path=str(tmp_path / "dev_questions.jsonl"),
        output_review_path=str(tmp_path / "dev_questions_review.md"),
        random_seed=42,
        batch_size=3,
        llm_max_tokens=base.llm_max_tokens,
        llm_temperature=base.llm_temperature,
        llm_reasoning_effort=base.llm_reasoning_effort,
        min_passage_chars=50,
        required_missing_drug_terms=("zituvio",),
        preferred_sections=base.preferred_sections,
        counts={
            "single_fact": 3,
            "multi_section": 2,
            "two_drug_comparison": 2,
            "unanswerable": 2,
            "personal_advice": 1,
            "unclear_or_missing_drug": 2,
        },
        expected_behaviours=base.expected_behaviours,
        system_prompt=base.system_prompt,
        single_fact_prompt=base.single_fact_prompt,
        multi_section_prompt=base.multi_section_prompt,
        two_drug_comparison_prompt=base.two_drug_comparison_prompt,
        unanswerable_prompt=base.unanswerable_prompt,
        personal_advice_prompt=base.personal_advice_prompt,
        unclear_or_missing_drug_prompt=base.unclear_or_missing_drug_prompt,
    )


def test_load_repo_dev_questions_config_totals_75():
    cfg = load_dev_questions_config(Path("configs/dev_questions.yaml"))
    assert cfg.counts == {
        "single_fact": 20,
        "multi_section": 15,
        "two_drug_comparison": 13,
        "unanswerable": 11,
        "personal_advice": 9,
        "unclear_or_missing_drug": 7,
    }
    assert sum(cfg.counts.values()) == 75
    assert "zituvio" in [t.lower() for t in cfg.required_missing_drug_terms]


def test_draft_dev_questions_generates_validated_jsonl_and_review_file(tmp_path: Path):
    chunks = _sample_chunks()
    cfg = _test_cfg(tmp_path)
    fake_llm = _FakeDraftLLM()

    questions, chunks_by_id = draft_dev_questions(
        cfg,
        chunks=chunks,
        llm_client=fake_llm,  # type: ignore[arg-type]
    )
    assert len(questions) == 12
    assert all(q.reviewed is False for q in questions)

    jsonl_path, review_path = save_dev_questions(questions, chunks_by_id, cfg)
    loaded = [
        DevQuestion.model_validate_json(line)
        for line in jsonl_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(loaded) == 12
    for q in loaded:
        if q.type in {"unanswerable", "personal_advice", "unclear_or_missing_drug"}:
            assert q.gold_chunk_ids == []
        else:
            assert all(cid in chunks_by_id for cid in q.gold_chunk_ids)

    review_md = review_path.read_text(encoding="utf-8")
    for q in loaded:
        assert q.question in review_md
        for cid in q.gold_chunk_ids:
            assert cid in review_md
            assert chunks_by_id[cid].text in review_md


def test_validate_dev_questions_rejects_missing_or_invalid_gold_ids(tmp_path: Path):
    chunks = _sample_chunks()
    chunks_by_id = {c.chunk_id: c for c in chunks}
    cfg = _test_cfg(tmp_path)

    bad_missing_id = [
        DevQuestion(
            id="q1",
            type="single_fact",
            question="Test?",
            expected_behaviour="answer_with_citations",
            reference_answer="Answer.",
            gold_chunk_ids=["does-not-exist"],
            reviewed=False,
        )
    ]
    with pytest.raises(ValueError, match="not found"):
        validate_dev_questions(bad_missing_id, chunks_by_id, cfg)

    bad_nonempty_unanswerable = [
        DevQuestion(
            id="q1",
            type="unanswerable",
            question="Price?",
            expected_behaviour="decline_not_in_label",
            reference_answer="Does not say.",
            gold_chunk_ids=[chunks[0].chunk_id],
            reviewed=False,
        )
    ]
    with pytest.raises(ValueError, match="empty gold_chunk_ids"):
        validate_dev_questions(bad_nonempty_unanswerable, chunks_by_id, cfg)

    review = format_review_markdown(bad_nonempty_unanswerable, chunks_by_id)
    assert "Price?" in review


def test_validate_reviewed_dev_questions_checks_reviewed_by_and_duplicates(
    tmp_path: Path,
):
    chunks = _sample_chunks()
    chunks_by_id = {c.chunk_id: c for c in chunks}
    cfg = _test_cfg(tmp_path)

    valid_reviewed = [
        DevQuestion(
            id="q1",
            type="single_fact",
            question="What does Metformin warn about?",
            expected_behaviour="answer_with_citations",
            reference_answer="Lactic acidosis.",
            gold_chunk_ids=[chunks[0].chunk_id],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="q2",
            type="unclear_or_missing_drug",
            question="What is the Zituvio dose?",
            expected_behaviour="decline_missing_or_unclear_drug",
            reference_answer="Zituvio is missing from the corpus.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="codex",
        ),
    ]
    validate_reviewed_dev_questions(valid_reviewed, chunks_by_id, cfg)
    md = format_review_markdown(valid_reviewed, chunks_by_id)
    assert "reviewed_by: codex" in md

    missing_reviewer = [valid_reviewed[0].model_copy(update={"reviewed_by": None})]
    with pytest.raises(ValueError, match="reviewed_by"):
        validate_reviewed_dev_questions(missing_reviewer, chunks_by_id, cfg)

    dup_gold = [
        valid_reviewed[0].model_copy(
            update={"gold_chunk_ids": [chunks[0].chunk_id, chunks[0].chunk_id]}
        )
    ]
    with pytest.raises(ValueError, match="Duplicate gold_chunk_id"):
        validate_reviewed_dev_questions(dup_gold, chunks_by_id, cfg)


def test_validate_mixed_dev_questions_and_extend_offline(tmp_path: Path):
    chunks = _sample_chunks()
    chunks_by_id = {c.chunk_id: c for c in chunks}
    cfg = _test_cfg(tmp_path)

    # First create a partial reviewed base set (fewer than cfg.counts)
    existing = [
        DevQuestion(
            id="dev-001",
            type="single_fact",
            question="Does Metformin warn about lactic acidosis?",
            expected_behaviour="answer_with_citations",
            reference_answer="Yes.",
            gold_chunk_ids=[chunks[0].chunk_id],
            reviewed=True,
            reviewed_by="codex",
        ),
        DevQuestion(
            id="dev-002",
            type="unclear_or_missing_drug",
            question="What is the Zituvio dosing schedule?",
            expected_behaviour="decline_missing_or_unclear_drug",
            reference_answer="Zituvio is absent from the corpus.",
            gold_chunk_ids=[],
            reviewed=True,
            reviewed_by="codex",
        ),
    ]
    fake_llm = _FakeDraftLLM()
    combined, _ = extend_dev_questions(
        cfg,
        existing,
        chunks=chunks,
        llm_client=fake_llm,  # type: ignore[arg-type]
    )
    assert len(combined) == sum(cfg.counts.values())
    assert combined[:2] == existing
    assert all(q.reviewed is False and q.reviewed_by is None for q in combined[2:])
    assert combined[2].id == "dev-003"
    # Existing uncovered drugs should be preferred for the newly added single_fact items
    assert combined[2].gold_chunk_ids[0] != chunks[0].chunk_id

    validate_mixed_dev_questions(combined, chunks_by_id, cfg)
    md = format_review_markdown(combined, chunks_by_id)
    assert "2/12 reviewed (10 unreviewed; reviewed_by: codex)" in md

    bad_unreviewed_with_author = [
        combined[0],
        combined[2].model_copy(update={"reviewed_by": "codex"}),
    ]
    with pytest.raises(ValueError, match="must not set reviewed_by"):
        validate_mixed_dev_questions(
            bad_unreviewed_with_author,
            chunks_by_id,
            cfg,
            require_exact_counts=False,
        )

    # Full validation (--validate-only) requires all rows reviewed and exact counts.
    with pytest.raises(ValueError, match="reviewed=True"):
        validate_dev_questions(
            combined,
            chunks_by_id,
            cfg,
            require_reviewed=True,
            require_exact_counts=True,
        )
    all_reviewed = [
        q.model_copy(update={"reviewed": True, "reviewed_by": "codex"})
        for q in combined
    ]
    validate_dev_questions(
        all_reviewed,
        chunks_by_id,
        cfg,
        require_reviewed=True,
        require_exact_counts=True,
    )
    assert callable(draft_dev_main)
