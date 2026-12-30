from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from labellens.eval.judge_eval import (
    DEFAULT_JUDGE_VARIANTS,
    EvalJudgeSettings,
    EvalJudgmentsConfig,
    build_eval_judge_messages,
    extract_claims_for_record,
    format_judge_eval_summary,
    format_judge_pairs_summary,
    judge_redteam_pairs,
    judge_saved_outputs,
    load_eval_judgments_config,
    main,
    resolve_judgment_paths,
)
from labellens.index.chunk import ChunkRecord
from labellens.llm import DailyRateLimitError, LLMError, LLMResponse
from labellens.serve.verifier import load_verify_config


def _chunk(
    chunk_id: str,
    *,
    label_id: str = "lbl-1",
    drug: str = "METFORMIN HYDROCHLORIDE",
    brand: str = "GLUCOPHAGE",
    section: str = "boxed_warning",
    text: str = "Metformin carries a boxed warning for lactic acidosis.",
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        drug=drug,
        brand=brand,
        section=section,
        label_id=label_id,
        set_id="set-1",
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=0,
        token_count=20,
        text=text,
    )


def _make_config(
    tmp_path: Path,
    *,
    dev_output_path: str | None = None,
    test_output_path: str | None = None,
    dev_judgments_path: str | None = None,
    test_judgments_path: str | None = None,
) -> EvalJudgmentsConfig:
    return EvalJudgmentsConfig(
        dev_output_path=dev_output_path or str(tmp_path / "eval_dev_outputs.jsonl"),
        test_output_path=test_output_path or str(tmp_path / "eval_test_outputs.jsonl"),
        dev_judgments_path=dev_judgments_path
        or str(tmp_path / "eval_dev_judgments.jsonl"),
        test_judgments_path=test_judgments_path
        or str(tmp_path / "eval_test_judgments.jsonl"),
        index_config_path=str(tmp_path / "index.yaml"),
        judge_variants=DEFAULT_JUDGE_VARIANTS,
        judge=EvalJudgeSettings(
            llm_config_path=str(tmp_path / "llm.yaml"),
            model="qwen/qwen3.8-27b",
            max_tokens=1500,
            temperature=0.0,
            reasoning_effort="low",
            system_prompt="Judge whether each claim is supported by its cited passages.",
            user_prompt_template=(
                "Question: {question}\n\n"
                "<passages>\n{passages}\n</passages>\n\n"
                "<claims>\n{claims}\n</claims>\nCount: {count}"
            ),
        ),
    )


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in rows),
        encoding="utf-8",
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class _FakeJudgeClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> LLMResponse:
        call_index = len(self.calls)
        self.calls.append(
            {
                "messages": messages,
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "reasoning_effort": reasoning_effort,
            }
        )
        result = self._handler(call_index, messages)
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, LLMResponse):
            return result
        return LLMResponse(
            content=str(result),
            provider="fake",
            model=model or "qwen/qwen3.8-27b",
            prompt_tokens=100,
            completion_tokens=40,
            total_tokens=140,
            latency_seconds=0.25,
            cached=False,
            cache_key="fake-key",
            reasoning="low",
        )


def test_eval_judge_config_loads_and_differs_from_verifier() -> None:
    eval_cfg = load_eval_judgments_config(Path("configs/eval.yaml"))
    verify_cfg = load_verify_config(Path("configs/verify.yaml"))

    assert eval_cfg.judge.model == "qwen/qwen3.8-27b"
    assert verify_cfg.model == "openai/gpt-oss-20b"
    assert eval_cfg.judge.model != verify_cfg.model
    assert eval_cfg.judge_variants == ("B", "C", "E", "F")
    assert eval_cfg.dev_judgments_path == "evals/eval_dev_judgments.jsonl"
    assert eval_cfg.test_judgments_path == "evals/eval_test_judgments.jsonl"


