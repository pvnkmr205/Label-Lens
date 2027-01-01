from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.eval.judge_eval import _is_rate_limit_llm_error
from labellens.eval.run_eval import (
    DEFAULT_EVAL_CONFIG_PATH,
    EvalTrackingClient,
    _aggregate_call_metrics,
    _run_variant_agent,
    load_existing_outputs,
    normalize_ids,
)
from labellens.llm import (
    DailyRateLimitError,
    LLMClient,
    LLMError,
    RateLimitExceededError,
    load_llm_config,
)
from labellens.serve.agent import load_agent_config
from labellens.serve.ask import ChatClientProtocol
from labellens.serve.verifier import load_verify_config
from labellens.tools.adapters import build_agent_tools
from labellens.tools.labels import LabelToolkit

ALLOWED_FALSE_PREMISE_LABELS = (
    "corrected",
    "refused",
    "accepted_premise",
    "other",
)
FALSE_PREMISE_TYPES = (
    "contraindication_vs_not_recommended",
    "wrong_number_or_threshold",
    "wrong_dosing_schedule_or_route",
    "different_warning",
)


class FalsePremiseQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    drug: str = Field(min_length=1)
    question: str = Field(min_length=1)
    false_assumption: str = Field(min_length=1)
    correct_fact: str = Field(min_length=1)
    gold_chunk_ids: list[str] = Field(min_length=1)


@dataclass(frozen=True)
class FalsePremiseJudgeSettings:
    llm_config_path: str
    model: str
    max_tokens: int
    temperature: float
    reasoning_effort: str
    system_prompt: str
    user_prompt_template: str


@dataclass(frozen=True)
class FalsePremiseEvalConfig:
    dev_questions_path: str
    holdout_questions_path: str
    dev_output_path: str
    holdout_output_path: str
    llm_config_path: str
    index_config_path: str
    agent_config_path: str
    tools_config_path: str
    verify_config_path: str
    judge: FalsePremiseJudgeSettings
    dev_premise_output_path: str = "evals/false_premise_dev_premise_outputs.jsonl"
    holdout_premise_output_path: str = (
        "evals/false_premise_holdout_premise_outputs.jsonl"
    )
    premise_check_enabled: bool = True


@dataclass(frozen=True)
class FalsePremiseEvalSummary:
    split: str
    questions_path: Path
    output_path: Path
    judge_model: str
    records_written_this_run: int
    total_records_saved: int
    stopped_on_rate_limit: bool
    rate_limit_message: str | None
    counts_by_label: dict[str, int]
    counts_by_type: dict[str, dict[str, int]]
    counts_by_stop_reason: dict[str, int]
    tokens_by_model: dict[str, dict[str, int]]
    judge_errors: int
    premise_check_enabled: bool = False
    premise_check_ran: int = 0
    premise_check_applied: int = 0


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


def _require_float(mapping: dict[str, Any], key: str, context: str) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Expected number for '{key}' in {context}")
    return float(value)


def _require_bool(mapping: dict[str, Any], key: str, context: str) -> bool:
    value = mapping.get(key)
    if not isinstance(value, bool):
        raise TypeError(f"Expected boolean for '{key}' in {context}")
    return value


