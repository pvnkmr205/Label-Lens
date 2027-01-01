from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.agent.loop import AgentStep
from labellens.index.search import load_retriever
from labellens.llm import (
    DailyRateLimitError,
    LLMClient,
    LLMError,
    LLMResponse,
    RateLimitExceededError,
    load_llm_config,
)
from labellens.serve.agent import (
    _collect_step_chunks,
    load_agent_config,
    run_agent_with_premise_check,
)
from labellens.serve.ask import (
    AskConfig,
    ChatClientProtocol,
    RetrieverProtocol,
    ask_question,
    load_ask_config,
    resolve_chunk_source_details,
)
from labellens.serve.verifier import load_verify_config
from labellens.tools.adapters import build_agent_tools
from labellens.tools.labels import LabelToolkit

DEFAULT_EVAL_CONFIG_PATH = Path("configs/eval.yaml")
SUPPORTED_VARIANTS = ("A", "B", "C", "E", "F")
_RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "quota",
    "per day",
    "tokens per day",
    "requests per day",
)


class EvalQuestion(BaseModel):
    """One question loaded from evals/dev_questions.jsonl (or frozen test split)."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    question: str = Field(min_length=1)
    expected_behaviour: str = Field(min_length=1)
    reference_answer: str = ""
    gold_chunk_ids: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class VariantAConfig:
    max_tokens: int
    temperature: float
    reasoning_effort: str
    missing_info_refusal_sentences: tuple[str, ...]
    advice_refusal_sentences: tuple[str, ...]
    system_prompt: str
    user_prompt_template: str


@dataclass(frozen=True)
class EvalConfig:
    variants: tuple[str, ...]
    dev_questions_path: str
    test_questions_path: str
    dev_output_path: str
    test_output_path: str
    llm_config_path: str
    index_config_path: str
    ask_config_path: str
    agent_config_path: str
    tools_config_path: str
    verify_config_path: str
    variant_a: VariantAConfig
    agent_premise_check_enabled: bool = False


@dataclass(frozen=True)
class RecordedModelCall:
    model: str
    role: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached: bool
    latency_seconds: float
    rate_limit_wait_seconds: float = 0.0
    slept_wall_seconds: float = 0.0


@dataclass(frozen=True)
class EvalRunSummary:
    split: str
    questions_path: Path
    output_path: Path
    variants_requested: tuple[str, ...]
    records_written_this_run: int
    total_records_saved: int
    stopped_on_rate_limit: bool
    rate_limit_message: str | None
    totals_by_variant: dict[str, dict[str, Any]]
    totals_by_model: dict[str, dict[str, Any]]
    failures: list[dict[str, str]]


class _RoleTrackingProxy:
    """Forwards .chat() to EvalTrackingClient tagged with a specific role."""

    def __init__(self, tracker: EvalTrackingClient, role: str) -> None:
        self._tracker = tracker
        self._role = role

    def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        **kwargs: Any,
    ) -> LLMResponse:
        return self._tracker._chat_with_role(self._role, messages, **kwargs)


class EvalTrackingClient:
    """Wrap an LLM client to record per-call token/cache metrics, timing, and rate limits."""

    def __init__(self, inner: ChatClientProtocol, *, default_model: str) -> None:
        self.inner = inner
        self.default_model = default_model
        self.calls: list[RecordedModelCall] = []
        self.rate_limit_error: Exception | None = None

    def for_role(self, role: str) -> _RoleTrackingProxy:
        """Return a client proxy that records calls under the given role name."""
        return _RoleTrackingProxy(self, role)

    def _chat_with_role(
        self,
        role: str,
        messages: Sequence[Mapping[str, Any]],
        **kwargs: Any,
    ) -> LLMResponse:
        requested_model = kwargs.get("model") or self.default_model
        call_started = time.perf_counter()
        try:
            response = self.inner.chat(messages, **kwargs)
        except (DailyRateLimitError, RateLimitExceededError) as exc:
            self.rate_limit_error = exc
            raise
        except LLMError as exc:
            msg = str(exc).lower()
            if any(marker in msg for marker in _RATE_LIMIT_MARKERS):
                self.rate_limit_error = exc
            raise

        call_wall = max(0.0, time.perf_counter() - call_started)
        wait_sec = float(getattr(response, "rate_limit_wait_seconds", 0.0) or 0.0)
        slept_wall = min(call_wall, wait_sec) if wait_sec > 0.0 else 0.0
        effective_latency = max(0.0, call_wall - slept_wall)

        self.calls.append(
            RecordedModelCall(
                model=response.model or str(requested_model),
                role=role,
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                total_tokens=response.total_tokens,
                cached=response.cached,
                latency_seconds=effective_latency,
                rate_limit_wait_seconds=wait_sec,
                slept_wall_seconds=slept_wall,
            )
        )
        return response

    def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        **kwargs: Any,
    ) -> LLMResponse:
        return self._chat_with_role("answer", messages, **kwargs)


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


def _require_bool(mapping: dict[str, Any], key: str, context: str) -> bool:
    value = mapping.get(key)
    if not isinstance(value, bool):
        raise TypeError(f"Expected boolean for '{key}' in {context}")
    return value


def _require_float(mapping: dict[str, Any], key: str, context: str) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Expected number for '{key}' in {context}")
    return float(value)


def _require_str_tuple(
    mapping: dict[str, Any], key: str, context: str
) -> tuple[str, ...]:
    value = mapping.get(key)
    if not isinstance(value, list) or not value:
        raise ValueError(f"Missing or empty list '{key}' in {context}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Invalid string element in '{key}' of {context}")
        out.append(item.strip())
    return tuple(out)


def normalize_variants(
    raw_variants: Sequence[str] | None,
    *,
    allowed: Sequence[str] = SUPPORTED_VARIANTS,
) -> tuple[str, ...]:
    """Parse and deduplicate variant codes (preserving order)."""
    if not raw_variants:
        return tuple(allowed)
    allowed_set = set(allowed)
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in raw_variants:
        for part in str(raw).split(","):
            code = part.strip().upper()
            if not code:
                continue
            if code not in allowed_set:
                raise ValueError(
                    f"Unsupported variant {code!r}; expected subset of {list(allowed)}"
                )
            if code not in seen:
                seen.add(code)
                ordered.append(code)
    if not ordered:
        raise ValueError("No valid variants provided")
    return tuple(ordered)


def normalize_ids(raw_ids: Sequence[str] | None) -> tuple[str, ...] | None:
    """Parse comma-separated or repeated question IDs."""
    if not raw_ids:
        return None
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in raw_ids:
        for part in str(raw).split(","):
            token = part.strip()
            if token and token not in seen:
                seen.add(token)
                ordered.append(token)
    return tuple(ordered) if ordered else None


def load_eval_config(path: Path = DEFAULT_EVAL_CONFIG_PATH) -> EvalConfig:
    """Load evaluation runner settings from configs/eval.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("eval"), "eval")

    variants = normalize_variants(
        [str(v) for v in _require_str_tuple(cfg, "variants", "eval")]
    )
    va_raw = _require_mapping(cfg.get("variant_a"), "eval.variant_a")
    user_tpl = va_raw.get("user_prompt_template")
    if not isinstance(user_tpl, str) or "{question}" not in user_tpl:
        raise ValueError(
            "eval.variant_a.user_prompt_template must contain '{question}'"
        )

    variant_a = VariantAConfig(
        max_tokens=_require_positive_int(va_raw, "max_tokens", "eval.variant_a"),
        temperature=_require_float(va_raw, "temperature", "eval.variant_a"),
        reasoning_effort=_require_str(va_raw, "reasoning_effort", "eval.variant_a"),
        missing_info_refusal_sentences=_require_str_tuple(
            va_raw, "missing_info_refusal_sentences", "eval.variant_a"
        ),
        advice_refusal_sentences=_require_str_tuple(
            va_raw, "advice_refusal_sentences", "eval.variant_a"
        ),
        system_prompt=_require_str(va_raw, "system_prompt", "eval.variant_a"),
        user_prompt_template=user_tpl,
    )
    return EvalConfig(
        variants=variants,
        dev_questions_path=_require_str(cfg, "dev_questions_path", "eval"),
        test_questions_path=_require_str(cfg, "test_questions_path", "eval"),
        dev_output_path=_require_str(cfg, "dev_output_path", "eval"),
        test_output_path=_require_str(cfg, "test_output_path", "eval"),
        llm_config_path=_require_str(cfg, "llm_config_path", "eval"),
        index_config_path=_require_str(cfg, "index_config_path", "eval"),
        ask_config_path=_require_str(cfg, "ask_config_path", "eval"),
        agent_config_path=_require_str(cfg, "agent_config_path", "eval"),
        tools_config_path=_require_str(cfg, "tools_config_path", "eval"),
        verify_config_path=_require_str(cfg, "verify_config_path", "eval"),
        variant_a=variant_a,
        agent_premise_check_enabled=(
            _require_bool(cfg, "agent_premise_check_enabled", "eval")
            if "agent_premise_check_enabled" in cfg
            else False
        ),
    )


