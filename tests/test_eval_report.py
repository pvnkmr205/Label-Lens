from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from labellens.eval.bootstrap import bootstrap_ci
from labellens.eval.report import (
    compute_eval_report_data,
    generate_eval_report,
    load_report_config,
    main,
    render_eval_report,
    resolve_report_paths,
)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in rows),
        encoding="utf-8",
    )


def test_load_report_config_and_refuses_test_without_flag(tmp_path: Path) -> None:
    cfg = load_report_config(Path("configs/eval.yaml"))
    assert cfg.dev_report_path == "docs/eval-dev-report.md"
    assert cfg.test_report_path == "docs/eval-test-report.md"
    assert cfg.bootstrap_samples == 10_000
    assert cfg.bootstrap_seed == 0

    split, q_p, out_p, j_p, r_p = resolve_report_paths(cfg, use_test=False)
    assert split == "dev"
    assert q_p == Path("evals/dev_questions.jsonl")
    assert out_p == Path("evals/eval_dev_outputs.jsonl")
    assert j_p == Path("evals/eval_dev_judgments.jsonl")
    assert r_p == Path("docs/eval-dev-report.md")

    for kwargs in (
        {"questions_path_override": Path("evals/test_questions.jsonl")},
        {"outputs_path_override": Path("evals/eval_test_outputs.jsonl")},
        {"judgments_path_override": Path("evals/eval_test_judgments.jsonl")},
        {"report_path_override": Path("docs/eval-test-report.md")},
    ):
        with pytest.raises(ValueError, match="--test"):
            generate_eval_report(cfg, **kwargs)

    with pytest.raises(ValueError, match="--test"):
        main(["--report", str(tmp_path / "eval-test-report.md")])