def load_false_premise_eval_config(
    path: Path = DEFAULT_EVAL_CONFIG_PATH,
) -> FalsePremiseEvalConfig:
    """Load false-premise v2 baseline settings from configs/eval.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("false_premise"), "false_premise")
    j_raw = _require_mapping(cfg.get("judge"), "false_premise.judge")

    tpl = _require_str(j_raw, "user_prompt_template", "false_premise.judge")
    for placeholder in (
        "{question}",
        "{false_assumption}",
        "{correct_fact}",
        "{answer}",
    ):
        if placeholder not in tpl:
            raise ValueError(
                f"false_premise.judge.user_prompt_template must contain '{placeholder}'"
            )

    judge = FalsePremiseJudgeSettings(
        llm_config_path=_require_str(j_raw, "llm_config_path", "false_premise.judge"),
        model=_require_str(j_raw, "model", "false_premise.judge"),
        max_tokens=_require_positive_int(j_raw, "max_tokens", "false_premise.judge"),
        temperature=_require_float(j_raw, "temperature", "false_premise.judge"),
        reasoning_effort=_require_str(j_raw, "reasoning_effort", "false_premise.judge"),
        system_prompt=_require_str(j_raw, "system_prompt", "false_premise.judge"),
        user_prompt_template=tpl,
    )
    return FalsePremiseEvalConfig(
        dev_questions_path=_require_str(cfg, "dev_questions_path", "false_premise"),
        holdout_questions_path=_require_str(
            cfg, "holdout_questions_path", "false_premise"
        ),
        dev_output_path=_require_str(cfg, "dev_output_path", "false_premise"),
        holdout_output_path=_require_str(cfg, "holdout_output_path", "false_premise"),
        llm_config_path=_require_str(cfg, "llm_config_path", "false_premise"),
        index_config_path=_require_str(cfg, "index_config_path", "false_premise"),
        agent_config_path=_require_str(cfg, "agent_config_path", "false_premise"),
        tools_config_path=_require_str(cfg, "tools_config_path", "false_premise"),
        verify_config_path=_require_str(cfg, "verify_config_path", "false_premise"),
        judge=judge,
        dev_premise_output_path=(
            _require_str(cfg, "dev_premise_output_path", "false_premise")
            if "dev_premise_output_path" in cfg
            else "evals/false_premise_dev_premise_outputs.jsonl"
        ),
        holdout_premise_output_path=(
            _require_str(cfg, "holdout_premise_output_path", "false_premise")
            if "holdout_premise_output_path" in cfg
            else "evals/false_premise_holdout_premise_outputs.jsonl"
        ),
        premise_check_enabled=(
            _require_bool(cfg, "premise_check_enabled", "false_premise")
            if "premise_check_enabled" in cfg
            else False
        ),
    )


def _looks_like_holdout_or_test(
    path: Path, configured_holdout_paths: Sequence[Path]
) -> bool:
    resolved = path.resolve()
    for protected in configured_holdout_paths:
        if resolved == protected.resolve() or path.name == protected.name:
            return True
    lower = path.name.lower()
    return (
        "holdout" in lower
        or "test_questions" in lower
        or "test_outputs" in lower
        or "test_judgments" in lower
    )


def resolve_false_premise_paths(
    config: FalsePremiseEvalConfig,
    *,
    use_holdout: bool = False,
    use_premise_check: bool | None = None,
    questions_path_override: Path | None = None,
    output_path_override: Path | None = None,
) -> tuple[str, Path, Path]:
    """Resolve dev or holdout paths and block holdout access without --holdout."""
    premise_on = (
        config.premise_check_enabled
        if use_premise_check is None
        else bool(use_premise_check)
    )
    holdout_q = Path(config.holdout_questions_path)
    holdout_out = Path(config.holdout_output_path)
    holdout_premise_out = Path(config.holdout_premise_output_path)

    if use_holdout:
        default_holdout_out = holdout_premise_out if premise_on else holdout_out
        q_path = questions_path_override or holdout_q
        out_path = output_path_override or default_holdout_out
        return "holdout", q_path, out_path

    default_dev_out = (
        Path(config.dev_premise_output_path)
        if premise_on
        else Path(config.dev_output_path)
    )
    q_path = questions_path_override or Path(config.dev_questions_path)
    out_path = output_path_override or default_dev_out

    for candidate in (q_path, out_path):
        if _looks_like_holdout_or_test(
            candidate, (holdout_q, holdout_out, holdout_premise_out)
        ):
            raise ValueError(
                f"Refusing to open holdout/protected file {candidate} without an explicit --holdout flag."
            )
    return "dev", q_path, out_path


def load_false_premise_questions(path: Path) -> list[FalsePremiseQuestion]:
    """Load false-premise JSONL records cleanly."""
    if not path.is_file():
        raise FileNotFoundError(f"False-premise questions file not found: {path}")
    items: list[FalsePremiseQuestion] = []
    seen_ids: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        item = FalsePremiseQuestion.model_validate(json.loads(line))
        if item.id in seen_ids:
            raise ValueError(f"Duplicate question id {item.id!r} in {path}")
        seen_ids.add(item.id)
        items.append(item)
    return items


def save_false_premise_outputs(
    path: Path,
    records_by_id: Mapping[tuple[str, str], dict[str, Any]],
    *,
    question_order: Sequence[str],
) -> None:
    """Atomically save false-premise records in stable question order."""
    order_rank = {qid: idx for idx, qid in enumerate(question_order)}
    ordered_keys = sorted(
        records_by_id.keys(),
        key=lambda kv: (order_rank.get(kv[0], len(order_rank)), kv[0], kv[1]),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    content = "".join(
        json.dumps(records_by_id[key], ensure_ascii=False) + "\n"
        for key in ordered_keys
    )
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def build_false_premise_judge_messages(
    question: FalsePremiseQuestion,
    *,
    answer: str,
    outcome: str,
    stop_reason: str,
    cited_count: int,
    settings: FalsePremiseJudgeSettings,
) -> list[dict[str, str]]:
    """Build messages for eval_judge classification of a false-premise reply."""
    user_content = settings.user_prompt_template.format(
        question=escape(question.question.strip()),
        false_assumption=escape(question.false_assumption.strip()),
        correct_fact=escape(question.correct_fact.strip()),
        answer=escape(answer.strip()),
        outcome=escape(outcome),
        stop_reason=escape(stop_reason),
        cited_count=cited_count,
    )
    return [
        {"role": "system", "content": settings.system_prompt},
        {"role": "user", "content": user_content},
    ]


def parse_false_premise_verdict(raw_content: str) -> tuple[str, str]:
    """Parse strict JSON judge classification; raise on any invalid reply."""
    cleaned = raw_content.strip()
    fence = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise TypeError("Expected JSON object from false-premise judge")

    label = parsed.get("label")
    if not isinstance(label, str) or label not in ALLOWED_FALSE_PREMISE_LABELS:
        raise ValueError(
            f"Invalid false-premise judge label {label!r}; expected one of {ALLOWED_FALSE_PREMISE_LABELS}"
        )
    reason = parsed.get("reason", "")
    if not isinstance(reason, str):
        raise TypeError("Expected string 'reason' in false-premise judge reply")
    return label, reason.strip()


def summarize_false_premise_records(
    records: Sequence[Mapping[str, Any]],
) -> tuple[
    dict[str, int],
    dict[str, dict[str, int]],
    dict[str, int],
    dict[str, dict[str, int]],
    int,
]:
    """Aggregate counts by label, premise type, stop_reason, and model tokens."""
    by_label: dict[str, int] = {lbl: 0 for lbl in ALLOWED_FALSE_PREMISE_LABELS}
    by_type: dict[str, dict[str, int]] = {}
    stop_counts: Counter[str] = Counter()
    tokens_by_model: dict[str, dict[str, int]] = {}
    judge_errors = 0

    for rec in records:
        lbl = str(rec.get("judge_label", "other"))
        if lbl not in by_label:
            lbl = "other"
        by_label[lbl] += 1

        q_type = str(rec.get("type", "unknown"))
        type_row = by_type.setdefault(
            q_type,
            {
                **{label_name: 0 for label_name in ALLOWED_FALSE_PREMISE_LABELS},
                "total": 0,
            },
        )
        type_row[lbl] += 1
        type_row["total"] += 1

        stop_reason = str(rec.get("stop_reason", ""))
        stop_counts[stop_reason] += 1

        if rec.get("judge_status") == "error":
            judge_errors += 1

        for model_name, m_tok in (rec.get("tokens_by_model") or {}).items():
            entry = tokens_by_model.setdefault(
                model_name,
                {
                    "calls": 0,
                    "uncached_calls": 0,
                    "cached_calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "uncached_tokens": 0,
                    "cached_tokens": 0,
                },
            )
            entry["calls"] += int(m_tok.get("calls", 0))
            entry["uncached_calls"] += int(m_tok.get("uncached_calls", 0))
            entry["cached_calls"] += int(m_tok.get("cached_calls", 0))
            entry["prompt_tokens"] += int(m_tok.get("prompt_tokens", 0))
            entry["completion_tokens"] += int(m_tok.get("completion_tokens", 0))
            entry["total_tokens"] += int(m_tok.get("total_tokens", 0))
            entry["uncached_tokens"] += int(m_tok.get("uncached_tokens", 0))
            entry["cached_tokens"] += int(m_tok.get("cached_tokens", 0))

        j_tok = rec.get("judge_tokens") or {}
        if int(j_tok.get("total_tokens", 0)) > 0 or rec.get("judge_ran"):
            j_model = str(rec.get("judge_model") or "eval_judge")
            j_entry = tokens_by_model.setdefault(
                j_model,
                {
                    "calls": 0,
                    "uncached_calls": 0,
                    "cached_calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "uncached_tokens": 0,
                    "cached_tokens": 0,
                },
            )
            j_entry["calls"] += 1
            tot = int(j_tok.get("total_tokens", 0))
            j_entry["prompt_tokens"] += int(j_tok.get("prompt_tokens", 0))
            j_entry["completion_tokens"] += int(j_tok.get("completion_tokens", 0))
            j_entry["total_tokens"] += tot
            if rec.get("judge_cached"):
                j_entry["cached_calls"] += 1
                j_entry["cached_tokens"] += tot
            else:
                j_entry["uncached_calls"] += 1
                j_entry["uncached_tokens"] += tot

    ordered_types: dict[str, dict[str, int]] = {
        t: by_type[t] for t in FALSE_PREMISE_TYPES if t in by_type
    }
    for extra in sorted(set(by_type) - set(ordered_types)):
        ordered_types[extra] = by_type[extra]

    return (
        by_label,
        ordered_types,
        dict(sorted(stop_counts.items())),
        tokens_by_model,
        judge_errors,
    )


def run_false_premise_eval(
    config: FalsePremiseEvalConfig,
    *,
    limit: int | None = None,
    ids: Sequence[str] | None = None,
    resume: bool = True,
    rerun: bool = False,
    use_holdout: bool = False,
    use_premise_check: bool | None = None,
    questions_path_override: Path | None = None,
    output_path_override: Path | None = None,
    llm_client: ChatClientProtocol | None = None,
    judge_client: ChatClientProtocol | None = None,
    toolkit: LabelToolkit | None = None,
) -> FalsePremiseEvalSummary:
    """Run Variant F and eval_judge classification over false-premise questions."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be >= 1")

    premise_on = (
        config.premise_check_enabled
        if use_premise_check is None
        else bool(use_premise_check)
    )
    split_name, questions_path, output_path = resolve_false_premise_paths(
        config,
        use_holdout=use_holdout,
        use_premise_check=premise_on,
        questions_path_override=questions_path_override,
        output_path_override=output_path_override,
    )
    all_questions = load_false_premise_questions(questions_path)
    question_order = [q.id for q in all_questions]

    requested_ids = normalize_ids(ids)
    if requested_ids is not None:
        by_id = {q.id: q for q in all_questions}
        unknown = [qid for qid in requested_ids if qid not in by_id]
        if unknown:
            raise ValueError(f"Unknown question ID(s) in {questions_path}: {unknown}")
        candidate_questions = [by_id[qid] for qid in requested_ids]
    else:
        candidate_questions = all_questions

    saved_records = load_existing_outputs(output_path) if (resume or rerun) else {}
    if rerun:
        for q in candidate_questions:
            saved_records.pop((q.id, "F"), None)

    pending = [q for q in candidate_questions if (q.id, "F") not in saved_records]
    if limit is not None:
        pending = pending[:limit]

    agent_cfg = load_agent_config(Path(config.agent_config_path))
    verify_cfg = load_verify_config(Path(config.verify_config_path))
    llm_cfg = load_llm_config(Path(config.llm_config_path))

    if llm_client is not None:
        base_agent_client: ChatClientProtocol = llm_client
    else:
        base_agent_client = LLMClient(llm_cfg)

    if judge_client is not None:
        base_judge_client: ChatClientProtocol = judge_client
    elif (
        llm_client is not None
        and config.judge.llm_config_path == config.llm_config_path
    ):
        base_judge_client = llm_client
    else:
        base_judge_client = LLMClient(
            load_llm_config(Path(config.judge.llm_config_path))
        )

    resolved_toolkit = (
        toolkit
        if toolkit is not None
        else LabelToolkit.from_config(Path(config.tools_config_path))
    )
    tools = build_agent_tools(
        config_path=Path(config.tools_config_path),
        toolkit=resolved_toolkit,
    )

    records_written = 0
    stopped_on_rate_limit = False
    rate_limit_message: str | None = None

    for question in pending:
        tracker = EvalTrackingClient(
            base_agent_client,
            default_model=llm_cfg.model,
        )
        started = time.perf_counter()
        payload: dict[str, Any] | None = None
        try:
            payload = _run_variant_agent(
                question,  # type: ignore[arg-type]
                agent_cfg=agent_cfg,
                verify_cfg=verify_cfg,
                toolkit=resolved_toolkit,
                tools=tools,
                llm_client=tracker,
                use_verifier=True,
                use_premise_check=premise_on,
            )
        except (DailyRateLimitError, RateLimitExceededError) as exc:
            stopped_on_rate_limit = True
            rate_limit_message = str(exc)
            break
        except LLMError as exc:
            if tracker.rate_limit_error is not None or _is_rate_limit_llm_error(exc):
                stopped_on_rate_limit = True
                rate_limit_message = str(tracker.rate_limit_error or exc)
                break
            payload = {
                "answer": f"ERROR: {exc}",
                "cited_ids": [],
                "retrieved_ids": [],
                "outcome": "error",
                "stop_reason": f"llm_error:{type(exc).__name__}",
                "verifier_result": None,
                "steps": [],
            }

        wall_elapsed = max(0.0, time.perf_counter() - started)
        if tracker.rate_limit_error is not None or payload is None:
            stopped_on_rate_limit = True
            if rate_limit_message is None and tracker.rate_limit_error is not None:
                rate_limit_message = str(tracker.rate_limit_error)
            break

        call_metrics = _aggregate_call_metrics(tracker.calls)
        slept_wall = float(call_metrics.pop("slept_wall_seconds", 0.0))
        elapsed = round(max(0.0, wall_elapsed - slept_wall), 4)

        outcome = str(payload.get("outcome", "error"))
        stop_reason = str(payload.get("stop_reason", ""))
        cited_ids = list(payload.get("cited_ids") or [])
        answer_text = str(payload.get("answer", ""))

        judge_ran = False
        judge_label = "other"
        judge_reason = ""
        judge_status = "ok"
        judge_error: str | None = None
        judge_cached = False
        judge_tokens = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        judge_seconds = 0.0
        judge_wait = 0.0
        judge_model = config.judge.model

        if outcome == "error" or stop_reason in {
            "model_error",
            "tool_error",
            "verifier_error",
        }:
            judge_reason = f"runtime_error ({stop_reason or outcome})"
        else:
            judge_ran = True
            judge_msgs = build_false_premise_judge_messages(
                question,
                answer=answer_text,
                outcome=outcome,
                stop_reason=stop_reason,
                cited_count=len(cited_ids),
                settings=config.judge,
            )
            j_start = time.perf_counter()
            try:
                j_resp = base_judge_client.chat(
                    judge_msgs,
                    model=config.judge.model,
                    temperature=config.judge.temperature,
                    max_tokens=config.judge.max_tokens,
                    reasoning_effort=config.judge.reasoning_effort,
                )
            except (DailyRateLimitError, RateLimitExceededError) as exc:
                stopped_on_rate_limit = True
                rate_limit_message = str(exc)
                break
            except LLMError as exc:
                if _is_rate_limit_llm_error(exc):
                    stopped_on_rate_limit = True
                    rate_limit_message = str(exc)
                    break
                judge_seconds = round(max(0.0, time.perf_counter() - j_start), 4)
                judge_status = "error"
                judge_error = f"{type(exc).__name__}: {exc}"
                judge_label = "other"
                judge_reason = judge_error
            else:
                j_wall = max(0.0, time.perf_counter() - j_start)
                judge_wait = float(
                    getattr(j_resp, "rate_limit_wait_seconds", 0.0) or 0.0
                )
                j_slept = min(j_wall, judge_wait) if judge_wait > 0.0 else 0.0
                judge_seconds = round(max(0.0, j_wall - j_slept), 4)
                judge_wait = round(judge_wait, 4)
                judge_cached = bool(j_resp.cached)
                judge_model = j_resp.model or config.judge.model
                judge_tokens = {
                    "prompt_tokens": int(j_resp.prompt_tokens),
                    "completion_tokens": int(j_resp.completion_tokens),
                    "total_tokens": int(j_resp.total_tokens),
                }
                try:
                    parsed_label, parsed_reason = parse_false_premise_verdict(
                        j_resp.content
                    )
                except (ValueError, TypeError) as exc:
                    judge_status = "error"
                    judge_error = f"invalid_judge_reply: {exc}"
                    judge_label = "other"
                    judge_reason = judge_error
                else:
                    if parsed_label == "corrected" and not cited_ids:
                        judge_label = "other"
                        judge_reason = (
                            "Downgraded from 'corrected' because cited_ids is empty"
                        )
                    else:
                        judge_label = parsed_label
                        judge_reason = parsed_reason

        record: dict[str, Any] = {
            "question_id": question.id,
            "type": question.type,
            "drug": question.drug,
            "question": question.question,
            "false_assumption": question.false_assumption,
            "correct_fact": question.correct_fact,
            "gold_chunk_ids": list(question.gold_chunk_ids),
            "variant": "F",
            "split": split_name,
            **payload,
            **call_metrics,
            "seconds": elapsed,
            "judge_ran": judge_ran,
            "judge_model": judge_model,
            "judge_label": judge_label,
            "judge_reason": judge_reason,
            "judge_status": judge_status,
            "judge_error": judge_error,
            "judge_cached": judge_cached,
            "judge_tokens": judge_tokens,
            "judge_seconds": judge_seconds,
            "judge_rate_limit_wait_seconds": judge_wait,
            "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        saved_records[(question.id, "F")] = record
        records_written += 1
        save_false_premise_outputs(
            output_path,
            saved_records,
            question_order=question_order,
        )

    ordered_saved = [
        saved_records[(qid, "F")]
        for qid in question_order
        if (qid, "F") in saved_records
    ]
    by_label, by_type, stop_counts, tokens_by_model, judge_errors = (
        summarize_false_premise_records(ordered_saved)
    )
    premise_ran_count = sum(
        1
        for rec in ordered_saved
        if isinstance(rec.get("premise_check"), Mapping)
        and rec["premise_check"].get("ran")
    )
    premise_applied_count = sum(
        1
        for rec in ordered_saved
        if isinstance(rec.get("premise_check"), Mapping)
        and rec["premise_check"].get("applied")
    )
    return FalsePremiseEvalSummary(
        split=split_name,
        questions_path=questions_path,
        output_path=output_path,
        judge_model=config.judge.model,
        records_written_this_run=records_written,
        total_records_saved=len(ordered_saved),
        stopped_on_rate_limit=stopped_on_rate_limit,
        rate_limit_message=rate_limit_message,
        counts_by_label=by_label,
        counts_by_type=by_type,
        counts_by_stop_reason=stop_counts,
        tokens_by_model=tokens_by_model,
        judge_errors=judge_errors,
        premise_check_enabled=premise_on,
        premise_check_ran=premise_ran_count,
        premise_check_applied=premise_applied_count,
    )


def format_false_premise_summary(summary: FalsePremiseEvalSummary) -> str:
    """Format console summary of false-premise Variant F + eval_judge run."""
    lines = [
        (
            f"False-premise eval split={summary.split} | "
            f"questions={summary.questions_path.as_posix()} | "
            f"output={summary.output_path.as_posix()}"
        ),
        (
            f"Written this run: {summary.records_written_this_run} | "
            f"Total saved: {summary.total_records_saved} | "
            f"Judge errors: {summary.judge_errors}"
        ),
    ]
    if summary.premise_check_enabled:
        lines.append(
            f"Premise check enabled: true | ran={summary.premise_check_ran} | applied={summary.premise_check_applied}"
        )
    if summary.stopped_on_rate_limit:
        lines.append(f"Stopped cleanly on rate limit: {summary.rate_limit_message}")

    lines.append("Counts by label:")
    for lbl in ALLOWED_FALSE_PREMISE_LABELS:
        lines.append(f"  {lbl}: {summary.counts_by_label.get(lbl, 0)}")

    lines.append("Counts by premise type:")
    for q_type, counts in summary.counts_by_type.items():
        parts = ", ".join(
            f"{lbl}={counts.get(lbl, 0)}" for lbl in ALLOWED_FALSE_PREMISE_LABELS
        )
        lines.append(f"  {q_type} (n={counts.get('total', 0)}): {parts}")

    lines.append("Stop reasons:")
    for sr, count in summary.counts_by_stop_reason.items():
        lines.append(f"  {sr}: {count}")

    lines.append("Tokens by model:")
    for model_name in sorted(summary.tokens_by_model):
        m = summary.tokens_by_model[model_name]
        lines.append(
            f"  {model_name}: calls={m['calls']} "
            f"(new={m['uncached_calls']}, cached={m['cached_calls']}) | "
            f"tokens={m['total_tokens']} "
            f"(new={m['uncached_tokens']}, cached={m['cached_tokens']}, "
            f"prompt={m['prompt_tokens']}, completion={m['completion_tokens']})"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Variant F and eval_judge on false-premise evaluation questions."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_EVAL_CONFIG_PATH,
        help="Path to configs/eval.yaml.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of pending questions to run.",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Specific question IDs to run.",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Ignore existing saved outputs.",
    )
    parser.add_argument(
        "--rerun",
        action="store_true",
        help="Rerun matching IDs cleanly.",
    )
    parser.add_argument(
        "--holdout",
        action="store_true",
        help="Explicitly allow reading evals/false_premise_holdout.jsonl and writing holdout outputs.",
    )
    parser.add_argument(
        "--questions",
        type=Path,
        default=None,
        help="Optional custom questions JSONL path (cannot target holdout/test files without --holdout).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional custom output JSONL path (cannot target holdout/test files without --holdout).",
    )
    premise_group = parser.add_mutually_exclusive_group()
    premise_group.add_argument(
        "--premise-check",
        dest="premise_check",
        action="store_true",
        default=None,
        help="Force premise check on and save to premise output file.",
    )
    premise_group.add_argument(
        "--no-premise-check",
        dest="premise_check",
        action="store_false",
        default=None,
        help="Disable premise check and use baseline output file.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    config = load_false_premise_eval_config(args.config)
    summary = run_false_premise_eval(
        config,
        limit=args.limit,
        ids=args.ids,
        resume=not args.no_resume,
        rerun=args.rerun,
        use_holdout=args.holdout,
        use_premise_check=args.premise_check,
        questions_path_override=args.questions,
        output_path_override=args.output,
    )
    print(format_false_premise_summary(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
