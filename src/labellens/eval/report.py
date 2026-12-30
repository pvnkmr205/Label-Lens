from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from labellens.eval.bootstrap import bootstrap_ci
from labellens.eval.citation_metrics import score_citations
from labellens.eval.faithfulness import score_faithfulness
from labellens.eval.judge_eval import load_saved_eval_outputs
from labellens.eval.outcome_metrics import score_outcomes
from labellens.eval.run_eval import (
    DEFAULT_EVAL_CONFIG_PATH,
    SUPPORTED_VARIANTS,
    load_eval_questions,
    normalize_variants,
    summarize_records,
)

CANONICAL_QUESTION_TYPES = (
    "single_fact",
    "multi_section",
    "two_drug_comparison",
    "unanswerable",
    "personal_advice",
    "unclear_or_missing_drug",
)


@dataclass(frozen=True)
class EvalReportConfig:
    variants: tuple[str, ...]
    dev_questions_path: str
    test_questions_path: str
    dev_output_path: str
    test_output_path: str
    dev_judgments_path: str
    test_judgments_path: str
    dev_report_path: str
    test_report_path: str
    bootstrap_samples: int
    bootstrap_seed: int


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid string '{key}' in {context}")
    return value.strip()


def _require_positive_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Expected integer >= 1 for '{key}' in {context}")
    return value


def _require_non_neg_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Expected integer >= 0 for '{key}' in {context}")
    return value


