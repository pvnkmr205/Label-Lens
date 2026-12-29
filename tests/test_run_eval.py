from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from labellens.eval.run_eval import (
    DEFAULT_EVAL_CONFIG_PATH,
    EvalConfig,
    format_run_summary,
    load_eval_config,
    load_existing_outputs,
    main,
    resolve_split_paths,
    run_eval,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import SearchResult
from labellens.llm import DailyRateLimitError, LLMResponse
from labellens.tools.labels import DrugEntry, LabelToolkit, load_tools_config


def _chunk(
    chunk_id: str,
    *,
    label_id: str,
    drug: str,
    brand: str,
    section: str,
    set_id: str,
    text: str,
) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        drug=drug,
        brand=brand,
        section=section,
        label_id=label_id,
        set_id=set_id,
        effective_time="20260101",
        source_url="https://api.fda.gov/drug/label.json",
        chunk_index=0,
        token_count=20,
        text=text,
    )


class _FakeRetriever:
    def __init__(self, results: list[SearchResult]) -> None:
        self._results = results
        self.queries: list[tuple[str, int | None]] = []

    def search(
        self, question: str, *, top_k: int | None = None, label_id: str | None = None
    ) -> list[SearchResult]:
        self.queries.append((question, top_k))
        filtered = [
            r for r in self._results if label_id is None or r.chunk.label_id == label_id
        ]
        k = top_k if top_k is not None else len(filtered)
        return [
            SearchResult(rank=i, score=r.score, chunk=r.chunk)
            for i, r in enumerate(filtered[:k], start=1)
        ]


class _RoutingFakeLLM:
    def __init__(self, responder: Any) -> None:
        self._responder = responder
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        **extra_params: Any,
    ) -> LLMResponse:
        call_idx = len(self.calls)
        self.calls.append(
            {
                "messages": list(messages),
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "reasoning_effort": reasoning_effort,
                "extra_params": extra_params,
            }
        )
        return self._responder(call_idx, messages, model)


def _write_test_eval_config(
    tmp_path: Path,
    *,
    dev_path: Path,
    test_path: Path,
    dev_out: Path,
    test_out: Path,
) -> Path:
    raw = yaml.safe_load(DEFAULT_EVAL_CONFIG_PATH.read_text(encoding="utf-8"))
    raw["eval"]["dev_questions_path"] = str(dev_path)
    raw["eval"]["test_questions_path"] = str(test_path)
    raw["eval"]["dev_output_path"] = str(dev_out)
    raw["eval"]["test_output_path"] = str(test_out)
    cfg_path = tmp_path / "eval.yaml"
    cfg_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return cfg_path


