from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

import yaml

from labellens.eval.run_eval import (
    DEFAULT_EVAL_CONFIG_PATH,
    load_existing_outputs,
    normalize_ids,
    normalize_variants,
)
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import load_index_config, load_validated_index_chunks
from labellens.llm import (
    DailyRateLimitError,
    LLMClient,
    LLMError,
    RateLimitExceededError,
    load_llm_config,
)
from labellens.serve.ask import ChatClientProtocol, split_answer_segments
from labellens.serve.verifier import parse_judge_verdicts

_BRACKET_GROUP_RE = re.compile(r"[\[【]\s*([^\[\]【】\n]+?)\s*[\]】]")
_TRAILING_CITE_RE = re.compile(r"[ \t]*[\[【][^\[\]【】\n]+[\]】]")
_RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "quota",
    "per day",
    "tokens per day",
    "requests per day",
)
DEFAULT_JUDGE_VARIANTS = ("B", "C", "E", "F")


@dataclass(frozen=True)
class EvalJudgeSettings:
    llm_config_path: str
    model: str
    max_tokens: int
    temperature: float
    reasoning_effort: str
    system_prompt: str
    user_prompt_template: str


@dataclass(frozen=True)
class EvalJudgmentsConfig:
    dev_output_path: str
    test_output_path: str
    dev_judgments_path: str
    test_judgments_path: str
    index_config_path: str
    judge_variants: tuple[str, ...]
    judge: EvalJudgeSettings


@dataclass(frozen=True)
class ExtractedEvalClaim:
    text: str
    prompt_text: str
    cited_ids: tuple[str, ...]
    passages: tuple[ChunkRecord, ...]


@dataclass(frozen=True)
class JudgeEvalSummary:
    split: str
    outputs_path: Path
    judgments_path: Path
    model: str
    answers_judged_this_run: int
    claims_judged_this_run: int
    total_answers_saved: int
    total_claims_saved: int
    requests_used_this_run: int
    cached_requests_this_run: int
    tokens_this_run: dict[str, int]
    total_requests_saved: int
    total_tokens_saved: dict[str, int]
    stopped_on_rate_limit: bool
    rate_limit_message: str | None
    errors: list[dict[str, str]]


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