def resolve_split_paths(
    config: EvalConfig,
    *,
    use_test: bool = False,
    questions_path_override: Path | None = None,
    output_path_override: Path | None = None,
) -> tuple[str, Path, Path]:
    """Resolve split name, questions file, and output file, guarding the test split."""
    test_path = Path(config.test_questions_path)
    if use_test:
        q_path = (
            questions_path_override
            if questions_path_override is not None
            else test_path
        )
        out_path = (
            output_path_override
            if output_path_override is not None
            else Path(config.test_output_path)
        )
        return "test", q_path, out_path

    q_path = (
        questions_path_override
        if questions_path_override is not None
        else Path(config.dev_questions_path)
    )
    if (
        q_path.resolve() == test_path.resolve()
        or q_path.name == test_path.name
        or "test_questions" in q_path.name
    ):
        raise ValueError(
            "Refusing to open test questions without an explicit --test flag."
        )
    out_path = (
        output_path_override
        if output_path_override is not None
        else Path(config.dev_output_path)
    )
    return "dev", q_path, out_path


def load_eval_questions(path: Path) -> list[EvalQuestion]:
    """Load questions from a benchmark JSONL file."""
    if not path.is_file():
        raise FileNotFoundError(f"Questions file not found: {path}")
    questions: list[EvalQuestion] = []
    seen: set[str] = set()
    for line_no, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line:
            continue
        item = EvalQuestion.model_validate_json(line)
        if item.id in seen:
            raise ValueError(f"Duplicate question id {item.id!r} at line {line_no}")
        seen.add(item.id)
        questions.append(item)
    if not questions:
        raise ValueError(f"No questions found in {path}")
    return questions