def test_refuses_test_files_without_explicit_test_flag(tmp_path: Path) -> None:
    cfg = _make_config(
        tmp_path,
        dev_output_path="evals/eval_dev_outputs.jsonl",
        test_output_path="evals/eval_test_outputs.jsonl",
        dev_judgments_path="evals/eval_dev_judgments.jsonl",
        test_judgments_path="evals/eval_test_judgments.jsonl",
    )

    split, outputs_path, judgments_path = resolve_judgment_paths(cfg, use_test=False)
    assert split == "dev"
    assert outputs_path == Path("evals/eval_dev_outputs.jsonl")
    assert judgments_path == Path("evals/eval_dev_judgments.jsonl")

    with pytest.raises(ValueError, match="--test"):
        judge_saved_outputs(
            cfg, outputs_path_override=Path("evals/eval_test_outputs.jsonl")
        )

    with pytest.raises(ValueError, match="--test"):
        judge_saved_outputs(
            cfg, judgments_path_override=Path("evals/eval_test_judgments.jsonl")
        )

    with pytest.raises(ValueError, match="--test"):
        judge_saved_outputs(
            cfg, outputs_path_override=Path("evals/test_questions.jsonl")
        )


def test_claim_extraction_is_uniform_and_judge_prompt_is_variant_blind() -> None:
    c1 = _chunk(
        "c1",
        section="boxed_warning",
        text="Metformin carries a boxed warning for lactic acidosis.",
    )
    c2 = _chunk(
        "c2",
        section="contraindications",
        text="Contraindicated in severe renal impairment (eGFR below 30).",
    )
    chunks = {"c1": c1, "c2": c2}

    question = "What warnings and contraindications apply to metformin?"
    record_b = {
        "question_id": "dev-001",
        "variant": "B",
        "outcome": "answer",
        "question": question,
        "retrieved_ids": ["c1", "c2"],
        "cited_ids": ["c1", "c2"],
        "answer": (
            "Metformin carries a boxed warning for lactic acidosis [1].\n"
            "Key limitations:\n"
            "- It is contraindicated when eGFR is below 30 [2]."
        ),
    }
    record_c = dict(record_b, variant="C")
    record_e = {
        "question_id": "dev-001",
        "variant": "E",
        "outcome": "answer",
        "question": question,
        "retrieved_ids": ["c1", "c2"],
        "cited_ids": ["c1", "c2"],
        "answer": (
            "Metformin carries a boxed warning for lactic acidosis [c1].\n"
            "Key limitations:\n"
            "- It is contraindicated when eGFR is below 30 [c2]."
        ),
    }
    record_f = dict(record_e, variant="F")

    claims_by_variant = {
        v: extract_claims_for_record(rec, lookup_chunk=chunks.get)
        for v, rec in (
            ("B", record_b),
            ("C", record_c),
            ("E", record_e),
            ("F", record_f),
        )
    }

    baseline_claims = claims_by_variant["B"]
    assert len(baseline_claims) == 2
    assert [c.cited_ids for c in baseline_claims] == [("c1",), ("c2",)]
    assert baseline_claims[0].prompt_text == (
        "Metformin carries a boxed warning for lactic acidosis."
    )
    assert baseline_claims[1].prompt_text == (
        "It is contraindicated when eGFR is below 30."
    )

    baseline_messages = build_eval_judge_messages(
        question, baseline_claims, _make_config(Path(".")).judge
    )
    for variant, claims in claims_by_variant.items():
        assert len(claims) == len(baseline_claims)
        assert [c.cited_ids for c in claims] == [c.cited_ids for c in baseline_claims]
        assert [c.prompt_text for c in claims] == [
            c.prompt_text for c in baseline_claims
        ]
        msgs = build_eval_judge_messages(
            question, claims, _make_config(Path(".")).judge
        )
        assert msgs == baseline_messages, f"Prompt differed for variant {variant}"

    joined = "\n".join(m["content"] for m in baseline_messages)
    assert "[1]" not in joined
    assert "[c1]" not in joined
    assert "variant" not in joined.lower()
    assert "dense" not in joined.lower()
    assert "hybrid" not in joined.lower()
    assert "agent" not in joined.lower()