def _sample_dev_rows(path: Path) -> None:
    rows = [
        {
            "id": "dev-001",
            "type": "single_fact",
            "question": "Does metformin warn about lactic acidosis?",
            "expected_behaviour": "answer_with_citations",
            "reference_answer": "Yes.",
            "gold_chunk_ids": ["lbl-met:boxed_warning:0000"],
        },
        {
            "id": "dev-016",
            "type": "multi_section",
            "question": "What are Januvia indications and renal dosing?",
            "expected_behaviour": "answer_with_citations",
            "reference_answer": "Indicated for type 2 diabetes.",
            "gold_chunk_ids": ["lbl-jan:indications_and_usage:0000"],
        },
        {
            "id": "dev-024",
            "type": "two_drug_comparison",
            "question": "Compare metformin and Januvia warnings.",
            "expected_behaviour": "answer_with_citations",
            "reference_answer": "Metformin has lactic acidosis warning.",
            "gold_chunk_ids": [
                "lbl-met:boxed_warning:0000",
                "lbl-jan:indications_and_usage:0000",
            ],
        },
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _offline_chunks_and_toolkit() -> tuple[list[ChunkRecord], LabelToolkit]:
    c_met = _chunk(
        "lbl-met:boxed_warning:0000",
        label_id="lbl-met",
        drug="METFORMIN",
        brand="Glucophage",
        section="boxed_warning",
        set_id="set-met",
        text="WARNING: LACTIC ACIDOSIS can occur during treatment.",
    )
    c_jan = _chunk(
        "lbl-jan:indications_and_usage:0000",
        label_id="lbl-jan",
        drug="SITAGLIPTIN",
        brand="JANUVIA",
        section="indications_and_usage",
        set_id="set-jan",
        text="JANUVIA is indicated to improve glycemic control.",
    )
    chunks = [c_met, c_jan]
    retriever = _FakeRetriever(
        [
            SearchResult(rank=1, score=0.95, chunk=c_met),
            SearchResult(rank=2, score=0.85, chunk=c_jan),
        ]
    )
    toolkit = LabelToolkit(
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
        hybrid_index=retriever,
    )
    return chunks, toolkit


def test_load_repo_eval_config():
    cfg = load_eval_config(DEFAULT_EVAL_CONFIG_PATH)
    assert cfg.variants == ("A", "B", "C", "E", "F")
    assert cfg.dev_questions_path == "evals/dev_questions.jsonl"
    assert cfg.test_questions_path == "evals/test_questions.jsonl"
    assert cfg.variant_a.max_tokens > 0
    assert "{question}" in cfg.variant_a.user_prompt_template


def test_resolve_split_paths_defaults_to_dev_and_refuses_test_without_flag(
    tmp_path: Path,
):
    dev_path = tmp_path / "dev_questions.jsonl"
    test_path = tmp_path / "test_questions.jsonl"
    dev_out = tmp_path / "dev_out.jsonl"
    test_out = tmp_path / "test_out.jsonl"
    cfg_path = _write_test_eval_config(
        tmp_path,
        dev_path=dev_path,
        test_path=test_path,
        dev_out=dev_out,
        test_out=test_out,
    )
    cfg: EvalConfig = load_eval_config(cfg_path)

    split, q_path, out_path = resolve_split_paths(cfg)
    assert split == "dev"
    assert q_path == dev_path
    assert out_path == dev_out

    with pytest.raises(ValueError, match="--test"):
        resolve_split_paths(cfg, questions_path_override=test_path)

    with pytest.raises(ValueError, match="--test"):
        resolve_split_paths(
            cfg, questions_path_override=Path("evals/test_questions.jsonl")
        )

    # run_eval must refuse before reading test_path (even if test_path does not exist)
    with pytest.raises(ValueError, match="--test"):
        run_eval(cfg, questions_path_override=test_path)

    split_t, q_t, out_t = resolve_split_paths(cfg, use_test=True)
    assert split_t == "test"
    assert q_t == test_path
    assert out_t == test_out


def test_run_eval_all_five_variants_records_required_fields_and_model_totals(
    tmp_path: Path,
):
    dev_path = tmp_path / "dev_questions.jsonl"
    test_path = tmp_path / "test_questions.jsonl"
    dev_out = tmp_path / "eval_dev_outputs.jsonl"
    test_out = tmp_path / "eval_test_outputs.jsonl"
    _sample_dev_rows(dev_path)

    cfg = load_eval_config(
        _write_test_eval_config(
            tmp_path,
            dev_path=dev_path,
            test_path=test_path,
            dev_out=dev_out,
            test_out=test_out,
        )
    )
    chunks, toolkit = _offline_chunks_and_toolkit()
    dense_ret = _FakeRetriever([SearchResult(rank=1, score=0.9, chunk=chunks[0])])
    hybrid_ret = _FakeRetriever(
        [
            SearchResult(rank=1, score=0.95, chunk=chunks[0]),
            SearchResult(rank=2, score=0.85, chunk=chunks[1]),
        ]
    )

    def responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        # Judge call (Variant F)
        if model == "openai/gpt-oss-20b":
            return LLMResponse(
                content=json.dumps([{"index": 1, "supported": True, "reason": ""}]),
                model="openai/gpt-oss-20b",
                provider="groq",
                prompt_tokens=200,
                completion_tokens=40,
                total_tokens=240,
                latency_seconds=0.1,
                cached=False,
                cache_key=f"k-judge-{idx}",
                finish_reason="stop",
            )
        # Variant A (no retrieval prompt marker)
        if "No drug label passages are supplied" in sys_msg:
            return LLMResponse(
                content="Metformin labels carry a lactic acidosis warning.",
                model="openai/gpt-oss-120b",
                provider="groq",
                prompt_tokens=60,
                completion_tokens=20,
                total_tokens=80,
                latency_seconds=0.05,
                cached=(idx == 0),  # First call served from cache
                cache_key=f"k-a-{idx}",
                finish_reason="stop",
            )
        # Variants E / F (JSON agent loop)
        if "Return ONLY one valid JSON object" in sys_msg:
            user_msg = messages[1]["content"]
            cid = chunks[0].chunk_id
            if cid not in user_msg:
                content = json.dumps(
                    {
                        "action": "search_labels",
                        "query": "lactic acidosis",
                        "drug": "metformin",
                    }
                )
            else:
                content = json.dumps(
                    {
                        "action": "final_answer",
                        "kind": "answer",
                        "answer": f"Metformin warns about lactic acidosis [{cid}].",
                        "cited_ids": [cid],
                    }
                )
            return LLMResponse(
                content=content,
                model="openai/gpt-oss-120b",
                provider="groq",
                prompt_tokens=300,
                completion_tokens=50,
                total_tokens=350,
                latency_seconds=0.1,
                cached=False,
                cache_key=f"k-agent-{idx}",
                finish_reason="stop",
            )
        # Variants B / C (one-pass RAG)
        return LLMResponse(
            content="Metformin warns about lactic acidosis [1].",
            model="openai/gpt-oss-120b",
            provider="groq",
            prompt_tokens=250,
            completion_tokens=30,
            total_tokens=280,
            latency_seconds=0.08,
            cached=False,
            cache_key=f"k-rag-{idx}",
            finish_reason="stop",
        )

    fake_llm = _RoutingFakeLLM(responder)
    summary = run_eval(
        cfg,
        ids=["dev-001", "dev-016", "dev-024"],
        llm_client=fake_llm,
        dense_retriever=dense_ret,
        hybrid_retriever=hybrid_ret,
        toolkit=toolkit,
    )

    assert summary.split == "dev"
    assert summary.records_written_this_run == 15
    assert summary.total_records_saved == 15
    assert summary.stopped_on_rate_limit is False
    assert summary.failures == []

    # Per-model totals distinguish 120b (A,B,C,E,F) vs 20b (F judge only)
    assert summary.totals_by_model["openai/gpt-oss-120b"]["calls"] == 21
    assert summary.totals_by_model["openai/gpt-oss-20b"]["calls"] == 3
    assert summary.totals_by_model["openai/gpt-oss-20b"]["total_tokens"] == 720

    saved = load_existing_outputs(dev_out)
    assert len(saved) == 15

    # Verify required fields for every variant on dev-001
    rec_a = saved[("dev-001", "A")]
    assert rec_a["cached"] is True
    assert rec_a["cited_ids"] == []
    assert rec_a["retrieved_ids"] == []
    assert rec_a["model_calls"] == 1
    assert rec_a["verifier_result"] is None

    rec_b = saved[("dev-001", "B")]
    assert rec_b["retrieved_ids"] == [chunks[0].chunk_id]
    assert rec_b["cited_ids"] == [chunks[0].chunk_id]
    assert rec_b["outcome"] == "answer"
    assert rec_b["stop_reason"] == "cited"

    rec_c = saved[("dev-001", "C")]
    assert rec_c["retrieved_ids"] == [chunks[0].chunk_id, chunks[1].chunk_id]
    assert rec_c["cited_ids"] == [chunks[0].chunk_id]

    rec_e = saved[("dev-001", "E")]
    assert rec_e["model_calls"] == 2
    assert rec_e["verifier_result"] is None
    assert rec_e["retrieved_ids"] == [chunks[0].chunk_id]
    assert rec_e["cited_ids"] == [chunks[0].chunk_id]

    rec_f = saved[("dev-001", "F")]
    assert rec_f["model_calls"] == 3
    assert rec_f["calls_by_model"] == {
        "openai/gpt-oss-120b": 2,
        "openai/gpt-oss-20b": 1,
    }
    assert rec_f["verifier_result"]["decision"] == "accept"
    assert rec_f["verifier_result"]["verdicts"] == [{"supported": True, "reason": ""}]
    assert rec_f["seconds"] >= 0.0

    rendered = format_run_summary(summary)
    assert "openai/gpt-oss-120b" in rendered
    assert "openai/gpt-oss-20b" in rendered


def test_run_eval_supports_limit_variants_rate_limit_stop_and_resume(tmp_path: Path):
    dev_path = tmp_path / "dev_questions.jsonl"
    test_path = tmp_path / "test_questions.jsonl"
    dev_out = tmp_path / "eval_dev_outputs.jsonl"
    test_out = tmp_path / "eval_test_outputs.jsonl"
    _sample_dev_rows(dev_path)
    cfg = load_eval_config(
        _write_test_eval_config(
            tmp_path,
            dev_path=dev_path,
            test_path=test_path,
            dev_out=dev_out,
            test_out=test_out,
        )
    )
    chunks, _ = _offline_chunks_and_toolkit()
    dense_ret = _FakeRetriever([SearchResult(rank=1, score=0.9, chunk=chunks[0])])

    call_count = 0

    def flaky_responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        nonlocal call_count
        call_count += 1
        # Trigger rate limit on 4th call (Q2 variant B)
        if call_count == 4:
            raise DailyRateLimitError("Daily token limit reached (TPD)")
        sys_msg = messages[0]["content"]
        text = (
            "Lactic acidosis is a known warning."
            if "No drug label passages are supplied" in sys_msg
            else "Metformin warns about lactic acidosis [1]."
        )
        return LLMResponse(
            content=text,
            model="openai/gpt-oss-120b",
            provider="groq",
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            latency_seconds=0.05,
            cached=False,
            cache_key=f"k-{idx}",
            finish_reason="stop",
        )

    # First run: limit=2 on variants A,B stops cleanly at Q2 variant B after saving 3 pairs
    first = run_eval(
        cfg,
        variants=["A", "B"],
        limit=2,
        llm_client=_RoutingFakeLLM(flaky_responder),
        dense_retriever=dense_ret,
    )
    assert first.stopped_on_rate_limit is True
    assert first.records_written_this_run == 3
    assert first.total_records_saved == 3
    saved_mid = load_existing_outputs(dev_out)
    assert sorted(saved_mid.keys()) == [
        ("dev-001", "A"),
        ("dev-001", "B"),
        ("dev-016", "A"),
    ]

    # Resume with healthy client: skips dev-001(A,B) and dev-016(A); runs dev-016(B) + dev-024(A,B)
    healthy_calls: list[str] = []

    def healthy_responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        is_a = "No drug label passages are supplied" in sys_msg
        healthy_calls.append("A" if is_a else "RAG")
        return LLMResponse(
            content=(
                "Answer." if is_a else "Metformin warns about lactic acidosis [1]."
            ),
            model="openai/gpt-oss-120b",
            provider="groq",
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            latency_seconds=0.05,
            cached=False,
            cache_key=f"kh-{idx}",
            finish_reason="stop",
        )

    resumed = run_eval(
        cfg,
        variants=["A", "B"],
        llm_client=_RoutingFakeLLM(healthy_responder),
        dense_retriever=dense_ret,
    )
    assert resumed.stopped_on_rate_limit is False
    assert resumed.records_written_this_run == 3
    assert resumed.total_records_saved == 6
    assert healthy_calls == ["RAG", "A", "RAG"]


def test_run_eval_cli_dispatch_and_test_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from labellens.eval import run_eval as run_eval_mod

    dev_path = tmp_path / "dev_questions.jsonl"
    test_path = tmp_path / "test_questions.jsonl"
    dev_out = tmp_path / "eval_dev_outputs.jsonl"
    test_out = tmp_path / "eval_test_outputs.jsonl"
    _sample_dev_rows(dev_path)
    cfg_path = _write_test_eval_config(
        tmp_path,
        dev_path=dev_path,
        test_path=test_path,
        dev_out=dev_out,
        test_out=test_out,
    )

    with pytest.raises(ValueError, match="--test"):
        main(["--config", str(cfg_path), "--questions", str(test_path)])

    fake_llm = _RoutingFakeLLM(
        lambda idx, m, model: LLMResponse(
            content="Metformin warns about lactic acidosis.",
            model="openai/gpt-oss-120b",
            provider="groq",
            prompt_tokens=50,
            completion_tokens=10,
            total_tokens=60,
            latency_seconds=0.02,
            cached=False,
            cache_key=f"k-cli-{idx}",
            finish_reason="stop",
        )
    )
    monkeypatch.setattr(run_eval_mod, "LLMClient", lambda cfg: fake_llm)

    rc = main(
        [
            "--config",
            str(cfg_path),
            "--variants",
            "A",
            "--ids",
            "dev-001",
            "--limit",
            "1",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Eval split=dev" in out
    assert "written_this_run=1" in out
    assert len(load_existing_outputs(dev_out)) == 1
    assert replace(load_eval_config(cfg_path)).dev_output_path == str(dev_out)


def test_summarize_records_separates_uncached_cached_tokens_and_uncached_seconds(
    tmp_path: Path,
):
    from labellens.eval.run_eval import summarize_records

    # Sample records:
    # B: 2 uncached records -> seconds sums both (1.5 + 2.5 = 4.0)
    # E: 1 uncached record (1000 tokens, 5.0s) + 1 cached record (1000 tokens, 0.1s) -> seconds only 5.0 (1/2)
    # F: 1 mixed record (120b cached 1000 tok, 20b uncached 300 tok, cached_calls=2) + 1 all-cached -> 0/2 uncached records -> seconds=None
    records = [
        {
            "question_id": "q1",
            "variant": "B",
            "outcome": "answer",
            "stop_reason": "cited",
            "model_calls": 1,
            "uncached_calls": 1,
            "cached_calls": 0,
            "any_cached": False,
            "tokens": {
                "prompt_tokens": 400,
                "completion_tokens": 100,
                "total_tokens": 500,
            },
            "uncached_tokens": {
                "prompt_tokens": 400,
                "completion_tokens": 100,
                "total_tokens": 500,
            },
            "cached_tokens": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
            "tokens_by_model": {
                "openai/gpt-oss-120b": {
                    "calls": 1,
                    "uncached_calls": 1,
                    "cached_calls": 0,
                    "prompt_tokens": 400,
                    "completion_tokens": 100,
                    "total_tokens": 500,
                    "uncached_tokens": 500,
                    "cached_tokens": 0,
                }
            },
            "seconds": 1.5,
        },
        {
            "question_id": "q2",
            "variant": "B",
            "outcome": "answer",
            "stop_reason": "cited",
            "model_calls": 1,
            "uncached_calls": 1,
            "cached_calls": 0,
            "any_cached": False,
            "tokens": {
                "prompt_tokens": 500,
                "completion_tokens": 100,
                "total_tokens": 600,
            },
            "uncached_tokens": {
                "prompt_tokens": 500,
                "completion_tokens": 100,
                "total_tokens": 600,
            },
            "cached_tokens": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
            "tokens_by_model": {
                "openai/gpt-oss-120b": {
                    "calls": 1,
                    "uncached_calls": 1,
                    "cached_calls": 0,
                    "prompt_tokens": 500,
                    "completion_tokens": 100,
                    "total_tokens": 600,
                    "uncached_tokens": 600,
                    "cached_tokens": 0,
                }
            },
            "seconds": 2.5,
        },
        {
            "question_id": "q1",
            "variant": "F",
            "outcome": "answer",
            "stop_reason": "answered",
            "model_calls": 3,
            "uncached_calls": 1,
            "cached_calls": 2,
            "any_cached": True,
            "tokens": {
                "prompt_tokens": 1100,
                "completion_tokens": 200,
                "total_tokens": 1300,
            },
            "uncached_tokens": {
                "prompt_tokens": 250,
                "completion_tokens": 50,
                "total_tokens": 300,
            },
            "cached_tokens": {
                "prompt_tokens": 850,
                "completion_tokens": 150,
                "total_tokens": 1000,
            },
            "tokens_by_model": {
                "openai/gpt-oss-120b": {
                    "calls": 2,
                    "uncached_calls": 0,
                    "cached_calls": 2,
                    "prompt_tokens": 850,
                    "completion_tokens": 150,
                    "total_tokens": 1000,
                    "uncached_tokens": 0,
                    "cached_tokens": 1000,
                },
                "openai/gpt-oss-20b": {
                    "calls": 1,
                    "uncached_calls": 1,
                    "cached_calls": 0,
                    "prompt_tokens": 250,
                    "completion_tokens": 50,
                    "total_tokens": 300,
                    "uncached_tokens": 300,
                    "cached_tokens": 0,
                },
            },
            "seconds": 0.4,
        },
    ]

    by_variant, by_model, failures = summarize_records(records)
    assert failures == []

    assert by_variant["B"]["uncached_tokens"] == 1100
    assert by_variant["B"]["cached_tokens"] == 0
    assert by_variant["B"]["uncached_records"] == 2
    assert by_variant["B"]["seconds"] == 4.0

    assert by_variant["F"]["uncached_tokens"] == 300
    assert by_variant["F"]["cached_tokens"] == 1000
    assert by_variant["F"]["uncached_records"] == 0
    assert by_variant["F"]["seconds"] is None

    assert by_model["openai/gpt-oss-120b"]["uncached_tokens"] == 1100
    assert by_model["openai/gpt-oss-120b"]["cached_tokens"] == 1000
    assert by_model["openai/gpt-oss-20b"]["uncached_tokens"] == 300
    assert by_model["openai/gpt-oss-20b"]["cached_tokens"] == 0

    from labellens.eval.run_eval import EvalRunSummary

    text = format_run_summary(
        EvalRunSummary(
            split="dev",
            questions_path=tmp_path / "dev.jsonl",
            output_path=tmp_path / "out.jsonl",
            variants_requested=("B", "F"),
            records_written_this_run=3,
            total_records_saved=3,
            stopped_on_rate_limit=False,
            rate_limit_message=None,
            totals_by_variant=by_variant,
            totals_by_model=by_model,
            failures=failures,
        )
    )
    assert "new=1100" in text and "seconds=4.0 (2/2 uncached records)" in text
    assert "new=300" in text and "cached=1000" in text
    assert "seconds=n/a (0/1 uncached records)" in text

    # Check rerun=True overwrites only targeted pairs while keeping others
    dev_path = tmp_path / "dev_questions.jsonl"
    test_path = tmp_path / "test_questions.jsonl"
    dev_out = tmp_path / "eval_dev_outputs.jsonl"
    test_out = tmp_path / "eval_test_outputs.jsonl"
    _sample_dev_rows(dev_path)
    cfg = load_eval_config(
        _write_test_eval_config(
            tmp_path,
            dev_path=dev_path,
            test_path=test_path,
            dev_out=dev_out,
            test_out=test_out,
        )
    )
    calls: list[str] = []
    fake_llm = _RoutingFakeLLM(
        lambda idx, m, model: (
            calls.append(m[1]["content"])
            or LLMResponse(
                content="Answer.",
                model="openai/gpt-oss-120b",
                provider="groq",
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
                latency_seconds=0.01,
                cached=False,
                cache_key=f"kr-{idx}",
                finish_reason="stop",
            )
        )
    )
    run_eval(cfg, variants=["A"], llm_client=fake_llm)
    assert len(calls) == 3
    calls.clear()
    run_eval(cfg, variants=["A"], ids=["dev-016"], rerun=True, llm_client=fake_llm)
    assert len(calls) == 1
    assert len(load_existing_outputs(dev_out)) == 3


def test_eval_timing_excludes_rate_limit_wait_and_records_verifier_seconds(
    tmp_path: Path,
):
    import time as time_mod

    dev_path = tmp_path / "dev_questions.jsonl"
    test_path = tmp_path / "test_questions.jsonl"
    dev_out = tmp_path / "eval_dev_outputs.jsonl"
    test_out = tmp_path / "eval_test_outputs.jsonl"
    _sample_dev_rows(dev_path)
    cfg = load_eval_config(
        _write_test_eval_config(
            tmp_path,
            dev_path=dev_path,
            test_path=test_path,
            dev_out=dev_out,
            test_out=test_out,
        )
    )
    chunks, toolkit = _offline_chunks_and_toolkit()

    def timed_responder(
        idx: int, messages: list[dict[str, Any]], model: str | None
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        if model == "openai/gpt-oss-20b":
            # Simulate 0.08s rate-limit wait + 0.03s actual judge execution
            time_mod.sleep(0.11)
            return LLMResponse(
                content=json.dumps([{"index": 1, "supported": True, "reason": ""}]),
                model="openai/gpt-oss-20b",
                provider="groq",
                prompt_tokens=150,
                completion_tokens=30,
                total_tokens=180,
                latency_seconds=0.03,
                rate_limit_wait_seconds=0.08,
                cached=False,
                cache_key=f"kj-{idx}",
                finish_reason="stop",
            )
        if "Return ONLY one valid JSON object" in sys_msg:
            user_msg = messages[1]["content"]
            cid = chunks[0].chunk_id
            # Simulate 0.06s rate-limit wait on agent step 1 (cached=False on E, cached=True on F)
            is_cached = "No cached marker" in user_msg  # always False; track via E vs F
            if cid not in user_msg:
                time_mod.sleep(0.06)
                return LLMResponse(
                    content=json.dumps(
                        {
                            "action": "search_labels",
                            "query": "lactic acidosis",
                            "drug": "metformin",
                        }
                    ),
                    model="openai/gpt-oss-120b",
                    provider="groq",
                    prompt_tokens=200,
                    completion_tokens=40,
                    total_tokens=240,
                    latency_seconds=0.01,
                    rate_limit_wait_seconds=0.05 if not is_cached else 0.0,
                    cached=False,
                    cache_key=f"ka1-{idx}",
                    finish_reason="stop",
                )
            return LLMResponse(
                content=json.dumps(
                    {
                        "action": "final_answer",
                        "kind": "answer",
                        "answer": f"Metformin warns about lactic acidosis [{cid}].",
                        "cited_ids": [cid],
                    }
                ),
                model="openai/gpt-oss-120b",
                provider="groq",
                prompt_tokens=220,
                completion_tokens=40,
                total_tokens=260,
                latency_seconds=0.01,
                rate_limit_wait_seconds=0.0,
                cached=False,
                cache_key=f"ka2-{idx}",
                finish_reason="stop",
            )
        raise AssertionError("Unexpected prompt")

    summary = run_eval(
        cfg,
        variants=["E", "F"],
        ids=["dev-001"],
        llm_client=_RoutingFakeLLM(timed_responder),
        toolkit=toolkit,
    )
    saved = load_existing_outputs(dev_out)

    rec_e = saved[("dev-001", "E")]
    assert rec_e["rate_limit_wait_seconds"] == pytest.approx(0.05, abs=0.001)
    assert rec_e["seconds"] < 0.05  # excluded the 0.05s wait!

    rec_f = saved[("dev-001", "F")]
    # F had 0.05s wait on agent step 1 + 0.08s wait on judge = 0.13s total wait excluded
    assert rec_f["rate_limit_wait_seconds"] == pytest.approx(0.13, abs=0.001)
    assert rec_f["verifier_calls"] == 1
    assert rec_f["verifier_cached_calls"] == 0
    assert rec_f["verifier_rate_limit_wait_seconds"] == pytest.approx(0.08, abs=0.001)
    assert 0.02 <= rec_f["verifier_seconds"] < 0.07
    assert rec_f["verifier_result"]["seconds"] == rec_f["verifier_seconds"]
    assert (
        rec_f["verifier_result"]["rate_limit_wait_seconds"]
        == rec_f["verifier_rate_limit_wait_seconds"]
    )
    assert rec_f["seconds"] < 0.09

    rendered = format_run_summary(summary)
    assert "wait=0.05s" in rendered
    assert "wait=0.13s" in rendered
    assert "verifier_seconds=" in rendered
    assert "(1/1 uncached)" in rendered