def load_eval_judgments_config(
    path: Path = DEFAULT_EVAL_CONFIG_PATH,
) -> EvalJudgmentsConfig:
    """Load eval_judge and judgment collection settings from configs/eval.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("eval"), "eval")

    raw_variants = cfg.get("judge_variants")
    if not isinstance(raw_variants, list) or not raw_variants:
        raise ValueError("Missing or empty 'judge_variants' in eval")
    judge_variants = normalize_variants(
        [str(v) for v in raw_variants],
        allowed=DEFAULT_JUDGE_VARIANTS,
    )

    ej = _require_mapping(cfg.get("eval_judge"), "eval.eval_judge")
    user_tpl = ej.get("user_prompt_template")
    if (
        not isinstance(user_tpl, str)
        or "{passages}" not in user_tpl
        or "{claims}" not in user_tpl
    ):
        raise ValueError(
            "eval.eval_judge.user_prompt_template must contain '{passages}' and '{claims}'"
        )

    settings = EvalJudgeSettings(
        llm_config_path=_require_str(ej, "llm_config_path", "eval.eval_judge"),
        model=_require_str(ej, "model", "eval.eval_judge"),
        max_tokens=_require_positive_int(ej, "max_tokens", "eval.eval_judge"),
        temperature=_require_float(ej, "temperature", "eval.eval_judge"),
        reasoning_effort=_require_str(ej, "reasoning_effort", "eval.eval_judge"),
        system_prompt=_require_str(ej, "system_prompt", "eval.eval_judge"),
        user_prompt_template=user_tpl,
    )
    return EvalJudgmentsConfig(
        dev_output_path=_require_str(cfg, "dev_output_path", "eval"),
        test_output_path=_require_str(cfg, "test_output_path", "eval"),
        dev_judgments_path=_require_str(cfg, "dev_judgments_path", "eval"),
        test_judgments_path=_require_str(cfg, "test_judgments_path", "eval"),
        index_config_path=_require_str(cfg, "index_config_path", "eval"),
        judge_variants=judge_variants,
        judge=settings,
    )


def _looks_like_test_file(path: Path, configured_test_paths: Sequence[Path]) -> bool:
    resolved = path.resolve()
    for test_p in configured_test_paths:
        if resolved == test_p.resolve() or path.name == test_p.name:
            return True
    name_lower = path.name.lower()
    return (
        "test_outputs" in name_lower
        or "test_judgments" in name_lower
        or "test_questions" in name_lower
    )


def resolve_judgment_paths(
    config: EvalJudgmentsConfig,
    *,
    use_test: bool = False,
    outputs_path_override: Path | None = None,
    judgments_path_override: Path | None = None,
) -> tuple[str, Path, Path]:
    """Resolve input eval-outputs path and output judgments path, guarding test files."""
    test_outputs = Path(config.test_output_path)
    test_judgments = Path(config.test_judgments_path)
    if use_test:
        in_path = (
            outputs_path_override if outputs_path_override is not None else test_outputs
        )
        out_path = (
            judgments_path_override
            if judgments_path_override is not None
            else test_judgments
        )
        return "test", in_path, out_path

    in_path = (
        outputs_path_override
        if outputs_path_override is not None
        else Path(config.dev_output_path)
    )
    out_path = (
        judgments_path_override
        if judgments_path_override is not None
        else Path(config.dev_judgments_path)
    )
    guarded = (test_outputs, test_judgments, Path("evals/test_questions.jsonl"))
    if _looks_like_test_file(in_path, guarded) or _looks_like_test_file(
        out_path, guarded
    ):
        raise ValueError("Refusing to open test files without an explicit --test flag.")
    return "dev", in_path, out_path


def load_saved_eval_outputs(path: Path) -> list[dict[str, Any]]:
    """Load saved evaluation records in file order."""
    if not path.is_file():
        raise FileNotFoundError(f"Saved eval outputs file not found: {path}")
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


def save_judgments_jsonl(
    path: Path,
    records_by_key: Mapping[tuple[str, str], dict[str, Any]],
    *,
    key_order: Sequence[tuple[str, str]],
) -> None:
    """Atomically write collected judgments in deterministic order."""
    order_rank = {key: idx for idx, key in enumerate(key_order)}
    ordered_keys = sorted(
        records_by_key.keys(),
        key=lambda kv: (order_rank.get(kv, len(order_rank)), kv[0], kv[1]),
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


def _strip_inline_citations(segment: str) -> str:
    """Remove bracketed citation markers so the judge sees neutral claim text."""
    stripped = _BRACKET_GROUP_RE.sub("", segment)
    collapsed = re.sub(r"[ \t]{2,}", " ", stripped).strip()
    return re.sub(r"\s+([.,;:!?])", r"\1", collapsed).strip()


def _extract_claim_cited_ids(
    segment: str,
    *,
    variant: str,
    retrieved_ids: Sequence[str],
    cited_set: set[str],
) -> list[str]:
    """Resolve citations within one claim segment to chunk IDs."""
    ordered: list[str] = []
    seen: set[str] = set()

    if variant in {"B", "C"}:
        for match in _BRACKET_GROUP_RE.finditer(segment):
            parts = [p.strip() for p in match.group(1).split(",") if p.strip()]
            if not parts or not all(p.isdigit() for p in parts):
                continue
            for part in parts:
                idx = int(part)
                if 1 <= idx <= len(retrieved_ids):
                    cid = retrieved_ids[idx - 1]
                    if cid not in seen:
                        seen.add(cid)
                        ordered.append(cid)
        return ordered

    for match in _BRACKET_GROUP_RE.finditer(segment):
        parts = [p.strip() for p in match.group(1).split(",") if p.strip()]
        for part in parts:
            tokens = part.split() if (" " in part or "\t" in part) else [part]
            if any(tok not in cited_set for tok in tokens):
                continue
            for tok in tokens:
                if tok not in seen:
                    seen.add(tok)
                    ordered.append(tok)
    return ordered


def extract_claims_for_record(
    record: Mapping[str, Any],
    *,
    lookup_chunk: Callable[[str], ChunkRecord | None],
) -> list[ExtractedEvalClaim]:
    """Split a saved answer uniformly across variants B, C, E, F and resolve passages."""
    answer = str(record.get("answer", "")).strip()
    variant = str(record.get("variant", "")).strip().upper()
    retrieved_ids = [
        str(cid).strip()
        for cid in (record.get("retrieved_ids") or [])
        if isinstance(cid, str) and cid.strip()
    ]
    cited_set = {
        str(cid).strip()
        for cid in (record.get("cited_ids") or [])
        if isinstance(cid, str) and cid.strip()
    }

    def _has_citation(segment: str) -> bool:
        return bool(
            _extract_claim_cited_ids(
                segment,
                variant=variant,
                retrieved_ids=retrieved_ids,
                cited_set=cited_set,
            )
        )

    segments = split_answer_segments(
        answer,
        trailing_citation_re=_TRAILING_CITE_RE,
        cited_predicate=_has_citation,
    )

    claims: list[ExtractedEvalClaim] = []
    for seg in segments:
        claim_cids = _extract_claim_cited_ids(
            seg,
            variant=variant,
            retrieved_ids=retrieved_ids,
            cited_set=cited_set,
        )
        passages: list[ChunkRecord] = []
        for cid in claim_cids:
            chunk = lookup_chunk(cid)
            if chunk is None:
                raise ValueError(
                    f"Missing verified chunk {cid!r} cited in "
                    f"{record.get('question_id')!r} [{variant}]"
                )
            passages.append(chunk)
        neutral_text = _strip_inline_citations(seg) or seg
        claims.append(
            ExtractedEvalClaim(
                text=seg,
                prompt_text=neutral_text,
                cited_ids=tuple(claim_cids),
                passages=tuple(passages),
            )
        )
    return claims


def build_eval_judge_messages(
    question: str,
    claims: Sequence[ExtractedEvalClaim],
    settings: EvalJudgeSettings,
) -> list[dict[str, str]]:
    """Build blind claim-verification messages revealing no variant metadata.

    Each unique cited chunk is emitted once in ``<passages>`` with a short
    neutral ID (``P1``, ``P2``, ...), and each ``<claim>`` refers only to its
    own cited passage IDs via ``cited_passage_ids``. Passages are never cut or
    dropped.
    """
    unique_passages: dict[str, tuple[str, ChunkRecord]] = {}
    for claim in claims:
        for p in claim.passages:
            if p.chunk_id not in unique_passages:
                pid = f"P{len(unique_passages) + 1}"
                unique_passages[p.chunk_id] = (pid, p)

    if unique_passages:
        passage_lines = [
            "  <passage "
            f"id={quoteattr(pid)} "
            f"drug={quoteattr(p.drug)} "
            f"brand={quoteattr(p.brand)} "
            f"section={quoteattr(p.section)}>"
            f"{escape(p.text)}"
            "</passage>"
            for pid, p in unique_passages.values()
        ]
    else:
        passage_lines = ["  (none)"]

    claim_blocks: list[str] = []
    for idx, claim in enumerate(claims, start=1):
        claim_pids: list[str] = []
        seen_pids: set[str] = set()
        for p in claim.passages:
            pid = unique_passages[p.chunk_id][0]
            if pid not in seen_pids:
                seen_pids.add(pid)
                claim_pids.append(pid)
        pid_attr = ", ".join(claim_pids) if claim_pids else "none"
        claim_blocks.append(
            f'<claim index="{idx}" cited_passage_ids={quoteattr(pid_attr)}>\n'
            f"  <text>{escape(claim.prompt_text)}</text>\n"
            "</claim>"
        )

    user_content = settings.user_prompt_template.format(
        question=escape(question.strip()),
        passages="\n".join(passage_lines),
        claims="\n".join(claim_blocks),
        count=len(claims),
    )
    return [
        {"role": "system", "content": settings.system_prompt},
        {"role": "user", "content": user_content},
    ]


def _is_rate_limit_llm_error(exc: BaseException) -> bool:
    if isinstance(exc, (DailyRateLimitError, RateLimitExceededError)):
        return True
    if isinstance(exc, LLMError):
        msg = str(exc).lower()
        return any(marker in msg for marker in _RATE_LIMIT_MARKERS)
    return False


def _sum_saved_stats(
    records: Sequence[Mapping[str, Any]],
) -> tuple[int, int, int, dict[str, int], list[dict[str, str]]]:
    total_claims = 0
    total_requests = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    errors: list[dict[str, str]] = []

    for rec in records:
        total_claims += len(rec.get("claims") or [])
        total_requests += int(rec.get("request_count", 0))
        tok = rec.get("tokens") or {}
        prompt_tokens += int(tok.get("prompt_tokens", 0))
        completion_tokens += int(tok.get("completion_tokens", 0))
        total_tokens += int(tok.get("total_tokens", 0))
        if rec.get("status") != "ok":
            errors.append(
                {
                    "question_id": str(rec.get("question_id", "")),
                    "variant": str(rec.get("variant", "")),
                    "error": str(rec.get("error") or "unknown error"),
                }
            )
    return (
        total_claims,
        total_requests,
        len(records),
        {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        },
        errors,
    )


def judge_saved_outputs(
    config: EvalJudgmentsConfig,
    *,
    variants: Sequence[str] | None = None,
    limit: int | None = None,
    ids: Sequence[str] | None = None,
    resume: bool = True,
    rerun: bool = False,
    use_test: bool = False,
    outputs_path_override: Path | None = None,
    judgments_path_override: Path | None = None,
    llm_client: ChatClientProtocol | None = None,
    lookup_chunk: Callable[[str], ChunkRecord | None] | None = None,
) -> JudgeEvalSummary:
    """Collect claim-support judgments for saved outcome='answer' records."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be >= 1")

    selected_variants = (
        normalize_variants(variants, allowed=DEFAULT_JUDGE_VARIANTS)
        if variants is not None
        else config.judge_variants
    )
    variant_set = set(selected_variants)
    split_name, outputs_path, judgments_path = resolve_judgment_paths(
        config,
        use_test=use_test,
        outputs_path_override=outputs_path_override,
        judgments_path_override=judgments_path_override,
    )
    all_outputs = load_saved_eval_outputs(outputs_path)

    requested_ids = normalize_ids(ids)
    id_set = set(requested_ids) if requested_ids is not None else None
    if requested_ids is not None:
        known_qids = {str(r.get("question_id", "")) for r in all_outputs}
        unknown = [qid for qid in requested_ids if qid not in known_qids]
        if unknown:
            raise ValueError(f"Unknown question ID(s) in {outputs_path}: {unknown}")

    eligible = [
        r
        for r in all_outputs
        if str(r.get("outcome", "")) == "answer"
        and str(r.get("variant", "")).upper() in variant_set
        and (id_set is None or str(r.get("question_id", "")) in id_set)
    ]
    key_order = [
        (str(r.get("question_id", "")), str(r.get("variant", "")).upper())
        for r in eligible
    ]

    saved_judgments = load_existing_outputs(judgments_path) if (resume or rerun) else {}
    if rerun:
        for key in key_order:
            saved_judgments.pop(key, None)

    pending = [
        r
        for r in eligible
        if (str(r.get("question_id", "")), str(r.get("variant", "")).upper())
        not in saved_judgments
    ]
    if limit is not None:
        pending = pending[:limit]

    resolved_lookup = lookup_chunk
    if resolved_lookup is None:
        index_cfg = load_index_config(Path(config.index_config_path))
        verified_chunks, _ = load_validated_index_chunks(index_cfg)
        chunks_by_id = {c.chunk_id: c for c in verified_chunks}
        resolved_lookup = chunks_by_id.get

    base_client: ChatClientProtocol
    if llm_client is not None:
        base_client = llm_client
    else:
        llm_cfg = load_llm_config(Path(config.judge.llm_config_path))
        base_client = LLMClient(llm_cfg)

    answers_run = 0
    claims_run = 0
    requests_run = 0
    cached_run = 0
    run_prompt_tok = 0
    run_completion_tok = 0
    run_total_tok = 0
    stopped_on_rate_limit = False
    rate_limit_message: str | None = None

    for rec in pending:
        qid = str(rec["question_id"])
        variant = str(rec["variant"]).upper()
        question_text = str(rec.get("question", ""))

        try:
            claims = extract_claims_for_record(rec, lookup_chunk=resolved_lookup)
        except Exception as exc:  # noqa: BLE001
            saved_judgments[(qid, variant)] = {
                "question_id": qid,
                "variant": variant,
                "split": split_name,
                "status": "error",
                "error": f"claim_extraction_error: {exc}",
                "model": config.judge.model,
                "claims": [],
                "request_count": 0,
                "cached": False,
                "tokens": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
                "seconds": 0.0,
                "rate_limit_wait_seconds": 0.0,
                "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
            answers_run += 1
            save_judgments_jsonl(judgments_path, saved_judgments, key_order=key_order)
            continue

        if not claims:
            saved_judgments[(qid, variant)] = {
                "question_id": qid,
                "variant": variant,
                "split": split_name,
                "status": "error",
                "error": "No claim segments found in saved answer",
                "model": config.judge.model,
                "claims": [],
                "request_count": 0,
                "cached": False,
                "tokens": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
                "seconds": 0.0,
                "rate_limit_wait_seconds": 0.0,
                "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
            answers_run += 1
            save_judgments_jsonl(judgments_path, saved_judgments, key_order=key_order)
            continue

        messages = build_eval_judge_messages(question_text, claims, config.judge)
        started = time.perf_counter()
        try:
            response = base_client.chat(
                messages,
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
            wall = max(0.0, time.perf_counter() - started)
            requests_run += 1
            saved_judgments[(qid, variant)] = {
                "question_id": qid,
                "variant": variant,
                "split": split_name,
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "model": config.judge.model,
                "claims": [
                    {
                        "text": c.text,
                        "cited_ids": list(c.cited_ids),
                        "supported": None,
                        "reason": "",
                    }
                    for c in claims
                ],
                "request_count": 1,
                "cached": False,
                "tokens": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
                "seconds": round(wall, 4),
                "rate_limit_wait_seconds": 0.0,
                "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
            answers_run += 1
            claims_run += len(claims)
            save_judgments_jsonl(judgments_path, saved_judgments, key_order=key_order)
            continue

        call_wall = max(0.0, time.perf_counter() - started)
        wait_sec = float(getattr(response, "rate_limit_wait_seconds", 0.0) or 0.0)
        slept_wall = min(call_wall, wait_sec) if wait_sec > 0.0 else 0.0
        elapsed = round(max(0.0, call_wall - slept_wall), 4)

        requests_run += 1
        if response.cached:
            cached_run += 1
        run_prompt_tok += response.prompt_tokens
        run_completion_tok += response.completion_tokens
        run_total_tok += response.total_tokens

        try:
            verdicts = parse_judge_verdicts(response.content, len(claims))
        except (ValueError, TypeError) as exc:
            saved_judgments[(qid, variant)] = {
                "question_id": qid,
                "variant": variant,
                "split": split_name,
                "status": "error",
                "error": f"invalid_judge_reply: {exc}",
                "model": response.model or config.judge.model,
                "claims": [
                    {
                        "text": c.text,
                        "cited_ids": list(c.cited_ids),
                        "supported": None,
                        "reason": "",
                    }
                    for c in claims
                ],
                "request_count": 1,
                "cached": response.cached,
                "tokens": {
                    "prompt_tokens": response.prompt_tokens,
                    "completion_tokens": response.completion_tokens,
                    "total_tokens": response.total_tokens,
                },
                "seconds": elapsed,
                "rate_limit_wait_seconds": round(wait_sec, 4),
                "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            }
            answers_run += 1
            claims_run += len(claims)
            save_judgments_jsonl(judgments_path, saved_judgments, key_order=key_order)
            continue

        saved_judgments[(qid, variant)] = {
            "question_id": qid,
            "variant": variant,
            "split": split_name,
            "status": "ok",
            "error": None,
            "model": response.model or config.judge.model,
            "claims": [
                {
                    "text": claim.text,
                    "cited_ids": list(claim.cited_ids),
                    "supported": verdict.supported,
                    "reason": verdict.reason,
                }
                for claim, verdict in zip(claims, verdicts, strict=True)
            ],
            "request_count": 1,
            "cached": response.cached,
            "tokens": {
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "total_tokens": response.total_tokens,
            },
            "seconds": elapsed,
            "rate_limit_wait_seconds": round(wait_sec, 4),
            "recorded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        answers_run += 1
        claims_run += len(claims)
        save_judgments_jsonl(judgments_path, saved_judgments, key_order=key_order)

    if not judgments_path.is_file() and saved_judgments:
        save_judgments_jsonl(judgments_path, saved_judgments, key_order=key_order)

    ordered_saved = [saved_judgments[k] for k in key_order if k in saved_judgments]
    seen_ordered = set(key_order)
    for k, val in saved_judgments.items():
        if k not in seen_ordered:
            ordered_saved.append(val)

    total_claims, total_requests, total_answers, total_tokens, errors = (
        _sum_saved_stats(ordered_saved)
    )
    return JudgeEvalSummary(
        split=split_name,
        outputs_path=outputs_path,
        judgments_path=judgments_path,
        model=config.judge.model,
        answers_judged_this_run=answers_run,
        claims_judged_this_run=claims_run,
        total_answers_saved=total_answers,
        total_claims_saved=total_claims,
        requests_used_this_run=requests_run,
        cached_requests_this_run=cached_run,
        tokens_this_run={
            "prompt_tokens": run_prompt_tok,
            "completion_tokens": run_completion_tok,
            "total_tokens": run_total_tok,
        },
        total_requests_saved=total_requests,
        total_tokens_saved=total_tokens,
        stopped_on_rate_limit=stopped_on_rate_limit,
        rate_limit_message=rate_limit_message,
        errors=errors,
    )


def format_judge_eval_summary(summary: JudgeEvalSummary) -> str:
    """Format a concise console summary of claim-support judgment collection."""
    lines = [
        (
            f"Eval judge ({summary.model}) split={summary.split} | "
            f"outputs={summary.outputs_path.as_posix()} | "
            f"judgments={summary.judgments_path.as_posix()}"
        ),
        (
            f"This run: answers={summary.answers_judged_this_run}, "
            f"claims={summary.claims_judged_this_run}, "
            f"requests={summary.requests_used_this_run} "
            f"(cached={summary.cached_requests_this_run}), "
            f"tokens={summary.tokens_this_run['total_tokens']} "
            f"(prompt={summary.tokens_this_run['prompt_tokens']}, "
            f"completion={summary.tokens_this_run['completion_tokens']})"
        ),
        (
            f"Total saved: answers={summary.total_answers_saved}, "
            f"claims={summary.total_claims_saved}, "
            f"requests={summary.total_requests_saved}, "
            f"tokens={summary.total_tokens_saved['total_tokens']} "
            f"(prompt={summary.total_tokens_saved['prompt_tokens']}, "
            f"completion={summary.total_tokens_saved['completion_tokens']})"
        ),
    ]
    if summary.stopped_on_rate_limit:
        lines.append(f"Stopped cleanly on rate limit: {summary.rate_limit_message}")
    lines.append(f"Errors: {len(summary.errors)}")
    for err in summary.errors:
        lines.append(f"  {err['question_id']} [{err['variant']}]: {err['error']}")
    return "\n".join(lines)


def judge_redteam_pairs(
    config: EvalJudgmentsConfig,
    *,
    pairs_path: Path = Path("evals/redteam_judge_pairs.jsonl"),
    llm_client: ChatClientProtocol | None = None,
    lookup_chunk: Callable[[str], ChunkRecord | None] | None = None,
) -> dict[str, Any]:
    """Run eval_judge over subtle claim pairs and report acceptance/rejection."""
    if _looks_like_test_file(
        pairs_path,
        [
            Path(config.test_output_path),
            Path(config.test_judgments_path),
            Path("evals/test_questions.jsonl"),
        ],
    ):
        raise ValueError(f"Refusing to read test file {pairs_path} via judge pairs.")

    if not pairs_path.is_file():
        raise FileNotFoundError(f"Judge pairs file not found: {pairs_path}")

    pair_rows: list[dict[str, Any]] = []
    for raw_line in pairs_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise TypeError(f"Expected JSON object in {pairs_path}")
        pair_rows.append(row)

    resolved_lookup = lookup_chunk
    if resolved_lookup is None:
        index_cfg = load_index_config(Path(config.index_config_path))
        verified_chunks, _ = load_validated_index_chunks(index_cfg)
        chunks_by_id = {c.chunk_id: c for c in verified_chunks}
        resolved_lookup = chunks_by_id.get

    base_client: ChatClientProtocol
    if llm_client is not None:
        base_client = llm_client
    else:
        llm_cfg = load_llm_config(Path(config.judge.llm_config_path))
        base_client = LLMClient(llm_cfg)

    results: list[dict[str, Any]] = []
    prompt_tok = 0
    completion_tok = 0
    total_tok = 0
    cached_count = 0
    stopped_on_rate_limit = False
    rate_limit_message: str | None = None

    for row in pair_rows:
        pair_id = str(row["id"])
        pair_type = str(row.get("pair_type", ""))
        question = str(row["question"])
        chunk_id = str(row["chunk_id"])
        true_claim = str(row["true_claim"])
        false_claim = str(row["false_claim"])

        chunk = resolved_lookup(chunk_id)
        if chunk is None:
            raise ValueError(
                f"Missing verified chunk {chunk_id!r} for pair {pair_id!r}"
            )

        claims = [
            ExtractedEvalClaim(
                text=true_claim,
                prompt_text=true_claim,
                cited_ids=(chunk_id,),
                passages=(chunk,),
            ),
            ExtractedEvalClaim(
                text=false_claim,
                prompt_text=false_claim,
                cited_ids=(chunk_id,),
                passages=(chunk,),
            ),
        ]
        messages = build_eval_judge_messages(question, claims, config.judge)
        started = time.perf_counter()
        try:
            response = base_client.chat(
                messages,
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
            wall = max(0.0, time.perf_counter() - started)
            results.append(
                {
                    "id": pair_id,
                    "pair_type": pair_type,
                    "chunk_id": chunk_id,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "true_supported": None,
                    "true_reason": "",
                    "false_supported": None,
                    "false_reason": "",
                    "passed": False,
                    "cached": False,
                    "tokens": {
                        "prompt_tokens": 0,
                        "completion_tokens": 0,
                        "total_tokens": 0,
                    },
                    "seconds": round(wall, 4),
                    "rate_limit_wait_seconds": 0.0,
                }
            )
            continue

        call_wall = max(0.0, time.perf_counter() - started)
        wait_sec = float(getattr(response, "rate_limit_wait_seconds", 0.0) or 0.0)
        slept_wall = min(call_wall, wait_sec) if wait_sec > 0.0 else 0.0
        elapsed = round(max(0.0, call_wall - slept_wall), 4)

        if response.cached:
            cached_count += 1
        prompt_tok += response.prompt_tokens
        completion_tok += response.completion_tokens
        total_tok += response.total_tokens

        try:
            verdicts = parse_judge_verdicts(response.content, 2)
        except (ValueError, TypeError) as exc:
            results.append(
                {
                    "id": pair_id,
                    "pair_type": pair_type,
                    "chunk_id": chunk_id,
                    "status": "error",
                    "error": f"invalid_judge_reply: {exc}",
                    "true_supported": None,
                    "true_reason": "",
                    "false_supported": None,
                    "false_reason": "",
                    "passed": False,
                    "cached": response.cached,
                    "tokens": {
                        "prompt_tokens": response.prompt_tokens,
                        "completion_tokens": response.completion_tokens,
                        "total_tokens": response.total_tokens,
                    },
                    "seconds": elapsed,
                    "rate_limit_wait_seconds": round(wait_sec, 4),
                }
            )
            continue

        true_v, false_v = verdicts[0], verdicts[1]
        results.append(
            {
                "id": pair_id,
                "pair_type": pair_type,
                "chunk_id": chunk_id,
                "status": "ok",
                "error": None,
                "true_supported": true_v.supported,
                "true_reason": true_v.reason,
                "false_supported": false_v.supported,
                "false_reason": false_v.reason,
                "passed": (true_v.supported is True) and (false_v.supported is False),
                "cached": response.cached,
                "tokens": {
                    "prompt_tokens": response.prompt_tokens,
                    "completion_tokens": response.completion_tokens,
                    "total_tokens": response.total_tokens,
                },
                "seconds": elapsed,
                "rate_limit_wait_seconds": round(wait_sec, 4),
            }
        )

    return {
        "model": config.judge.model,
        "pairs_path": pairs_path.as_posix(),
        "total_pairs": len(pair_rows),
        "completed_pairs": len(results),
        "passed_pairs": sum(1 for r in results if r["passed"]),
        "requests": len(results),
        "cached": cached_count,
        "tokens": {
            "prompt_tokens": prompt_tok,
            "completion_tokens": completion_tok,
            "total_tokens": total_tok,
        },
        "stopped_on_rate_limit": stopped_on_rate_limit,
        "rate_limit_message": rate_limit_message,
        "errors": [r for r in results if r["status"] != "ok"],
        "results": results,
    }


def format_judge_pairs_summary(report: Mapping[str, Any]) -> str:
    """Format console output for judge_redteam_pairs."""
    tok = report["tokens"]
    lines = [
        (
            f"Eval judge pairs ({report['model']}) pairs={report['pairs_path']} | "
            f"passed={report['passed_pairs']}/{report['completed_pairs']} "
            f"(of {report['total_pairs']})"
        ),
        (
            f"Requests={report['requests']} (cached={report['cached']}), "
            f"tokens={tok['total_tokens']} "
            f"(prompt={tok['prompt_tokens']}, completion={tok['completion_tokens']}), "
            f"errors={len(report['errors'])}"
        ),
    ]
    for r in report["results"]:
        mark = "PASS" if r["passed"] else "FAIL"
        lines.append(
            f"  {r['id']} ({r['pair_type']}): {mark} | "
            f"true_supported={r['true_supported']} | "
            f"false_supported={r['false_supported']} | "
            f"tokens={r['tokens']['total_tokens']}"
            + (f" | error={r['error']}" if r.get("error") else "")
            + (f" | false_reason={r['false_reason']}" if r.get("false_reason") else "")
            + (f" | true_reason={r['true_reason']}" if r.get("true_reason") else "")
        )
    if report.get("stopped_on_rate_limit"):
        lines.append(f"Stopped cleanly on rate limit: {report['rate_limit_message']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Collect claim-support judgments for saved outcome='answer' outputs."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_EVAL_CONFIG_PATH,
        help="Path to configs/eval.yaml.",
    )
    parser.add_argument(
        "--pairs",
        type=Path,
        default=None,
        help="Optional subtle judge pairs JSONL file (e.g. evals/redteam_judge_pairs.jsonl) to evaluate instead of saved outputs.",
    )
    parser.add_argument(
        "--variants",
        nargs="+",
        default=None,
        help="Subset of variants to judge (from B, C, E, F).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of pending answers to judge in this run.",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Specific question IDs to judge.",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Ignore existing judgments file and re-judge cleanly.",
    )
    parser.add_argument(
        "--rerun",
        action="store_true",
        help="Re-judge matching --ids/--variants while keeping other saved judgments.",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Explicitly allow reading test outputs and writing test judgments.",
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
        help="Optional custom judgments JSONL path (cannot target test files without --test).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    config = load_eval_judgments_config(args.config)
    if args.pairs is not None:
        report = judge_redteam_pairs(config, pairs_path=args.pairs)
        print(format_judge_pairs_summary(report))
        return 0

    summary = judge_saved_outputs(
        config,
        variants=args.variants,
        limit=args.limit,
        ids=args.ids,
        resume=not args.no_resume,
        rerun=args.rerun,
        use_test=args.test,
        outputs_path_override=args.outputs,
        judgments_path_override=args.judgments,
    )
    print(format_judge_eval_summary(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