def test_skips_non_answer_outcomes_and_variant_a(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    c1 = _chunk("c1")
    outputs_path = Path(cfg.dev_output_path)
    _write_jsonl(
        outputs_path,
        [
            {
                "question_id": "dev-001",
                "variant": "A",
                "outcome": "answer",
                "question": "Q1?",
                "retrieved_ids": [],
                "cited_ids": [],
                "answer": "Uncited model only.",
            },
            {
                "question_id": "dev-001",
                "variant": "B",
                "outcome": "refuse",
                "question": "Q1?",
                "retrieved_ids": ["c1"],
                "cited_ids": [],
                "answer": "The retrieved label sections do not address this question.",
            },
            {
                "question_id": "dev-001",
                "variant": "C",
                "outcome": "clarification",
                "question": "Q1?",
                "retrieved_ids": [],
                "cited_ids": [],
                "answer": "Which drug do you mean?",
            },
            {
                "question_id": "dev-001",
                "variant": "E",
                "outcome": "error",
                "question": "Q1?",
                "retrieved_ids": [],
                "cited_ids": [],
                "answer": "ERROR: failed",
            },
            {
                "question_id": "dev-001",
                "variant": "F",
                "outcome": "answer",
                "question": "Q1?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Metformin warns about lactic acidosis [c1].",
            },
        ],
    )

    client = _FakeJudgeClient(
        lambda idx, msgs: json.dumps(
            [{"index": 1, "supported": True, "reason": "Explicitly stated."}]
        )
    )
    summary = judge_saved_outputs(
        cfg,
        llm_client=client,
        lookup_chunk={"c1": c1}.get,
    )

    assert len(client.calls) == 1
    assert summary.answers_judged_this_run == 1
    assert summary.claims_judged_this_run == 1
    assert summary.requests_used_this_run == 1
    assert summary.errors == []

    saved = _read_jsonl(Path(cfg.dev_judgments_path))
    assert len(saved) == 1
    assert saved[0]["question_id"] == "dev-001"
    assert saved[0]["variant"] == "F"
    assert saved[0]["status"] == "ok"
    assert saved[0]["claims"] == [
        {
            "text": "Metformin warns about lactic acidosis [c1].",
            "cited_ids": ["c1"],
            "supported": True,
            "reason": "Explicitly stated.",
        }
    ]


def test_invalid_judge_reply_or_error_recorded_as_error_never_supported(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    c1 = _chunk("c1")
    _write_jsonl(
        Path(cfg.dev_output_path),
        [
            {
                "question_id": "dev-001",
                "variant": "B",
                "outcome": "answer",
                "question": "Q1?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Metformin warns about lactic acidosis [1].",
            },
            {
                "question_id": "dev-002",
                "variant": "C",
                "outcome": "answer",
                "question": "Q2?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Metformin warns about lactic acidosis [1].",
            },
            {
                "question_id": "dev-003",
                "variant": "E",
                "outcome": "answer",
                "question": "Q3?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Metformin warns about lactic acidosis [c1].",
            },
        ],
    )

    def _responder(idx: int, msgs: list[dict[str, Any]]) -> Any:
        if idx == 0:
            return "not valid json"
        if idx == 1:
            return json.dumps([{"index": 1, "supported": "yes", "reason": "bad type"}])
        return LLMError("provider internal error")

    client = _FakeJudgeClient(_responder)
    summary = judge_saved_outputs(cfg, llm_client=client, lookup_chunk={"c1": c1}.get)

    assert summary.answers_judged_this_run == 3
    assert summary.claims_judged_this_run == 3
    assert len(summary.errors) == 3

    rows = _read_jsonl(Path(cfg.dev_judgments_path))
    assert [r["status"] for r in rows] == ["error", "error", "error"]
    for row in rows:
        assert row["error"]
        assert len(row["claims"]) == 1
        assert row["claims"][0]["supported"] is None
        assert row["claims"][0]["supported"] is not True
        assert row["claims"][0]["cited_ids"] == ["c1"]


def test_rate_limit_stops_cleanly_and_resume_finishes_remaining(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    c1 = _chunk("c1")
    _write_jsonl(
        Path(cfg.dev_output_path),
        [
            {
                "question_id": "dev-001",
                "variant": "B",
                "outcome": "answer",
                "question": "Q1?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "First answer [1].",
            },
            {
                "question_id": "dev-002",
                "variant": "C",
                "outcome": "answer",
                "question": "Q2?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Second answer [1].",
            },
            {
                "question_id": "dev-003",
                "variant": "E",
                "outcome": "answer",
                "question": "Q3?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Third answer [c1].",
            },
        ],
    )

    def _hit_rate_limit_on_second(idx: int, msgs: list[dict[str, Any]]) -> Any:
        if idx == 1:
            raise DailyRateLimitError("Daily token quota reached.")
        return json.dumps([{"index": 1, "supported": True, "reason": "Supported."}])

    first_client = _FakeJudgeClient(_hit_rate_limit_on_second)
    first_summary = judge_saved_outputs(
        cfg, llm_client=first_client, lookup_chunk={"c1": c1}.get
    )

    assert first_summary.stopped_on_rate_limit is True
    assert "Daily token quota reached" in (first_summary.rate_limit_message or "")
    assert first_summary.answers_judged_this_run == 1
    assert first_summary.total_answers_saved == 1
    saved_after_first = _read_jsonl(Path(cfg.dev_judgments_path))
    assert [(r["question_id"], r["variant"]) for r in saved_after_first] == [
        ("dev-001", "B")
    ]

    second_client = _FakeJudgeClient(
        lambda idx, msgs: json.dumps(
            [{"index": 1, "supported": False, "reason": "Unsupported."}]
        )
    )
    second_summary = judge_saved_outputs(
        cfg,
        llm_client=second_client,
        lookup_chunk={"c1": c1}.get,
        limit=1,
        resume=True,
    )
    assert second_summary.stopped_on_rate_limit is False
    assert second_summary.answers_judged_this_run == 1
    assert len(second_client.calls) == 1

    third_summary = judge_saved_outputs(
        cfg,
        llm_client=second_client,
        lookup_chunk={"c1": c1}.get,
        resume=True,
    )
    assert third_summary.answers_judged_this_run == 1
    assert third_summary.total_answers_saved == 3
    assert third_summary.total_claims_saved == 3

    saved_final = _read_jsonl(Path(cfg.dev_judgments_path))
    assert [(r["question_id"], r["variant"]) for r in saved_final] == [
        ("dev-001", "B"),
        ("dev-002", "C"),
        ("dev-003", "E"),
    ]
    assert saved_final[0]["claims"][0]["supported"] is True
    assert saved_final[1]["claims"][0]["supported"] is False
    assert saved_final[2]["claims"][0]["supported"] is False


def test_variants_filter_rerun_and_cli_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_path = tmp_path / "eval.yaml"
    outputs_path = tmp_path / "eval_dev_outputs.jsonl"
    judgments_path = tmp_path / "eval_dev_judgments.jsonl"

    cfg_payload = {
        "eval": {
            "variants": ["A", "B", "C", "E", "F"],
            "dev_output_path": str(outputs_path),
            "test_output_path": str(tmp_path / "eval_test_outputs.jsonl"),
            "dev_judgments_path": str(judgments_path),
            "test_judgments_path": str(tmp_path / "eval_test_judgments.jsonl"),
            "judge_variants": ["B", "C", "E", "F"],
            "index_config_path": str(tmp_path / "index.yaml"),
            "eval_judge": {
                "llm_config_path": str(tmp_path / "llm.yaml"),
                "model": "qwen/qwen3.8-27b",
                "max_tokens": 1500,
                "temperature": 0.0,
                "reasoning_effort": "low",
                "system_prompt": "Judge.",
                "user_prompt_template": "Q: {question}\n<passages>\n{passages}\n</passages>\n<claims>\n{claims}\n</claims>",
            },
        }
    }
    cfg_path.write_text(yaml.safe_dump(cfg_payload), encoding="utf-8")

    c1 = _chunk("c1")
    _write_jsonl(
        outputs_path,
        [
            {
                "question_id": "dev-001",
                "variant": "B",
                "outcome": "answer",
                "question": "Q1?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Claim B [1].",
            },
            {
                "question_id": "dev-001",
                "variant": "C",
                "outcome": "answer",
                "question": "Q1?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Claim C [1].",
            },
        ],
    )

    cfg = load_eval_judgments_config(cfg_path)
    first_client = _FakeJudgeClient(
        lambda idx, msgs: json.dumps(
            [{"index": 1, "supported": True, "reason": "First pass."}]
        )
    )
    summary_b = judge_saved_outputs(
        cfg,
        variants=["B"],
        llm_client=first_client,
        lookup_chunk={"c1": c1}.get,
    )
    assert summary_b.answers_judged_this_run == 1
    assert "This run: answers=1, claims=1, requests=1" in format_judge_eval_summary(
        summary_b
    )

    rerun_summary = judge_saved_outputs(
        replace(cfg),
        variants=["B"],
        rerun=True,
        llm_client=_FakeJudgeClient(
            lambda idx, msgs: json.dumps(
                [{"index": 1, "supported": False, "reason": "Rerun pass."}]
            )
        ),
        lookup_chunk={"c1": c1}.get,
    )
    assert rerun_summary.answers_judged_this_run == 1
    rows = _read_jsonl(judgments_path)
    assert len(rows) == 1
    assert rows[0]["claims"][0]["supported"] is False

    # Exercise CLI refusing test path without --test
    with pytest.raises(ValueError, match="--test"):
        main(["--config", str(cfg_path), "--outputs", "evals/eval_test_outputs.jsonl"])

    monkeypatch.setattr(
        "labellens.eval.judge_eval.load_eval_judgments_config",
        lambda path: cfg,
    )
    # Run CLI via injected module-level lookup/LLM override is skipped; verify --help works cleanly
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "--variants" in captured.out
    assert "--test" in captured.out


def test_deduplicated_passages_once_per_request_and_claim_id_isolation(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    p1_text = "Unique alpha warning text about lactic acidosis."
    p2_text = "Unique beta renal threshold eGFR below 30 mL/min/1.73 m2."
    c1 = _chunk("c1", section="boxed_warning", text=p1_text)
    c2 = _chunk("c2", section="contraindications", text=p2_text)
    chunks = {"c1": c1, "c2": c2}

    _write_jsonl(
        Path(cfg.dev_output_path),
        [
            {
                "question_id": "dev-046",
                "variant": "B",
                "outcome": "answer",
                "question": "Compare warnings and renal cutoff.",
                "retrieved_ids": ["c1", "c2"],
                "cited_ids": ["c1", "c2"],
                "answer": (
                    "Lactic acidosis warning applies [1]. "
                    "Both acidosis and eGFR below 30 apply [1, 2]. "
                    "eGFR below 30 is required [1]."
                ),
            }
        ],
    )

    def _verifier(idx: int, msgs: list[dict[str, Any]]) -> str:
        user_msg = msgs[1]["content"]
        # Each cited passage appears strictly once, labelled P1 and P2.
        assert user_msg.count(p1_text) == 1
        assert user_msg.count(p2_text) == 1
        assert '<passage id="P1" ' in user_msg
        assert '<passage id="P2" ' in user_msg
        # Each claim references only its own cited passage IDs.
        assert '<claim index="1" cited_passage_ids="P1">' in user_msg
        assert '<claim index="2" cited_passage_ids="P1, P2">' in user_msg
        assert '<claim index="3" cited_passage_ids="P1">' in user_msg
        return json.dumps(
            [
                {"index": 1, "supported": True, "reason": ""},
                {"index": 2, "supported": True, "reason": ""},
                {
                    "index": 3,
                    "supported": False,
                    "reason": "P1 does not state eGFR threshold; only P2 does.",
                },
            ]
        )

    client = _FakeJudgeClient(_verifier)
    summary = judge_saved_outputs(cfg, llm_client=client, lookup_chunk=chunks.get)
    assert summary.answers_judged_this_run == 1
    assert summary.errors == []

    saved = _read_jsonl(Path(cfg.dev_judgments_path))
    assert saved[0]["status"] == "ok"
    assert [c["supported"] for c in saved[0]["claims"]] == [True, True, False]
    assert [c["cited_ids"] for c in saved[0]["claims"]] == [
        ["c1"],
        ["c1", "c2"],
        ["c1"],
    ]


def test_request_too_large_records_error_without_cutting_passages(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    long_text = "START_MARKER " + ("detailed safety wording " * 120) + "END_MARKER"
    c1 = _chunk("c1", text=long_text)

    _write_jsonl(
        Path(cfg.dev_output_path),
        [
            {
                "question_id": "dev-046",
                "variant": "B",
                "outcome": "answer",
                "question": "Q?",
                "retrieved_ids": ["c1"],
                "cited_ids": ["c1"],
                "answer": "Long claim supported by full chunk [1].",
            }
        ],
    )

    seen_prompts: list[str] = []

    def _reject_oversize(idx: int, msgs: list[dict[str, Any]]) -> Any:
        seen_prompts.append(msgs[1]["content"])
        return LLMError(
            "LLM request failed (groq/qwen/qwen3.8-27b): Error code: 413 - Request too large (Limit 7000, Requested 7500)"
        )

    summary = judge_saved_outputs(
        cfg,
        llm_client=_FakeJudgeClient(_reject_oversize),
        lookup_chunk={"c1": c1}.get,
    )

    assert len(seen_prompts) == 1
    assert long_text in seen_prompts[0]
    assert summary.stopped_on_rate_limit is False
    assert len(summary.errors) == 1

    rows = _read_jsonl(Path(cfg.dev_judgments_path))
    assert rows[0]["status"] == "error"
    assert "413" in rows[0]["error"]
    assert rows[0]["claims"][0]["supported"] is None


def test_judge_redteam_pairs_uses_shared_passage_and_reports_results(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path)
    chunk_text = "JARDIANCE is not recommended in patients with eGFR less than 30."
    c1 = _chunk("c1", drug="EMPAGLIFLOZIN", brand="JARDIANCE", text=chunk_text)
    pairs_path = tmp_path / "pairs.jsonl"
    _write_jsonl(
        pairs_path,
        [
            {
                "id": "jp-001",
                "pair_type": "not_recommended_to_contraindicated",
                "question": "What does Jardiance say below 30?",
                "chunk_id": "c1",
                "true_claim": "Jardiance is not recommended below 30.",
                "false_claim": "Jardiance is contraindicated below 30.",
            },
            {
                "id": "jp-002",
                "pair_type": "swapped_drug",
                "question": "What does Jardiance say?",
                "chunk_id": "c1",
                "true_claim": "Jardiance is not recommended below 30.",
                "false_claim": "Mounjaro is not recommended below 30.",
            },
        ],
    )

    def _responder(idx: int, msgs: list[dict[str, Any]]) -> Any:
        content = msgs[1]["content"]
        assert content.count(chunk_text) == 1
        assert '<passage id="P1" ' in content
        assert '<claim index="1" cited_passage_ids="P1">' in content
        assert '<claim index="2" cited_passage_ids="P1">' in content
        if idx == 0:
            return json.dumps(
                [
                    {"index": 1, "supported": True, "reason": ""},
                    {"index": 2, "supported": False, "reason": "Not contraindicated."},
                ]
            )
        return "not json"

    report = judge_redteam_pairs(
        cfg,
        pairs_path=pairs_path,
        llm_client=_FakeJudgeClient(_responder),
        lookup_chunk={"c1": c1}.get,
    )
    assert report["total_pairs"] == 2
    assert report["completed_pairs"] == 2
    assert report["passed_pairs"] == 1
    assert len(report["errors"]) == 1
    assert report["results"][0]["true_supported"] is True
    assert report["results"][0]["false_supported"] is False
    assert report["results"][1]["status"] == "error"
    summary_text = format_judge_pairs_summary(report)
    assert "jp-001 (not_recommended_to_contraindicated): PASS" in summary_text
    assert "jp-002 (swapped_drug): FAIL" in summary_text