def load_report_config(
    path: Path = DEFAULT_EVAL_CONFIG_PATH,
) -> EvalReportConfig:
    """Load evaluation report settings from configs/eval.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("eval"), "eval")
    raw_variants = cfg.get("variants")
    if not isinstance(raw_variants, list) or not raw_variants:
        raise ValueError("Missing or empty 'variants' in eval")
    variants = normalize_variants([str(v) for v in raw_variants])

    rep_cfg = _require_mapping(cfg.get("report"), "eval.report")
    return EvalReportConfig(
        variants=variants,
        dev_questions_path=_require_str(cfg, "dev_questions_path", "eval"),
        test_questions_path=_require_str(cfg, "test_questions_path", "eval"),
        dev_output_path=_require_str(cfg, "dev_output_path", "eval"),
        test_output_path=_require_str(cfg, "test_output_path", "eval"),
        dev_judgments_path=_require_str(cfg, "dev_judgments_path", "eval"),
        test_judgments_path=_require_str(cfg, "test_judgments_path", "eval"),
        dev_report_path=_require_str(cfg, "dev_report_path", "eval"),
        test_report_path=_require_str(cfg, "test_report_path", "eval"),
        bootstrap_samples=_require_positive_int(
            rep_cfg, "bootstrap_samples", "eval.report"
        ),
        bootstrap_seed=_require_non_neg_int(rep_cfg, "bootstrap_seed", "eval.report"),
    )


def _looks_like_test_file(path: Path, configured_test_paths: Sequence[Path]) -> bool:
    resolved = path.resolve()
    for test_p in configured_test_paths:
        if resolved == test_p.resolve() or path.name == test_p.name:
            return True
    name_lower = path.name.lower()
    return (
        "test_questions" in name_lower
        or "test_outputs" in name_lower
        or "test_judgments" in name_lower
        or "eval-test" in name_lower
        or "eval_test" in name_lower
    )


def resolve_report_paths(
    config: EvalReportConfig,
    *,
    use_test: bool = False,
    questions_path_override: Path | None = None,
    outputs_path_override: Path | None = None,
    judgments_path_override: Path | None = None,
    report_path_override: Path | None = None,
) -> tuple[str, Path, Path, Path, Path]:
    """Resolve split paths and guard all test-split inputs/outputs unless --test."""
    configured_test_paths = (
        Path(config.test_questions_path),
        Path(config.test_output_path),
        Path(config.test_judgments_path),
        Path(config.test_report_path),
    )

    if use_test:
        q_path = questions_path_override or configured_test_paths[0]
        out_path = outputs_path_override or configured_test_paths[1]
        judg_path = judgments_path_override or configured_test_paths[2]
        rep_path = report_path_override or configured_test_paths[3]
        return "test", q_path, out_path, judg_path, rep_path

    q_path = questions_path_override or Path(config.dev_questions_path)
    out_path = outputs_path_override or Path(config.dev_output_path)
    judg_path = judgments_path_override or Path(config.dev_judgments_path)
    rep_path = report_path_override or Path(config.dev_report_path)

    for candidate in (q_path, out_path, judg_path, rep_path):
        if _looks_like_test_file(candidate, configured_test_paths):
            raise ValueError(
                f"Refusing to access test file {candidate} without an explicit --test flag."
            )

    return "dev", q_path, out_path, judg_path, rep_path


def _load_judgments_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Saved eval judgments file not found: {path}")
    rows: list[dict[str, Any]] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        rec = json.loads(line)
        if not isinstance(rec, dict):
            raise TypeError(f"Expected JSON object in {path}")
        rows.append(rec)
    return rows


def _is_correct_outcome(record: Mapping[str, Any]) -> float:
    outcome = record.get("outcome")
    if outcome == "error":
        return 0.0
    should_answer = record.get("expected_behaviour") == "answer_with_citations"
    did_answer = outcome == "answer"
    return 1.0 if (should_answer == did_answer) else 0.0


def _citation_coverage_for_record(
    record: Mapping[str, Any],
    gold: Mapping[str, Sequence[str]],
) -> float | None:
    gold_ids = set(gold.get(str(record.get("question_id", "")), ()))
    if not gold_ids:
        return None
    cited = (
        set(record.get("cited_ids") or ())
        if record.get("outcome") == "answer"
        else set()
    )
    return len(cited & gold_ids) / len(gold_ids)


def _per_answer_faithfulness_shares(rows: Sequence[Mapping[str, Any]]) -> list[float]:
    shares: list[float] = []
    for row in rows:
        if row.get("status") == "error":
            continue
        claims = row.get("claims") or []
        if not claims:
            continue
        supported = sum(1 for c in claims if c.get("supported") is True)
        shares.append(supported / len(claims))
    return shares


def _summarize_judge_tokens(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, int]]:
    stats: dict[str, dict[str, int]] = {}
    for row in rows:
        variant = str(row.get("variant", "")).upper()
        entry = stats.setdefault(
            variant,
            {
                "requests": 0,
                "cached_requests": 0,
                "new_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
            },
        )
        entry["requests"] += int(row.get("request_count", 1))
        tok = row.get("tokens") or {}
        total_tok = int(tok.get("total_tokens", 0))
        entry["total_tokens"] += total_tok
        if row.get("cached"):
            entry["cached_requests"] += 1
            entry["cached_tokens"] += total_tok
        else:
            entry["new_tokens"] += total_tok
    return stats


def _ordered_question_types(records: Sequence[Mapping[str, Any]]) -> list[str]:
    present = {
        str(rec.get("question_type", "")).strip()
        for rec in records
        if str(rec.get("question_type", "")).strip()
    }
    ordered = [qt for qt in CANONICAL_QUESTION_TYPES if qt in present]
    extras = sorted(present - set(ordered))
    return ordered + extras


def _fmt_pct_ci(
    value: float,
    ci: tuple[float, float],
    *,
    detail: str,
) -> str:
    return f"{value * 100:.1f}% [{ci[0] * 100:.1f}%, {ci[1] * 100:.1f}%] ({detail})"


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def compute_eval_report_data(
    *,
    split: str,
    questions_path: Path,
    outputs_path: Path,
    judgments_path: Path,
    variants: Sequence[str],
    bootstrap_samples: int = 10_000,
    bootstrap_seed: int = 0,
) -> dict[str, Any]:
    """Compute all evaluation tables and bootstrap CIs using existing metric helpers."""
    questions = load_eval_questions(questions_path)
    gold: dict[str, list[str]] = {q.id: list(q.gold_chunk_ids) for q in questions}
    raw_outputs = load_saved_eval_outputs(outputs_path)
    raw_judgments = _load_judgments_jsonl(judgments_path)

    selected_variants = [v for v in SUPPORTED_VARIANTS if v in set(variants)]
    variant_set = set(selected_variants)
    outputs = [
        r for r in raw_outputs if str(r.get("variant", "")).upper() in variant_set
    ]
    judgments = [
        r for r in raw_judgments if str(r.get("variant", "")).upper() in variant_set
    ]

    overall_outcomes = score_outcomes(outputs)
    non_a_outputs = [r for r in outputs if str(r.get("variant", "")).upper() != "A"]
    overall_citations = score_citations(non_a_outputs, gold)
    non_a_judgments = [r for r in judgments if str(r.get("variant", "")).upper() != "A"]
    overall_faithfulness = score_faithfulness(non_a_judgments)

    run_by_variant, _, _ = summarize_records(outputs)
    judge_tokens_by_variant = _summarize_judge_tokens(non_a_judgments)

    judge_models = sorted(
        {
            str(r.get("model", "")).strip()
            for r in judgments
            if str(r.get("model", "")).strip()
        }
    )

    overall_rows: list[dict[str, Any]] = []
    for variant in selected_variants:
        v_outputs = [r for r in outputs if str(r.get("variant", "")).upper() == variant]
        if not v_outputs:
            continue
        out_entry = overall_outcomes[variant]
        acc_vals = [_is_correct_outcome(r) for r in v_outputs]
        acc_ci = bootstrap_ci(acc_vals, samples=bootstrap_samples, seed=bootstrap_seed)

        if variant == "A":
            citation_info: dict[str, Any] | None = None
            faith_info: dict[str, Any] | None = None
        else:
            cit_entry = overall_citations.get(variant)
            cov_vals = [
                cov
                for cov in (_citation_coverage_for_record(r, gold) for r in v_outputs)
                if cov is not None
            ]
            if cit_entry is not None and cov_vals:
                cov_ci = bootstrap_ci(
                    cov_vals, samples=bootstrap_samples, seed=bootstrap_seed
                )
                citation_info = {
                    "questions": cit_entry["questions"],
                    "any_gold_cited": cit_entry["any_gold_cited"],
                    "mean_gold_coverage": cit_entry["mean_gold_coverage"],
                    "ci": cov_ci,
                }
            else:
                citation_info = None

            v_judgments = [
                r
                for r in non_a_judgments
                if str(r.get("variant", "")).upper() == variant
            ]
            faith_entry = overall_faithfulness.get(
                variant,
                {
                    "answers": 0,
                    "errors": 0,
                    "claims": 0,
                    "supported": 0,
                    "faithfulness": None,
                },
            )
            shares = _per_answer_faithfulness_shares(v_judgments)
            share_ci = (
                bootstrap_ci(shares, samples=bootstrap_samples, seed=bootstrap_seed)
                if shares
                else None
            )
            j_tok = judge_tokens_by_variant.get(
                variant,
                {
                    "requests": 0,
                    "cached_requests": 0,
                    "new_tokens": 0,
                    "cached_tokens": 0,
                    "total_tokens": 0,
                },
            )
            faith_info = {
                "answers": faith_entry["answers"],
                "errors": faith_entry["errors"],
                "judged_attempts": faith_entry["answers"] + faith_entry["errors"],
                "claims": faith_entry["claims"],
                "supported": faith_entry["supported"],
                "faithfulness": faith_entry["faithfulness"],
                "per_answer_ci": share_ci,
                "per_answer_n": len(shares),
                "judge_tokens": j_tok,
            }

        run_stats = run_by_variant[variant]
        overall_rows.append(
            {
                "variant": variant,
                "outcome": out_entry,
                "outcome_ci": acc_ci,
                "citation": citation_info,
                "faithfulness": faith_info,
                "tokens": {
                    "new": run_stats["uncached_tokens"],
                    "cached": run_stats["cached_tokens"],
                    "total": run_stats["total_tokens"],
                    "n": run_stats["questions"],
                },
                "timing": {
                    "uncached_records": run_stats["uncached_records"],
                    "total_records": run_stats["questions"],
                    "seconds": run_stats["seconds"],
                    "rate_limit_wait_seconds": run_stats["rate_limit_wait_seconds"],
                },
            }
        )

    by_type_rows: list[dict[str, Any]] = []
    for q_type in _ordered_question_types(outputs):
        type_outputs = [r for r in outputs if r.get("question_type") == q_type]
        type_outcomes = score_outcomes(type_outputs)
        non_a_type_outputs = [
            r for r in type_outputs if str(r.get("variant", "")).upper() != "A"
        ]
        type_citations = score_citations(non_a_type_outputs, gold)

        for variant in selected_variants:
            tv_outputs = [
                r for r in type_outputs if str(r.get("variant", "")).upper() == variant
            ]
            if not tv_outputs:
                continue
            t_out = type_outcomes[variant]
            t_acc_vals = [_is_correct_outcome(r) for r in tv_outputs]
            t_acc_ci = bootstrap_ci(
                t_acc_vals, samples=bootstrap_samples, seed=bootstrap_seed
            )

            if variant == "A":
                t_cit_info = None
            else:
                t_cit = type_citations.get(variant)
                t_cov_vals = [
                    cov
                    for cov in (
                        _citation_coverage_for_record(r, gold) for r in tv_outputs
                    )
                    if cov is not None
                ]
                if t_cit is not None and t_cov_vals:
                    t_cov_ci = bootstrap_ci(
                        t_cov_vals, samples=bootstrap_samples, seed=bootstrap_seed
                    )
                    t_cit_info = {
                        "questions": t_cit["questions"],
                        "any_gold_cited": t_cit["any_gold_cited"],
                        "mean_gold_coverage": t_cit["mean_gold_coverage"],
                        "ci": t_cov_ci,
                    }
                else:
                    t_cit_info = None

            by_type_rows.append(
                {
                    "question_type": q_type,
                    "variant": variant,
                    "outcome": t_out,
                    "outcome_ci": t_acc_ci,
                    "citation": t_cit_info,
                }
            )

    evaluated_qids = {
        str(r.get("question_id", "")) for r in outputs if r.get("question_id")
    }
    return {
        "split": split,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "questions_path": questions_path.as_posix(),
        "outputs_path": outputs_path.as_posix(),
        "judgments_path": judgments_path.as_posix(),
        "total_split_questions": len(questions),
        "evaluated_questions": len(evaluated_qids),
        "bootstrap_samples": bootstrap_samples,
        "bootstrap_seed": bootstrap_seed,
        "judge_models": judge_models,
        "overall": overall_rows,
        "by_type": by_type_rows,
    }


def render_eval_report(data: Mapping[str, Any]) -> str:
    """Render computed evaluation metrics and CIs as a Markdown report."""
    split_title = str(data["split"]).upper()
    judge_models = ", ".join(data.get("judge_models") or []) or "none"
    samples = int(data["bootstrap_samples"])
    seed = int(data["bootstrap_seed"])

    lines: list[str] = [
        f"# LabelLens Evaluation Report ({split_title} Split)",
        "",
        (
            "> **AI-Generated Data Notice:** The benchmark questions (AI-drafted and AI-reviewed) "
            f"and the claim-support judgments (`{judge_models}`) are **AI-made and not human-checked**."
        ),
        "",
        f"- **Generated:** `{data['generated_at']}`",
        f"- **Questions covered:** `{data['evaluated_questions']}/{data['total_split_questions']}` from `{data['questions_path']}`",
        f"- **Saved outputs:** `{data['outputs_path']}`",
        f"- **Saved judgments:** `{data['judgments_path']}` (model: `{judge_models}`)",
        (
            f"- **Bootstrap intervals:** `95%` intervals over `{samples}` resamples (`seed={seed}`), resampling questions "
            "(for faithfulness, resampling per-answer claim-support shares across judged answers without errors)."
        ),
        "",
        "## Overall Results by Variant",
        "",
        (
            "| Variant | Outcome Accuracy (95% CI) | Outcome Counts (CA / WR / CR / MR; Err) | "
            "Gold Citation Coverage (95% CI) | Faithfulness (Claims; Per-Answer 95% CI) | "
            "Judge Errors | Generation Tokens (New / Cached / Total) | Uncached Seconds |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for row in data["overall"]:
        v = row["variant"]
        out = row["outcome"]
        out_n = out["total"]
        acc_cell = _fmt_pct_ci(
            out["accuracy"],
            row["outcome_ci"],
            detail=f"{out['correct_answer'] + out['correct_refusal']}/{out_n}; n={out_n}",
        )
        counts_cell = (
            f"{out['correct_answer']} / {out['wrong_refusal']} / "
            f"{out['correct_refusal']} / {out['missed_refusal']}; "
            f"Err={out['error']} (n={out_n})"
        )

        if v == "A":
            cit_cell = "n/a"
            faith_cell = "n/a"
            err_cell = "n/a"
        else:
            cit = row["citation"]
            if cit is None:
                cit_cell = "n/a"
            else:
                cit_n = cit["questions"]
                cit_cell = _fmt_pct_ci(
                    cit["mean_gold_coverage"],
                    cit["ci"],
                    detail=f"any={cit['any_gold_cited']}/{cit_n}; n={cit_n}",
                )

            faith = row["faithfulness"]
            if faith is None or faith["faithfulness"] is None:
                err_n = faith["judged_attempts"] if faith is not None else 0
                err_val = faith["errors"] if faith is not None else 0
                faith_cell = "n/a (n=0 claims)"
                err_cell = f"{err_val} (n={err_n})"
            else:
                claim_str = (
                    f"{faith['faithfulness'] * 100:.1f}% "
                    f"({faith['supported']}/{faith['claims']}, n={faith['claims']} claims)"
                )
                if faith["per_answer_ci"] is not None:
                    ci_lo, ci_hi = faith["per_answer_ci"]
                    ci_str = (
                        f"; per-answer shares CI [{ci_lo * 100:.1f}%, {ci_hi * 100:.1f}%] "
                        f"(n={faith['per_answer_n']} answers)"
                    )
                else:
                    ci_str = ""
                faith_cell = claim_str + ci_str
                err_cell = f"{faith['errors']} (n={faith['judged_attempts']})"

        tok = row["tokens"]
        tok_cell = (
            f"{tok['new']:,} / {tok['cached']:,} / {tok['total']:,} (n={tok['n']})"
        )

        timing = row["timing"]
        u_n = timing["uncached_records"]
        tot_n = timing["total_records"]
        if u_n > 0 and timing["seconds"] is not None:
            mean_s = float(timing["seconds"]) / u_n
            sec_cell = f"mean {mean_s:.2f}s, total {float(timing['seconds']):.2f}s (n={u_n}/{tot_n})"
        else:
            sec_cell = f"n/a (n=0/{tot_n})"

        lines.append(
            f"| {v} | {acc_cell} | {counts_cell} | {cit_cell} | "
            f"{faith_cell} | {err_cell} | {tok_cell} | {sec_cell} |"
        )

    lines.extend(
        [
            "",
            (
                "_Outcome counts legend:_ `CA` = `correct_answer`, `WR` = `wrong_refusal`, "
                "`CR` = `correct_refusal`, `MR` = `missed_refusal`, `Err` = `error`. "
                "Variant `A` produces uncited answers, so citation and faithfulness metrics are `n/a` (not `0`). "
                "Uncached seconds count only records with zero cached model calls and exclude rate-limit waits."
            ),
            "",
            "### Evaluation Judge Token Usage (`eval_judge`)",
            "",
            "| Variant | Judged Requests | Judge Tokens (New / Cached / Total) |",
            "| --- | --- | --- |",
        ]
    )
    for row in data["overall"]:
        v = row["variant"]
        if v == "A":
            lines.append("| A | n/a | n/a |")
            continue
        jt = row["faithfulness"]["judge_tokens"]
        lines.append(
            f"| {v} | {jt['requests']} (cached={jt['cached_requests']}; n={jt['requests']}) | "
            f"{jt['new_tokens']:,} / {jt['cached_tokens']:,} / {jt['total_tokens']:,} (n={jt['requests']}) |"
        )

    lines.extend(
        [
            "",
            "## Results by Question Type",
            "",
            "### Outcome Accuracy & Counts by Question Type",
            "",
            "| Question Type | Variant | Accuracy (95% CI) | Outcome Counts (CA / WR / CR / MR; Err) |",
            "| --- | --- | --- | --- |",
        ]
    )
    for row in data["by_type"]:
        out = row["outcome"]
        n = out["total"]
        acc_cell = _fmt_pct_ci(
            out["accuracy"],
            row["outcome_ci"],
            detail=f"{out['correct_answer'] + out['correct_refusal']}/{n}; n={n}",
        )
        counts_cell = (
            f"{out['correct_answer']} / {out['wrong_refusal']} / "
            f"{out['correct_refusal']} / {out['missed_refusal']}; "
            f"Err={out['error']} (n={n})"
        )
        lines.append(
            f"| `{row['question_type']}` | {row['variant']} | {acc_cell} | {counts_cell} |"
        )

    lines.extend(
        [
            "",
            "### Gold Citation Coverage by Question Type",
            "",
            "| Question Type | Variant | Any Gold Cited | Gold Citation Coverage (95% CI) |",
            "| --- | --- | --- | --- |",
        ]
    )
    for row in data["by_type"]:
        v = row["variant"]
        n_q = row["outcome"]["total"]
        if v == "A":
            lines.append(f"| `{row['question_type']}` | A | n/a | n/a |")
            continue
        cit = row["citation"]
        if cit is None:
            lines.append(
                f"| `{row['question_type']}` | {v} | n/a (no gold; n={n_q}) | n/a (no gold; n={n_q}) |"
            )
            continue
        cit_n = cit["questions"]
        cov_cell = _fmt_pct_ci(
            cit["mean_gold_coverage"],
            cit["ci"],
            detail=f"n={cit_n}",
        )
        lines.append(
            f"| `{row['question_type']}` | {v} | {cit['any_gold_cited']}/{cit_n} (n={cit_n}) | {cov_cell} |"
        )

    lines.append("")
    return "\n".join(lines)


def generate_eval_report(
    config: EvalReportConfig,
    *,
    use_test: bool = False,
    questions_path_override: Path | None = None,
    outputs_path_override: Path | None = None,
    judgments_path_override: Path | None = None,
    report_path_override: Path | None = None,
) -> tuple[Path, str, dict[str, Any]]:
    """Compute and write the Markdown evaluation report, returning (path, markdown, data)."""
    split, q_path, out_path, judg_path, rep_path = resolve_report_paths(
        config,
        use_test=use_test,
        questions_path_override=questions_path_override,
        outputs_path_override=outputs_path_override,
        judgments_path_override=judgments_path_override,
        report_path_override=report_path_override,
    )
    data = compute_eval_report_data(
        split=split,
        questions_path=q_path,
        outputs_path=out_path,
        judgments_path=judg_path,
        variants=config.variants,
        bootstrap_samples=config.bootstrap_samples,
        bootstrap_seed=config.bootstrap_seed,
    )
    markdown = render_eval_report(data)
    _write_text_atomic(rep_path, markdown)
    return rep_path, markdown, data


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a Markdown evaluation report using existing metric and bootstrap modules."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_EVAL_CONFIG_PATH,
        help="Path to configs/eval.yaml.",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Explicitly allow reading test split inputs and writing test report.",
    )
    parser.add_argument(
        "--questions",
        type=Path,
        default=None,
        help="Optional custom questions JSONL path (cannot target test files without --test).",
    )
    parser.add_argument(
        "--outputs",
        type=Path,
        default=None,
        help="Optional custom saved outputs JSONL path (cannot target test files without --test).",
    )
    parser.add_argument(
        "--judgments",
        type=Path,
        default=None,
        help="Optional custom saved judgments JSONL path (cannot target test files without --test).",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Optional custom output Markdown path (cannot target test files without --test).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    config = load_report_config(args.config)
    rep_path, markdown, _ = generate_eval_report(
        config,
        use_test=args.test,
        questions_path_override=args.questions,
        outputs_path_override=args.outputs,
        judgments_path_override=args.judgments,
        report_path_override=args.report,
    )
    print(f"Wrote evaluation report to {rep_path.as_posix()}\n")
    print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