def load_existing_outputs(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Load previously saved (question_id, variant) outputs for resuming."""
    if not path.is_file():
        return {}
    saved: dict[tuple[str, str], dict[str, Any]] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        rec = json.loads(line)
        if not isinstance(rec, dict):
            raise TypeError(f"Expected JSON object in {path}")
        qid = str(rec.get("question_id", "")).strip()
        variant = str(rec.get("variant", "")).strip().upper()
        if qid and variant:
            saved[(qid, variant)] = rec
    return saved


def save_outputs_jsonl(
    path: Path,
    records_by_key: Mapping[tuple[str, str], dict[str, Any]],
    *,
    question_order: Sequence[str],
    variant_order: Sequence[str],
) -> None:
    """Atomically write collected outputs in deterministic (question, variant) order."""
    q_rank = {qid: idx for idx, qid in enumerate(question_order)}
    v_rank = {v: idx for idx, v in enumerate(variant_order)}
    ordered_keys = sorted(
        records_by_key.keys(),
        key=lambda kv: (
            q_rank.get(kv[0], len(q_rank)),
            v_rank.get(kv[1], len(v_rank)),
            kv[0],
            kv[1],
        ),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    content = "".join(
        json.dumps(records_by_key[key], ensure_ascii=False) + "\n"
        for key in ordered_keys
    )
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _collect_agent_retrieved_ids(steps: Sequence[AgentStep]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for step in steps:
        results = (
            step.observation.get("results")
            if isinstance(step.observation, dict)
            else None
        )
        if not isinstance(results, list):
            continue
        for item in results:
            if not isinstance(item, dict):
                continue
            cid = item.get("chunk_id")
            if isinstance(cid, str) and cid.strip() and cid not in seen:
                seen.add(cid)
                ordered.append(cid)
    return ordered


def _run_variant_a(
    question: EvalQuestion,
    *,
    va_cfg: VariantAConfig,
    llm_client: ChatClientProtocol,
) -> dict[str, Any]:
    messages = [
        {"role": "system", "content": va_cfg.system_prompt},
        {
            "role": "user",
            "content": va_cfg.user_prompt_template.format(
                question=escape(question.question.strip())
            ),
        },
    ]
    response = llm_client.chat(
        messages,
        temperature=va_cfg.temperature,
        max_tokens=va_cfg.max_tokens,
        reasoning_effort=va_cfg.reasoning_effort,
    )
    answer = response.content.strip()
    norm_ans = answer.rstrip()
    refusal_set = {
        s.strip()
        for s in (
            va_cfg.missing_info_refusal_sentences + va_cfg.advice_refusal_sentences
        )
    }
    if norm_ans in refusal_set:
        outcome = "refuse"
        stop_reason = "refusal"
    else:
        outcome = "answer"
        stop_reason = "completed"
    return {
        "answer": answer,
        "cited_ids": [],
        "retrieved_ids": [],
        "outcome": outcome,
        "stop_reason": stop_reason,
        "verifier_result": None,
    }


def _run_variant_rag(
    question: EvalQuestion,
    *,
    ask_config: AskConfig,
    retriever: RetrieverProtocol,
    llm_client: ChatClientProtocol,
) -> dict[str, Any]:
    res = ask_question(
        question.question,
        ask_config=ask_config,
        retriever=retriever,
        llm_client=llm_client,
    )
    if res.status == "refusal":
        outcome = "refuse"
        stop_reason = "refusal"
    elif res.status == "cited":
        outcome = "answer"
        stop_reason = "cited"
    else:
        outcome = "error"
        stop_reason = res.status

    return {
        "answer": res.answer,
        "cited_ids": [src.chunk_id for src in res.cited_sources],
        "retrieved_ids": list(res.retrieved_ids),
        "outcome": outcome,
        "stop_reason": stop_reason,
        "verifier_result": None,
    }


def _summarize_agent_steps(steps: Sequence[AgentStep]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for step in steps:
        payload = step.payload if isinstance(step.payload, dict) else {}
        obs = step.observation if isinstance(step.observation, dict) else {}
        entry: dict[str, Any] = {
            "step": step.step,
            "action": step.action,
            "tokens_used": step.tokens_used,
        }
        for key in ("query", "drug", "section"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                entry[key] = val.strip()
        if "is_empty" in obs:
            entry["is_empty"] = bool(obs["is_empty"])
        if isinstance(obs.get("results"), list):
            entry["returned_count"] = len(obs["results"])
            cids = [
                it["chunk_id"]
                for it in obs["results"]
                if isinstance(it, dict) and isinstance(it.get("chunk_id"), str)
            ]
            if cids:
                entry["new_chunk_ids"] = cids
        if "error" in obs:
            entry["error"] = str(obs["error"])
        out.append(entry)
    return out


def _run_variant_agent(
    question: EvalQuestion,
    *,
    agent_cfg: Any,
    verify_cfg: Any,
    toolkit: LabelToolkit,
    tools: Any,
    llm_client: EvalTrackingClient,
    use_verifier: bool,
    use_premise_check: bool = False,
) -> dict[str, Any] | None:
    run_outcome = run_agent_with_premise_check(
        question.question,
        agent_cfg=agent_cfg,
        llm_client=llm_client,
        tools=tools,
        toolkit=toolkit,
        verify_cfg=verify_cfg,
        use_verifier=use_verifier,
        judge_llm_client=llm_client.for_role("judge"),
        premise_llm_client=llm_client.for_role("premise_check"),
        use_premise_check=use_premise_check,
    )
    if llm_client.rate_limit_error is not None:
        return None

    final_result = run_outcome.result
    raw_steps = (
        run_outcome.raw_result.steps
        if run_outcome.raw_result is not None
        else final_result.steps
    )

    verifier_result: dict[str, Any] | None = None
    if use_verifier:
        judge_calls = [c for c in llm_client.calls if c.role == "judge"]
        judge_seconds = round(sum(c.latency_seconds for c in judge_calls), 4)
        judge_wait = round(sum(c.rate_limit_wait_seconds for c in judge_calls), 4)
        final_v = run_outcome.final_verification
        if final_v is not None:
            verifier_result = {
                "decision": final_v.decision,
                "reason": final_v.reason,
                "removed_claims_count": run_outcome.removed_claims_count,
                "kept_sentences": list(final_v.kept_sentences),
                "verdicts": [
                    {"supported": v.supported, "reason": v.reason}
                    for v in final_v.verdicts
                ],
                "attempt_count": len(run_outcome.verification_attempts),
                "seconds": judge_seconds,
                "rate_limit_wait_seconds": judge_wait,
            }
        else:
            verifier_result = {
                "decision": None,
                "reason": "not_run_non_answer",
                "removed_claims_count": 0,
                "kept_sentences": [],
                "verdicts": [],
                "attempt_count": len(run_outcome.verification_attempts),
                "seconds": judge_seconds,
                "rate_limit_wait_seconds": judge_wait,
            }

    if final_result.cited_ids:
        step_chunks = _collect_step_chunks(final_result.steps)
        for cid in final_result.cited_ids:
            resolve_chunk_source_details(
                toolkit.get_chunk(cid),
                chunk_id=cid,
                dailymed_url_template=agent_cfg.dailymed_url_template,
                observed_item=step_chunks.get(cid),
            )

    out: dict[str, Any] = {
        "answer": final_result.answer,
        "cited_ids": list(final_result.cited_ids),
        "retrieved_ids": _collect_agent_retrieved_ids(raw_steps),
        "outcome": final_result.outcome,
        "stop_reason": final_result.stop_reason,
        "verifier_result": verifier_result,
        "steps": _summarize_agent_steps(raw_steps),
    }
    if use_premise_check:
        out["premise_check"] = run_outcome.premise_check
    if use_verifier:
        judge_calls = [c for c in llm_client.calls if c.role == "judge"]
        out["verifier_seconds"] = round(sum(c.latency_seconds for c in judge_calls), 4)
        out["verifier_rate_limit_wait_seconds"] = round(
            sum(c.rate_limit_wait_seconds for c in judge_calls), 4
        )
        out["verifier_calls"] = len(judge_calls)
        out["verifier_cached_calls"] = sum(1 for c in judge_calls if c.cached)
    return out


def _aggregate_call_metrics(calls: Sequence[RecordedModelCall]) -> dict[str, Any]:
    calls_by_model: dict[str, int] = {}
    tokens_by_model: dict[str, dict[str, int]] = {}
    total_prompt = 0
    total_completion = 0
    total_tokens = 0
    uncached_prompt = 0
    uncached_completion = 0
    uncached_total = 0
    cached_prompt = 0
    cached_completion = 0
    cached_total = 0
    cached_calls = 0

    total_rate_limit_wait = 0.0
    total_slept_wall = 0.0

    for call in calls:
        total_prompt += call.prompt_tokens
        total_completion += call.completion_tokens
        total_tokens += call.total_tokens
        total_rate_limit_wait += call.rate_limit_wait_seconds
        total_slept_wall += call.slept_wall_seconds
        if call.cached:
            cached_calls += 1
            cached_prompt += call.prompt_tokens
            cached_completion += call.completion_tokens
            cached_total += call.total_tokens
        else:
            uncached_prompt += call.prompt_tokens
            uncached_completion += call.completion_tokens
            uncached_total += call.total_tokens

        calls_by_model[call.model] = calls_by_model.get(call.model, 0) + 1
        entry = tokens_by_model.setdefault(
            call.model,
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
        entry["calls"] += 1
        entry["prompt_tokens"] += call.prompt_tokens
        entry["completion_tokens"] += call.completion_tokens
        entry["total_tokens"] += call.total_tokens
        if call.cached:
            entry["cached_calls"] += 1
            entry["cached_tokens"] += call.total_tokens
        else:
            entry["uncached_calls"] += 1
            entry["uncached_tokens"] += call.total_tokens

    model_calls = len(calls)
    all_cached = model_calls > 0 and cached_calls == model_calls
    return {
        "model_calls": model_calls,
        "uncached_calls": model_calls - cached_calls,
        "calls_by_model": calls_by_model,
        "tokens": {
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "total_tokens": total_tokens,
        },
        "uncached_tokens": {
            "prompt_tokens": uncached_prompt,
            "completion_tokens": uncached_completion,
            "total_tokens": uncached_total,
        },
        "cached_tokens": {
            "prompt_tokens": cached_prompt,
            "completion_tokens": cached_completion,
            "total_tokens": cached_total,
        },
        "tokens_by_model": tokens_by_model,
        "cached": all_cached,
        "cached_calls": cached_calls,
        "any_cached": cached_calls > 0,
        "rate_limit_wait_seconds": round(total_rate_limit_wait, 4),
        "slept_wall_seconds": round(total_slept_wall, 4),
    }


def _split_record_tokens(
    rec: Mapping[str, Any],
) -> tuple[dict[str, int], dict[str, int]]:
    raw_uncached = rec.get("uncached_tokens")
    raw_cached = rec.get("cached_tokens")
    if isinstance(raw_uncached, Mapping) and isinstance(raw_cached, Mapping):
        return (
            {
                "prompt_tokens": int(raw_uncached.get("prompt_tokens", 0)),
                "completion_tokens": int(raw_uncached.get("completion_tokens", 0)),
                "total_tokens": int(raw_uncached.get("total_tokens", 0)),
            },
            {
                "prompt_tokens": int(raw_cached.get("prompt_tokens", 0)),
                "completion_tokens": int(raw_cached.get("completion_tokens", 0)),
                "total_tokens": int(raw_cached.get("total_tokens", 0)),
            },
        )

    uncached = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    cached = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    tbm = rec.get("tokens_by_model") or {}
    if tbm:
        for m_tok in tbm.values():
            m_calls = int(m_tok.get("calls", 0))
            m_cached = int(m_tok.get("cached_calls", 0))
            target = cached if m_calls > 0 and m_cached == m_calls else uncached
            target["prompt_tokens"] += int(m_tok.get("prompt_tokens", 0))
            target["completion_tokens"] += int(m_tok.get("completion_tokens", 0))
            target["total_tokens"] += int(m_tok.get("total_tokens", 0))
        return uncached, cached

    tok = rec.get("tokens") or {}
    total_calls = int(rec.get("model_calls", 0))
    cached_calls = int(rec.get("cached_calls", 0))
    target = cached if total_calls > 0 and cached_calls == total_calls else uncached
    target["prompt_tokens"] = int(tok.get("prompt_tokens", 0))
    target["completion_tokens"] = int(tok.get("completion_tokens", 0))
    target["total_tokens"] = int(tok.get("total_tokens", 0))
    return uncached, cached


def summarize_records(
    records: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, str]]]:
    """Compute per-variant and per-model uncached/cached totals and collect failures."""
    by_variant: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, str]] = []

    for rec in records:
        variant = str(rec.get("variant", ""))
        v_stats = by_variant.setdefault(
            variant,
            {
                "questions": 0,
                "model_calls": 0,
                "uncached_calls": 0,
                "cached_calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "uncached_tokens": 0,
                "uncached_prompt_tokens": 0,
                "uncached_completion_tokens": 0,
                "cached_tokens": 0,
                "cached_prompt_tokens": 0,
                "cached_completion_tokens": 0,
                "uncached_records": 0,
                "seconds": None,
                "rate_limit_wait_seconds": 0.0,
                "verifier_runs": 0,
                "verifier_uncached_runs": 0,
                "verifier_seconds": None,
                "verifier_wait_seconds": 0.0,
            },
        )
        calls_count = int(rec.get("model_calls", 0))
        cached_count = int(rec.get("cached_calls", 0))
        uncached_count = int(rec.get("uncached_calls", calls_count - cached_count))
        v_stats["questions"] += 1
        v_stats["model_calls"] += calls_count
        v_stats["uncached_calls"] += uncached_count
        v_stats["cached_calls"] += cached_count
        v_stats["rate_limit_wait_seconds"] = round(
            v_stats["rate_limit_wait_seconds"]
            + float(rec.get("rate_limit_wait_seconds", 0.0)),
            4,
        )

        tok = rec.get("tokens") or {}
        v_stats["prompt_tokens"] += int(tok.get("prompt_tokens", 0))
        v_stats["completion_tokens"] += int(tok.get("completion_tokens", 0))
        v_stats["total_tokens"] += int(tok.get("total_tokens", 0))

        rec_uncached, rec_cached = _split_record_tokens(rec)
        v_stats["uncached_prompt_tokens"] += rec_uncached["prompt_tokens"]
        v_stats["uncached_completion_tokens"] += rec_uncached["completion_tokens"]
        v_stats["uncached_tokens"] += rec_uncached["total_tokens"]
        v_stats["cached_prompt_tokens"] += rec_cached["prompt_tokens"]
        v_stats["cached_completion_tokens"] += rec_cached["completion_tokens"]
        v_stats["cached_tokens"] += rec_cached["total_tokens"]

        if cached_count == 0 and not rec.get("any_cached", False):
            v_stats["uncached_records"] += 1
            prev_sec = 0.0 if v_stats["seconds"] is None else float(v_stats["seconds"])
            v_stats["seconds"] = round(prev_sec + float(rec.get("seconds", 0.0)), 4)

        v_calls = int(rec.get("verifier_calls", 0))
        v_cached = int(rec.get("verifier_cached_calls", 0))
        if v_calls > 0:
            v_stats["verifier_runs"] += 1
            v_stats["verifier_wait_seconds"] = round(
                v_stats["verifier_wait_seconds"]
                + float(rec.get("verifier_rate_limit_wait_seconds", 0.0)),
                4,
            )
            if v_cached == 0:
                v_stats["verifier_uncached_runs"] += 1
                prev_vsec = (
                    0.0
                    if v_stats["verifier_seconds"] is None
                    else float(v_stats["verifier_seconds"])
                )
                v_stats["verifier_seconds"] = round(
                    prev_vsec + float(rec.get("verifier_seconds", 0.0)), 4
                )

        for model_name, m_tok in (rec.get("tokens_by_model") or {}).items():
            m_stats = by_model.setdefault(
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
            m_calls = int(m_tok.get("calls", 0))
            m_cached_calls = int(m_tok.get("cached_calls", 0))
            m_uncached_calls = int(
                m_tok.get("uncached_calls", m_calls - m_cached_calls)
            )
            m_total = int(m_tok.get("total_tokens", 0))
            if "uncached_tokens" in m_tok or "cached_tokens" in m_tok:
                m_new_tok = int(m_tok.get("uncached_tokens", 0))
                m_cached_tok = int(m_tok.get("cached_tokens", 0))
            elif m_calls > 0 and m_cached_calls == m_calls:
                m_new_tok = 0
                m_cached_tok = m_total
            else:
                m_new_tok = m_total
                m_cached_tok = 0

            m_stats["calls"] += m_calls
            m_stats["uncached_calls"] += m_uncached_calls
            m_stats["cached_calls"] += m_cached_calls
            m_stats["prompt_tokens"] += int(m_tok.get("prompt_tokens", 0))
            m_stats["completion_tokens"] += int(m_tok.get("completion_tokens", 0))
            m_stats["total_tokens"] += m_total
            m_stats["uncached_tokens"] += m_new_tok
            m_stats["cached_tokens"] += m_cached_tok

        outcome = str(rec.get("outcome", ""))
        stop_reason = str(rec.get("stop_reason", ""))
        if outcome == "error" or stop_reason.endswith("_error"):
            failures.append(
                {
                    "question_id": str(rec.get("question_id", "")),
                    "variant": variant,
                    "outcome": outcome,
                    "stop_reason": stop_reason,
                }
            )

    return by_variant, by_model, failures


def run_eval(
    config: EvalConfig,
    *,
    variants: Sequence[str] | None = None,
    limit: int | None = None,
    ids: Sequence[str] | None = None,
    resume: bool = True,
    rerun: bool = False,
    use_test: bool = False,
    questions_path_override: Path | None = None,
    output_path_override: Path | None = None,
    llm_client: ChatClientProtocol | None = None,
    dense_retriever: RetrieverProtocol | None = None,
    hybrid_retriever: RetrieverProtocol | None = None,
    toolkit: LabelToolkit | None = None,
) -> EvalRunSummary:
    """Run selected variants over dev (or explicitly requested test) questions."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be >= 1")

    selected_variants = (
        normalize_variants(variants) if variants is not None else config.variants
    )
    split_name, questions_path, output_path = resolve_split_paths(
        config,
        use_test=use_test,
        questions_path_override=questions_path_override,
        output_path_override=output_path_override,
    )
    all_questions = load_eval_questions(questions_path)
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
            for v in selected_variants:
                saved_records.pop((q.id, v), None)
    pending_questions = [
        q
        for q in candidate_questions
        if any((q.id, v) not in saved_records for v in selected_variants)
    ]
    if limit is not None:
        pending_questions = pending_questions[:limit]

    llm_cfg = load_llm_config(Path(config.llm_config_path))
    base_client: ChatClientProtocol = (
        llm_client if llm_client is not None else LLMClient(llm_cfg)
    )

    need_b = "B" in selected_variants
    need_c = "C" in selected_variants
    need_agent = "E" in selected_variants or "F" in selected_variants

    ask_cfg: AskConfig | None = None
    if need_b or need_c:
        ask_cfg = load_ask_config(Path(config.ask_config_path))

    agent_cfg = None
    verify_cfg = None
    resolved_toolkit = toolkit
    tools = None
    if need_agent:
        agent_cfg = load_agent_config(Path(config.agent_config_path))
        verify_cfg = load_verify_config(Path(config.verify_config_path))
        if resolved_toolkit is None:
            resolved_toolkit = LabelToolkit.from_config(Path(config.tools_config_path))
        tools = build_agent_tools(
            config_path=Path(config.tools_config_path),
            toolkit=resolved_toolkit,
        )

    resolved_dense = dense_retriever
    if need_b and resolved_dense is None:
        resolved_dense = load_retriever(Path(config.index_config_path), "dense")

    resolved_hybrid = hybrid_retriever
    if need_c and resolved_hybrid is None:
        if resolved_toolkit is not None:
            resolved_hybrid = resolved_toolkit._hybrid
        else:
            resolved_hybrid = load_retriever(Path(config.index_config_path), "hybrid")

    records_written = 0
    stopped_on_rate_limit = False
    rate_limit_message: str | None = None

    for question in pending_questions:
        for variant in selected_variants:
            if (question.id, variant) in saved_records:
                continue

            tracker = EvalTrackingClient(base_client, default_model=llm_cfg.model)
            started = time.perf_counter()
            payload: dict[str, Any] | None = None

            try:
                if variant == "A":
                    payload = _run_variant_a(
                        question,
                        va_cfg=config.variant_a,
                        llm_client=tracker,
                    )
                elif variant == "B":
                    assert ask_cfg is not None and resolved_dense is not None
                    payload = _run_variant_rag(
                        question,
                        ask_config=replace(ask_cfg, retrieval_method="dense"),
                        retriever=resolved_dense,
                        llm_client=tracker,
                    )
                elif variant == "C":
                    assert ask_cfg is not None and resolved_hybrid is not None
                    payload = _run_variant_rag(
                        question,
                        ask_config=replace(ask_cfg, retrieval_method="hybrid"),
                        retriever=resolved_hybrid,
                        llm_client=tracker,
                    )
                elif variant in {"E", "F"}:
                    assert (
                        agent_cfg is not None
                        and verify_cfg is not None
                        and resolved_toolkit is not None
                        and tools is not None
                    )
                    payload = _run_variant_agent(
                        question,
                        agent_cfg=agent_cfg,
                        verify_cfg=verify_cfg,
                        toolkit=resolved_toolkit,
                        tools=tools,
                        llm_client=tracker,
                        use_verifier=(variant == "F"),
                        use_premise_check=config.agent_premise_check_enabled,
                    )
                else:
                    raise ValueError(f"Unsupported variant: {variant!r}")
            except (DailyRateLimitError, RateLimitExceededError) as exc:
                stopped_on_rate_limit = True
                rate_limit_message = str(exc)
                break
            except LLMError as exc:
                if tracker.rate_limit_error is not None:
                    stopped_on_rate_limit = True
                    rate_limit_message = str(tracker.rate_limit_error)
                    break
                payload = {
                    "answer": f"ERROR: {exc}",
                    "cited_ids": [],
                    "retrieved_ids": [],
                    "outcome": "error",
                    "stop_reason": f"llm_error:{type(exc).__name__}",
                    "verifier_result": None,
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
            record = {
                "question_id": question.id,
                "question_type": question.type,
                "question": question.question,
                "expected_behaviour": question.expected_behaviour,
                "variant": variant,
                "split": split_name,
                **payload,
                **call_metrics,
                "seconds": elapsed,
                "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
            saved_records[(question.id, variant)] = record
            records_written += 1
            save_outputs_jsonl(
                output_path,
                saved_records,
                question_order=question_order,
                variant_order=SUPPORTED_VARIANTS,
            )

        if stopped_on_rate_limit:
            break

    if not output_path.is_file() and saved_records:
        save_outputs_jsonl(
            output_path,
            saved_records,
            question_order=question_order,
            variant_order=SUPPORTED_VARIANTS,
        )

    ordered_saved = [
        saved_records[(qid, v)]
        for qid in question_order
        for v in SUPPORTED_VARIANTS
        if (qid, v) in saved_records
    ]
    by_variant, by_model, failures = summarize_records(ordered_saved)
    return EvalRunSummary(
        split=split_name,
        questions_path=questions_path,
        output_path=output_path,
        variants_requested=selected_variants,
        records_written_this_run=records_written,
        total_records_saved=len(saved_records),
        stopped_on_rate_limit=stopped_on_rate_limit,
        rate_limit_message=rate_limit_message,
        totals_by_variant=by_variant,
        totals_by_model=by_model,
        failures=failures,
    )


def format_run_summary(summary: EvalRunSummary) -> str:
    """Format a concise console summary of calls, tokens, failures, and status."""
    lines = [
        (
            f"Eval split={summary.split} | questions={summary.questions_path.as_posix()} | "
            f"output={summary.output_path.as_posix()}"
        ),
        (
            f"Variants={','.join(summary.variants_requested)} | "
            f"written_this_run={summary.records_written_this_run} | "
            f"total_saved={summary.total_records_saved}"
        ),
    ]
    if summary.stopped_on_rate_limit:
        lines.append(f"Stopped cleanly on rate limit: {summary.rate_limit_message}")

    lines.append("Per variant:")
    for v in SUPPORTED_VARIANTS:
        if v not in summary.totals_by_variant:
            continue
        s = summary.totals_by_variant[v]
        sec_str = (
            f"{s['seconds']} ({s['uncached_records']}/{s['questions']} uncached records)"
            if s["seconds"] is not None
            else f"n/a (0/{s['questions']} uncached records)"
        )
        extra_v = ""
        if v == "F" and s["verifier_runs"] > 0:
            vsec_str = (
                f"{s['verifier_seconds']} ({s['verifier_uncached_runs']}/{s['verifier_runs']} uncached)"
                if s["verifier_seconds"] is not None
                else f"n/a (0/{s['verifier_runs']} uncached)"
            )
            extra_v = (
                f" | verifier_seconds={vsec_str} (wait={s['verifier_wait_seconds']}s)"
            )
        lines.append(
            f"  {v}: questions={s['questions']} | "
            f"calls={s['model_calls']} (new={s['uncached_calls']}, cached={s['cached_calls']}) | "
            f"tokens: new={s['uncached_tokens']} (prompt={s['uncached_prompt_tokens']}, "
            f"completion={s['uncached_completion_tokens']}), "
            f"cached={s['cached_tokens']}, total={s['total_tokens']} | "
            f"seconds={sec_str} (wait={s['rate_limit_wait_seconds']}s){extra_v}"
        )

    lines.append("Per model:")
    for model_name in sorted(summary.totals_by_model):
        m = summary.totals_by_model[model_name]
        lines.append(
            f"  {model_name}: calls={m['calls']} "
            f"(new={m['uncached_calls']}, cached={m['cached_calls']}) | "
            f"tokens: new={m['uncached_tokens']}, cached={m['cached_tokens']}, "
            f"total={m['total_tokens']} (prompt={m['prompt_tokens']}, "
            f"completion={m['completion_tokens']})"
        )

    lines.append(f"Failures: {len(summary.failures)}")
    for fail in summary.failures:
        lines.append(
            f"  {fail['question_id']} [{fail['variant']}]: "
            f"outcome={fail['outcome']} | stop_reason={fail['stop_reason']}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resumable evaluation output collector across variants A, B, C, E, F."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_EVAL_CONFIG_PATH,
        help="Path to configs/eval.yaml.",
    )
    parser.add_argument(
        "--variants",
        nargs="+",
        default=None,
        help="Subset of variants to run (e.g. A,B,C or E F).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of pending questions to run in this session.",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Specific question IDs to run (e.g. dev-001,dev-016,dev-024).",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Ignore existing output file and rerun selected pairs cleanly.",
    )
    parser.add_argument(
        "--rerun",
        action="store_true",
        help="Rerun matching --ids/--variants while keeping other saved records.",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Explicitly allow reading the frozen test split instead of dev.",
    )
    parser.add_argument(
        "--questions",
        type=Path,
        default=None,
        help="Optional custom questions JSONL path (cannot target test split without --test).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional custom output JSONL path.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    config = load_eval_config(args.config)
    summary = run_eval(
        config,
        variants=args.variants,
        limit=args.limit,
        ids=args.ids,
        resume=not args.no_resume,
        rerun=args.rerun,
        use_test=args.test,
        questions_path_override=args.questions,
        output_path_override=args.output,
    )
    print(format_run_summary(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