def test_report_metrics_intervals_variant_a_na_and_uncached_seconds(
    tmp_path: Path,
) -> None:
    q_path = tmp_path / "dev_questions.jsonl"
    out_path = tmp_path / "eval_dev_outputs.jsonl"
    judg_path = tmp_path / "eval_dev_judgments.jsonl"

    _write_jsonl(
        q_path,
        [
            {
                "id": "dev-001",
                "type": "single_fact",
                "question": "Q1?",
                "expected_behaviour": "answer_with_citations",
                "reference_answer": "A1.",
                "gold_chunk_ids": ["g1", "g2"],
                "reviewed": True,
                "reviewed_by": "codex",
            },
            {
                "id": "dev-002",
                "type": "multi_section",
                "question": "Q2?",
                "expected_behaviour": "answer_with_citations",
                "reference_answer": "A2.",
                "gold_chunk_ids": ["g3"],
                "reviewed": True,
                "reviewed_by": "codex",
            },
            {
                "id": "dev-003",
                "type": "unanswerable",
                "question": "Q3?",
                "expected_behaviour": "refuse",
                "reference_answer": "Refuse.",
                "gold_chunk_ids": [],
                "reviewed": True,
                "reviewed_by": "codex",
            },
        ],
    )

    _write_jsonl(
        out_path,
        [
            # Variant A: uncited (1 correct answer, 1 wrong refusal, 1 missed refusal)
            {
                "question_id": "dev-001",
                "question_type": "single_fact",
                "expected_behaviour": "answer_with_citations",
                "variant": "A",
                "outcome": "answer",
                "cited_ids": [],
                "model_calls": 1,
                "cached_calls": 0,
                "any_cached": False,
                "tokens": {"total_tokens": 100},
                "uncached_tokens": {"total_tokens": 100},
                "cached_tokens": {"total_tokens": 0},
                "seconds": 1.2,
            },
            {
                "question_id": "dev-002",
                "question_type": "multi_section",
                "expected_behaviour": "answer_with_citations",
                "variant": "A",
                "outcome": "refuse",
                "cited_ids": [],
                "model_calls": 1,
                "cached_calls": 0,
                "any_cached": False,
                "tokens": {"total_tokens": 80},
                "uncached_tokens": {"total_tokens": 80},
                "cached_tokens": {"total_tokens": 0},
                "seconds": 0.8,
            },
            {
                "question_id": "dev-003",
                "question_type": "unanswerable",
                "expected_behaviour": "refuse",
                "variant": "A",
                "outcome": "answer",
                "cited_ids": [],
                "model_calls": 1,
                "cached_calls": 0,
                "any_cached": False,
                "tokens": {"total_tokens": 90},
                "uncached_tokens": {"total_tokens": 90},
                "cached_tokens": {"total_tokens": 0},
                "seconds": 1.0,
            },
            # Variant B: 2 correct_answer (dev-001 1/2 gold, dev-002 1/1 gold), 1 correct_refusal
            # One cached record should be excluded from uncached seconds!
            {
                "question_id": "dev-001",
                "question_type": "single_fact",
                "expected_behaviour": "answer_with_citations",
                "variant": "B",
                "outcome": "answer",
                "cited_ids": ["g1"],
                "model_calls": 1,
                "cached_calls": 0,
                "any_cached": False,
                "tokens": {"total_tokens": 500},
                "uncached_tokens": {"total_tokens": 500},
                "cached_tokens": {"total_tokens": 0},
                "seconds": 2.0,
            },
            {
                "question_id": "dev-002",
                "question_type": "multi_section",
                "expected_behaviour": "answer_with_citations",
                "variant": "B",
                "outcome": "answer",
                "cited_ids": ["g3"],
                "model_calls": 1,
                "cached_calls": 1,
                "any_cached": True,
                "tokens": {"total_tokens": 400},
                "uncached_tokens": {"total_tokens": 0},
                "cached_tokens": {"total_tokens": 400},
                "seconds": 0.05,
            },
            {
                "question_id": "dev-003",
                "question_type": "unanswerable",
                "expected_behaviour": "refuse",
                "variant": "B",
                "outcome": "refuse",
                "cited_ids": [],
                "model_calls": 1,
                "cached_calls": 0,
                "any_cached": False,
                "tokens": {"total_tokens": 300},
                "uncached_tokens": {"total_tokens": 300},
                "cached_tokens": {"total_tokens": 0},
                "seconds": 1.0,
            },
            # Variant F: all cached -> uncached seconds must show n/a (n=0/1)
            {
                "question_id": "dev-001",
                "question_type": "single_fact",
                "expected_behaviour": "answer_with_citations",
                "variant": "F",
                "outcome": "error",
                "cited_ids": [],
                "model_calls": 2,
                "cached_calls": 2,
                "any_cached": True,
                "tokens": {"total_tokens": 700},
                "uncached_tokens": {"total_tokens": 0},
                "cached_tokens": {"total_tokens": 700},
                "seconds": 0.1,
            },
        ],
    )

    _write_jsonl(
        judg_path,
        [
            # dev-001 B: 1 of 2 claims supported (share = 0.5)
            {
                "question_id": "dev-001",
                "variant": "B",
                "status": "ok",
                "model": "qwen/qwen3.8-27b",
                "claims": [
                    {"text": "c1", "cited_ids": ["g1"], "supported": True},
                    {"text": "c2", "cited_ids": ["g1"], "supported": False},
                ],
                "request_count": 1,
                "cached": False,
                "tokens": {"total_tokens": 600},
            },
            # dev-002 B: 1 of 1 claims supported (share = 1.0)
            {
                "question_id": "dev-002",
                "variant": "B",
                "status": "ok",
                "model": "qwen/qwen3.8-27b",
                "claims": [
                    {"text": "c3", "cited_ids": ["g3"], "supported": True},
                ],
                "request_count": 1,
                "cached": False,
                "tokens": {"total_tokens": 400},
            },
            # An error row on F
            {
                "question_id": "dev-001",
                "variant": "F",
                "status": "error",
                "model": "qwen/qwen3.8-27b",
                "claims": [
                    {"text": "c4", "cited_ids": ["g1"], "supported": None},
                ],
                "request_count": 1,
                "cached": False,
                "tokens": {"total_tokens": 0},
            },
        ],
    )

    data = compute_eval_report_data(
        split="dev",
        questions_path=q_path,
        outputs_path=out_path,
        judgments_path=judg_path,
        variants=["A", "B", "F"],
        bootstrap_samples=200,
        bootstrap_seed=0,
    )

    by_v = {row["variant"]: row for row in data["overall"]}
    assert by_v["A"]["citation"] is None
    assert by_v["A"]["faithfulness"] is None
    assert by_v["A"]["outcome"]["accuracy"] == pytest.approx(1 / 3)
    assert by_v["A"]["timing"]["uncached_records"] == 3
    assert by_v["A"]["timing"]["seconds"] == pytest.approx(3.0)

    # B gold citation coverage: (0.5 + 1.0) / 2 = 0.75
    assert by_v["B"]["citation"]["mean_gold_coverage"] == pytest.approx(0.75)
    assert by_v["B"]["citation"]["ci"] == bootstrap_ci([0.5, 1.0], samples=200, seed=0)
    # B pooled faithfulness: 2 / 3 claims = 0.6667; per-answer share CI resamples [0.5, 1.0]
    assert by_v["B"]["faithfulness"]["faithfulness"] == pytest.approx(2 / 3)
    assert by_v["B"]["faithfulness"]["per_answer_n"] == 2
    assert by_v["B"]["faithfulness"]["per_answer_ci"] == bootstrap_ci(
        [0.5, 1.0], samples=200, seed=0
    )
    # B uncached seconds: 2.0 + 1.0 = 3.0 across 2/3 uncached records (excludes 0.05s cached)
    assert by_v["B"]["timing"]["uncached_records"] == 2
    assert by_v["B"]["timing"]["seconds"] == pytest.approx(3.0)

    # F has 0 uncached records and 1 judge error
    assert by_v["F"]["timing"]["uncached_records"] == 0
    assert by_v["F"]["timing"]["seconds"] is None
    assert by_v["F"]["faithfulness"]["errors"] == 1
    assert by_v["F"]["faithfulness"]["faithfulness"] is None

    md = render_eval_report(data)
    assert "AI-made and not human-checked" in md
    assert "per-answer shares" in md.lower()
    assert "| A | " in md
    assert "| A | 33.3%" in md
    assert "| n/a | n/a | n/a |" in md
    assert "n/a (n=0/1)" in md
    assert "| `single_fact` | A | n/a | n/a |" in md


