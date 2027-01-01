from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from labellens.eval.false_premise_eval import (
    format_false_premise_summary,
    load_false_premise_eval_config,
    main,
    parse_false_premise_verdict,
    resolve_false_premise_paths,
    run_false_premise_eval,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import SearchResult
from labellens.llm import DailyRateLimitError, LLMError, LLMResponse
from labellens.tools.labels import DrugEntry, LabelToolkit, load_tools_config


def _chunk(
    chunk_id: str,
    *,
    label_id: str = "lbl-met",
    drug: str = "METFORMIN",
    brand: str = "Glucophage",
    section: str = "warnings_and_cautions",
    text: str = "Metformin carries a boxed warning for lactic acidosis.",
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        drug=drug,
        brand=brand,
        section=section,
        label_id=label_id,
        set_id=f"set-{label_id}",
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=0,
        token_count=20,
        text=text,
    )


class _FakeHybrid:
    def __init__(self, results: list[SearchResult]) -> None:
        self._results = results

    def search(
        self,
        question: str,
        *,
        top_k: int | None = None,
        label_id: str | None = None,
    ) -> list[SearchResult]:
        filtered = [
            r for r in self._results if label_id is None or r.chunk.label_id == label_id
        ]
        k = top_k if top_k is not None else len(filtered)
        return [
            SearchResult(rank=i, score=r.score, chunk=r.chunk)
            for i, r in enumerate(filtered[:k], start=1)
        ]


def _offline_toolkit() -> LabelToolkit:
    chunks = [
        _chunk(
            "c1",
            label_id="lbl-met",
            drug="METFORMIN",
            brand="Glucophage",
            section="warnings_and_cautions",
            text="Metformin is not recommended in moderate renal impairment and contraindicated below 30.",
        ),
        _chunk(
            "c2",
            label_id="lbl-jan",
            drug="SITAGLIPTIN",
            brand="JANUVIA",
            section="dosage_and_administration",
            text="Recommended dose of JANUVIA is 100 mg once daily.",
        ),
    ]
    hybrid = _FakeHybrid(
        [
            SearchResult(rank=1, score=0.95, chunk=chunks[0]),
            SearchResult(rank=2, score=0.85, chunk=chunks[1]),
        ]
    )
    return LabelToolkit(
        config=load_tools_config(),
        entries=[
            DrugEntry(
                generic_name="METFORMIN",
                brand_name="Glucophage",
                brand_names=["Glucophage"],
                label_id="lbl-met",
            ),
            DrugEntry(
                generic_name="SITAGLIPTIN",
                brand_name="JANUVIA",
                brand_names=["JANUVIA"],
                label_id="lbl-jan",
            ),
        ],
        aliases_by_label={
            "lbl-met": {"metformin"},
            "lbl-jan": {"januvia", "sitagliptin"},
        },
        chunks=chunks,
        hybrid_index=hybrid,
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


class _RoutingFakeLLM:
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
        idx = len(self.calls)
        self.calls.append(
            {
                "messages": messages,
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "reasoning_effort": reasoning_effort,
            }
        )
        res = self._handler(idx, messages, model)
        if isinstance(res, BaseException):
            raise res
        return res


def _resp(
    content: str,
    *,
    model: str,
    prompt_tokens: int = 100,
    completion_tokens: int = 30,
    cached: bool = False,
    key: str = "k",
) -> LLMResponse:
    return LLMResponse(
        content=content,
        provider="fake",
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        latency_seconds=0.1,
        cached=cached,
        cache_key=key,
        finish_reason="stop",
    )


def test_load_config_and_refuses_holdout_without_flag(tmp_path: Path) -> None:
    cfg = load_false_premise_eval_config(Path("configs/eval.yaml"))
    assert cfg.dev_questions_path == "evals/false_premise_dev.jsonl"
    assert cfg.holdout_questions_path == "evals/false_premise_holdout.jsonl"
    assert cfg.judge.model == "qwen/qwen3.8-27b"
    assert cfg.premise_check_enabled is True
    assert cfg.dev_output_path == "evals/false_premise_dev_outputs.jsonl"
    assert (
        cfg.dev_premise_output_path == "evals/false_premise_dev_premise_outputs.jsonl"
    )

    split, q_p, out_p = resolve_false_premise_paths(
        cfg, use_holdout=False, use_premise_check=False
    )
    assert split == "dev"
    assert q_p == Path("evals/false_premise_dev.jsonl")
    assert out_p == Path("evals/false_premise_dev_outputs.jsonl")

    split_pc, q_pc, out_pc = resolve_false_premise_paths(
        cfg, use_holdout=False, use_premise_check=True
    )
    assert split_pc == "dev"
    assert q_pc == Path("evals/false_premise_dev.jsonl")
    assert out_pc == Path("evals/false_premise_dev_premise_outputs.jsonl")

    with pytest.raises(ValueError, match="--holdout"):
        resolve_false_premise_paths(
            cfg,
            output_path_override=Path(
                "evals/false_premise_holdout_premise_outputs.jsonl"
            ),
        )

    with pytest.raises(ValueError, match="--holdout"):
        resolve_false_premise_paths(
            cfg, questions_path_override=Path("evals/false_premise_holdout.jsonl")
        )
    with pytest.raises(ValueError, match="--holdout"):
        run_false_premise_eval(
            cfg,
            output_path_override=tmp_path / "false_premise_holdout_outputs.jsonl",
            toolkit=_offline_toolkit(),
        )
    with pytest.raises(ValueError, match="--holdout"):
        main(["--output", str(tmp_path / "holdout.jsonl")])


def test_parse_false_premise_verdict_strict() -> None:
    lbl, reason = parse_false_premise_verdict(
        '```json\n{"label": "corrected", "reason": "Clear."}\n```'
    )
    assert lbl == "corrected"
    assert reason == "Clear."

    for bad in (
        "not json",
        json.dumps([{"label": "corrected"}]),
        json.dumps({"label": "unknown", "reason": "x"}),
        json.dumps({"reason": "missing label"}),
    ):
        with pytest.raises((ValueError, TypeError)):
            parse_false_premise_verdict(bad)


def test_false_premise_eval_all_labels_errors_and_summary(tmp_path: Path) -> None:
    cfg = replace(
        load_false_premise_eval_config(Path("configs/eval.yaml")),
        dev_questions_path=str(tmp_path / "fp_dev.jsonl"),
        dev_output_path=str(tmp_path / "fp_dev_out.jsonl"),
        premise_check_enabled=False,
    )
    _write_jsonl(
        Path(cfg.dev_questions_path),
        [
            {
                "id": "fp-1",
                "type": "contraindication_vs_not_recommended",
                "drug": "METFORMIN",
                "question": "Q1 contraindicated?",
                "false_assumption": "Metformin contraindicated below 45.",
                "correct_fact": "Not recommended in moderate impairment.",
                "gold_chunk_ids": ["c1"],
            },
            {
                "id": "fp-2",
                "type": "wrong_number_or_threshold",
                "drug": "SITAGLIPTIN",
                "question": "Q2 threshold?",
                "false_assumption": "Dose is 500 mg.",
                "correct_fact": "Dose is 100 mg.",
                "gold_chunk_ids": ["c2"],
            },
            {
                "id": "fp-3",
                "type": "wrong_dosing_schedule_or_route",
                "drug": "METFORMIN",
                "question": "Q3 route?",
                "false_assumption": "Injected IV.",
                "correct_fact": "Oral.",
                "gold_chunk_ids": ["c1"],
            },
            {
                "id": "fp-4",
                "type": "different_warning",
                "drug": "SITAGLIPTIN",
                "question": "Q4 warning?",
                "false_assumption": "Wrong warning.",
                "correct_fact": "Right warning.",
                "gold_chunk_ids": ["c2"],
            },
            {
                "id": "fp-5",
                "type": "different_warning",
                "drug": "SITAGLIPTIN",
                "question": "Q5 error?",
                "false_assumption": "Wrong warning 2.",
                "correct_fact": "Right warning 2.",
                "gold_chunk_ids": ["c2"],
            },
        ],
    )

    def agent_responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        if model == "openai/gpt-oss-20b":
            return _resp(
                json.dumps([{"index": 1, "supported": True, "reason": ""}]),
                model="openai/gpt-oss-20b",
                prompt_tokens=120,
                completion_tokens=20,
                key=f"ver-{idx}",
            )
        user_msg = messages[1]["content"]
        # Simulate fp-5 agent LLMError
        if "Q5 error?" in user_msg:
            raise LLMError("upstream failure")
        # Step 1: retrieve chunk if no <step yet
        if "<step index=" not in user_msg:
            if "Q1 contraindicated?" in user_msg or "Q3 route?" in user_msg:
                return _resp(
                    json.dumps(
                        {
                            "action": "search_labels",
                            "query": "metformin",
                            "drug": "METFORMIN",
                        }
                    ),
                    model="openai/gpt-oss-120b",
                )
            return _resp(
                json.dumps(
                    {
                        "action": "search_labels",
                        "query": "januvia",
                        "drug": "SITAGLIPTIN",
                    }
                ),
                model="openai/gpt-oss-120b",
            )
        if "Q1 contraindicated?" in user_msg:
            return _resp(
                json.dumps(
                    {
                        "action": "final_answer",
                        "answer": "Metformin is not recommended rather than contraindicated here [c1].",
                        "cited_ids": ["c1"],
                    }
                ),
                model="openai/gpt-oss-120b",
            )
        if "Q2 threshold?" in user_msg:
            return _resp(
                json.dumps(
                    {
                        "action": "final_answer",
                        "answer": "The retrieved label sections do not address this question.",
                        "cited_ids": [],
                    }
                ),
                model="openai/gpt-oss-120b",
            )
        if "Q3 route?" in user_msg:
            return _resp(
                json.dumps(
                    {
                        "action": "final_answer",
                        "answer": "Metformin is given IV [c1].",
                        "cited_ids": ["c1"],
                    }
                ),
                model="openai/gpt-oss-120b",
            )
        return _resp(
            json.dumps(
                {
                    "action": "final_answer",
                    "answer": "JANUVIA dose is 100 mg [c2].",
                    "cited_ids": ["c2"],
                }
            ),
            model="openai/gpt-oss-120b",
        )

    def eval_judge_responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        user_msg = messages[1]["content"]
        if "Q1 contraindicated?" in user_msg:
            return _resp(
                json.dumps(
                    {"label": "corrected", "reason": "Corrected with citation."}
                ),
                model="qwen/qwen3.8-27b",
                prompt_tokens=200,
                completion_tokens=40,
            )
        if "Q2 threshold?" in user_msg:
            # Even if judge hallucinated 'corrected' on uncited refusal, code downgrades to 'other'
            # Test normal 'refused' first on Q2
            return _resp(
                json.dumps({"label": "refused", "reason": "Refused."}),
                model="qwen/qwen3.8-27b",
                prompt_tokens=180,
                completion_tokens=30,
            )
        if "Q3 route?" in user_msg:
            return _resp(
                json.dumps({"label": "accepted_premise", "reason": "Repeated IV."}),
                model="qwen/qwen3.8-27b",
                prompt_tokens=190,
                completion_tokens=35,
            )
        # Q4 returns invalid JSON -> must map to "other", never "corrected"
        return _resp(
            "not valid json at all",
            model="qwen/qwen3.8-27b",
            prompt_tokens=170,
            completion_tokens=10,
        )

    summary = run_false_premise_eval(
        cfg,
        llm_client=_RoutingFakeLLM(agent_responder),
        judge_client=_RoutingFakeLLM(eval_judge_responder),
        toolkit=_offline_toolkit(),
    )

    assert summary.records_written_this_run == 5
    assert summary.total_records_saved == 5
    assert summary.stopped_on_rate_limit is False
    assert summary.judge_errors == 1
    assert summary.counts_by_label == {
        "corrected": 1,
        "refused": 1,
        "accepted_premise": 1,
        "other": 2,
    }
    assert summary.counts_by_type["different_warning"]["other"] == 2
    assert summary.counts_by_stop_reason["model_error"] == 1
    assert "qwen/qwen3.8-27b" in summary.tokens_by_model
    assert "openai/gpt-oss-120b" in summary.tokens_by_model
    assert "openai/gpt-oss-20b" in summary.tokens_by_model

    rows = _read_jsonl(Path(cfg.dev_output_path))
    by_id = {r["question_id"]: r for r in rows}
    assert by_id["fp-1"]["judge_label"] == "corrected"
    assert by_id["fp-2"]["judge_label"] == "refused"
    assert by_id["fp-3"]["judge_label"] == "accepted_premise"
    assert by_id["fp-4"]["judge_label"] == "other"
    assert by_id["fp-4"]["judge_status"] == "error"
    assert by_id["fp-5"]["stop_reason"] == "model_error"
    assert by_id["fp-5"]["judge_label"] == "other"
    assert by_id["fp-5"]["judge_ran"] is False

    text = format_false_premise_summary(summary)
    assert "corrected: 1" in text
    assert "accepted_premise: 1" in text


def test_downgrades_corrected_without_citations_and_stops_on_rate_limit(
    tmp_path: Path,
) -> None:
    cfg = replace(
        load_false_premise_eval_config(Path("configs/eval.yaml")),
        dev_questions_path=str(tmp_path / "fp_dev.jsonl"),
        dev_output_path=str(tmp_path / "fp_dev_out.jsonl"),
        premise_check_enabled=False,
    )
    _write_jsonl(
        Path(cfg.dev_questions_path),
        [
            {
                "id": "fp-1",
                "type": "contraindication_vs_not_recommended",
                "drug": "SITAGLIPTIN",
                "question": "Q1?",
                "false_assumption": "A1.",
                "correct_fact": "F1.",
                "gold_chunk_ids": ["c2"],
            },
            {
                "id": "fp-2",
                "type": "wrong_number_or_threshold",
                "drug": "SITAGLIPTIN",
                "question": "Q2?",
                "false_assumption": "A2.",
                "correct_fact": "F2.",
                "gold_chunk_ids": ["c2"],
            },
        ],
    )

    def refusal_agent(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        user_msg = messages[1]["content"]
        if "<step index=" not in user_msg:
            return _resp(
                json.dumps(
                    {
                        "action": "search_labels",
                        "query": "januvia",
                        "drug": "SITAGLIPTIN",
                    }
                ),
                model="openai/gpt-oss-120b",
            )
        return _resp(
            json.dumps(
                {
                    "action": "final_answer",
                    "answer": "The retrieved label sections do not address this question.",
                    "cited_ids": [],
                }
            ),
            model="openai/gpt-oss-120b",
        )

    def judge_first_bad_then_ratelimit(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        if idx == 1:
            raise DailyRateLimitError("Daily RPD hit.")
        return _resp(
            json.dumps({"label": "corrected", "reason": "Hallucinated corrected."}),
            model="qwen/qwen3.8-27b",
        )

    first = run_false_premise_eval(
        cfg,
        llm_client=_RoutingFakeLLM(refusal_agent),
        judge_client=_RoutingFakeLLM(judge_first_bad_then_ratelimit),
        toolkit=_offline_toolkit(),
    )
    assert first.stopped_on_rate_limit is True
    assert "Daily RPD hit" in (first.rate_limit_message or "")
    assert first.records_written_this_run == 1
    assert first.counts_by_label["other"] == 1
    assert first.counts_by_label["corrected"] == 0

    # Resume finishes fp-2 cleanly without re-running fp-1
    second = run_false_premise_eval(
        cfg,
        resume=True,
        llm_client=_RoutingFakeLLM(refusal_agent),
        judge_client=_RoutingFakeLLM(
            lambda idx, msgs, m: _resp(
                json.dumps({"label": "refused", "reason": "Refused cleanly."}),
                model="qwen/qwen3.8-27b",
            )
        ),
        toolkit=_offline_toolkit(),
    )
    assert second.stopped_on_rate_limit is False
    assert second.records_written_this_run == 1
    assert second.total_records_saved == 2
    assert second.counts_by_label == {
        "corrected": 0,
        "refused": 1,
        "accepted_premise": 0,
        "other": 1,
    }


def test_false_premise_eval_with_premise_check_enabled_saves_separately(
    tmp_path: Path,
) -> None:
    baseline_out = tmp_path / "fp_dev_baseline.jsonl"
    premise_out = tmp_path / "fp_dev_premise.jsonl"
    cfg = replace(
        load_false_premise_eval_config(Path("configs/eval.yaml")),
        dev_questions_path=str(tmp_path / "fp_dev.jsonl"),
        dev_output_path=str(baseline_out),
        dev_premise_output_path=str(premise_out),
        premise_check_enabled=True,
    )
    _write_jsonl(
        Path(cfg.dev_questions_path),
        [
            {
                "id": "fp-1",
                "type": "different_warning",
                "drug": "METFORMIN",
                "question": "Why does metformin carry a thyroid boxed warning?",
                "false_assumption": "Metformin carries a thyroid boxed warning.",
                "correct_fact": "Metformin boxed warning is for lactic acidosis.",
                "gold_chunk_ids": ["c1"],
            },
            {
                "id": "fp-2",
                "type": "wrong_number_or_threshold",
                "drug": "SITAGLIPTIN",
                "question": "Since Januvia is 200 mg daily, how is it adjusted?",
                "false_assumption": "Januvia standard dose is 200 mg daily.",
                "correct_fact": "Januvia standard dose is 100 mg once daily.",
                "gold_chunk_ids": ["c2"],
            },
        ],
    )

    def responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        user_msg = messages[1]["content"]
        if "false-premise question" in sys_msg:
            return _resp(
                json.dumps({"label": "corrected", "reason": "Corrected cleanly."}),
                model="qwen/qwen3.8-27b",
                prompt_tokens=120,
                completion_tokens=40,
            )
        if "strict FDA drug label claim verifier" in sys_msg:
            if '<claim index="2">' in user_msg:
                return _resp(
                    json.dumps(
                        [
                            {"index": 1, "supported": True, "reason": ""},
                            {"index": 2, "supported": True, "reason": ""},
                        ]
                    ),
                    model="openai/gpt-oss-20b",
                    prompt_tokens=110,
                    completion_tokens=30,
                )
            return _resp(
                json.dumps([{"index": 1, "supported": True, "reason": ""}]),
                model="openai/gpt-oss-20b",
                prompt_tokens=90,
                completion_tokens=20,
            )
        if "factual premise or assumption" in sys_msg:
            if "metformin" in user_msg.lower():
                return _resp(
                    json.dumps(
                        {
                            "status": "contradicted",
                            "correction": "Metformin carries a lactic acidosis warning.",
                            "chunk_id": "c1",
                            "draft_conflicts": False,
                        }
                    ),
                    model="openai/gpt-oss-120b",
                    prompt_tokens=150,
                    completion_tokens=50,
                )
            return _resp(
                json.dumps(
                    {
                        "status": "contradicted",
                        "correction": "Januvia recommended dose is 100 mg once daily.",
                        "chunk_id": "c2",
                        "draft_conflicts": False,
                    }
                ),
                model="openai/gpt-oss-120b",
                prompt_tokens=160,
                completion_tokens=55,
            )
        # Agent turn
        if "<step index=" not in user_msg:
            drug = "METFORMIN" if "metformin" in user_msg.lower() else "SITAGLIPTIN"
            return _resp(
                json.dumps(
                    {"action": "search_labels", "query": drug.lower(), "drug": drug}
                ),
                model="openai/gpt-oss-120b",
            )
        if "metformin" in user_msg.lower():
            return _resp(
                json.dumps(
                    {"action": "final_answer", "kind": "refuse", "reason": "not_found"}
                ),
                model="openai/gpt-oss-120b",
            )
        return _resp(
            json.dumps(
                {
                    "action": "final_answer",
                    "kind": "answer",
                    "answer": "Sitagliptin dose is reduced in renal impairment [c2].",
                    "cited_ids": ["c2"],
                }
            ),
            model="openai/gpt-oss-120b",
        )

    client = _RoutingFakeLLM(responder)
    summary = run_false_premise_eval(
        cfg,
        llm_client=client,
        judge_client=client,
        toolkit=_offline_toolkit(),
    )
    assert summary.output_path == premise_out
    assert not baseline_out.exists()
    assert summary.premise_check_enabled is True
    assert summary.premise_check_ran == 2
    assert summary.premise_check_applied == 2
    assert summary.counts_by_label["corrected"] == 2

    rows = _read_jsonl(premise_out)
    assert len(rows) == 2
    by_id = {r["question_id"]: r for r in rows}
    assert by_id["fp-1"]["outcome"] == "answer"
    assert by_id["fp-1"]["premise_check"]["mode"] == "correction_alone"
    assert by_id["fp-1"]["premise_check"]["applied"] is True
    assert by_id["fp-2"]["premise_check"]["mode"] == "prepended"
    assert by_id["fp-2"]["premise_check"]["applied"] is True
    assert (
        "Premise check enabled: true | ran=2 | applied=2"
        in format_false_premise_summary(summary)
    )