def test_cli_writes_dev_report_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_path = tmp_path / "eval.yaml"
    q_path = tmp_path / "dev_questions.jsonl"
    out_path = tmp_path / "eval_dev_outputs.jsonl"
    judg_path = tmp_path / "eval_dev_judgments.jsonl"
    rep_path = tmp_path / "eval-dev-report.md"

    _write_jsonl(
        q_path,
        [
            {
                "id": "dev-001",
                "type": "single_fact",
                "question": "Q1?",
                "expected_behaviour": "answer_with_citations",
                "reference_answer": "A1.",
                "gold_chunk_ids": ["g1"],
                "reviewed": True,
                "reviewed_by": "codex",
            }
        ],
    )
    _write_jsonl(
        out_path,
        [
            {
                "question_id": "dev-001",
                "question_type": "single_fact",
                "expected_behaviour": "answer_with_citations",
                "variant": "B",
                "outcome": "answer",
                "cited_ids": ["g1"],
                "model_calls": 1,
                "cached_calls": 0,
                "any_cached": False,
                "tokens": {"total_tokens": 500},
                "uncached_tokens": {"total_tokens": 500},
                "cached_tokens": {"total_tokens": 0},
                "seconds": 1.5,
            }
        ],
    )
    _write_jsonl(
        judg_path,
        [
            {
                "question_id": "dev-001",
                "variant": "B",
                "status": "ok",
                "model": "qwen/qwen3.8-27b",
                "claims": [{"text": "c1", "cited_ids": ["g1"], "supported": True}],
                "request_count": 1,
                "cached": False,
                "tokens": {"total_tokens": 200},
            }
        ],
    )

    cfg_path.write_text(
        yaml.safe_dump(
            {
                "eval": {
                    "variants": ["A", "B", "C", "E", "F"],
                    "dev_questions_path": str(q_path),
                    "test_questions_path": str(tmp_path / "test_questions.jsonl"),
                    "dev_output_path": str(out_path),
                    "test_output_path": str(tmp_path / "eval_test_outputs.jsonl"),
                    "dev_judgments_path": str(judg_path),
                    "test_judgments_path": str(tmp_path / "eval_test_judgments.jsonl"),
                    "dev_report_path": str(rep_path),
                    "test_report_path": str(tmp_path / "eval-test-report.md"),
                    "report": {
                        "bootstrap_samples": 100,
                        "bootstrap_seed": 0,
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    rc = main(["--config", str(cfg_path)])
    assert rc == 0
    assert rep_path.is_file()
    written = rep_path.read_text(encoding="utf-8")
    assert "# LabelLens Evaluation Report (DEV Split)" in written
    assert "AI-made and not human-checked" in written
    out_stdout = capsys.readouterr().out
    assert "Wrote evaluation report to" in out_stdout
