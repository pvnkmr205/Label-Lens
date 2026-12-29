from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

import yaml

from labellens.agent.loop import ERROR, REFUSAL, AgentResult
from labellens.serve.ask import (
    ChatClientProtocol,
    filter_answer_by_claims,
    split_answer_segments,
)
from labellens.tools.labels import LabelToolkit
from labellens.verify.verifier import (
    CitedPassage,
    Claim,
    ClaimVerdict,
    Judge,
    VerificationResult,
    verify_answer,
)

DEFAULT_VERIFY_CONFIG_PATH = Path("configs/verify.yaml")
_BRACKET_GROUP_RE = re.compile(r"[\[【]\s*([^\[\]【】\n]+?)\s*[\]】]")
_BRACKET_TRAILING_CITE_RE = re.compile(r"[ \t]*[\[【][^\[\]【】\n]+[\]】]")
_VERIFIER_ERROR_PREFIXES = ("judge_error:", "verdict_count_mismatch:")
_VERIFIER_ERROR_EXACT = frozenset({"invalid_verdict"})


def _is_verifier_error(reason: str) -> bool:
    """Return True when abstention was caused by a judge/verifier failure."""
    return reason in _VERIFIER_ERROR_EXACT or reason.startswith(
        _VERIFIER_ERROR_PREFIXES
    )


@dataclass(frozen=True)
class VerifyConfig:
    llm_config_path: str
    model: str
    max_tokens: int
    temperature: float
    reasoning_effort: str
    system_prompt: str
    user_prompt_template: str


@dataclass(frozen=True)
class VerificationAttempt:
    attempt: int
    is_retry: bool
    result: VerificationResult
    tokens_used: int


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
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    return float(value)


def load_verify_config(path: Path = DEFAULT_VERIFY_CONFIG_PATH) -> VerifyConfig:
    """Load judge model settings and prompts from configs/verify.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("verify"), "verify")
    return VerifyConfig(
        llm_config_path=_require_str(cfg, "llm_config_path", "verify"),
        model=_require_str(cfg, "model", "verify"),
        max_tokens=_require_positive_int(cfg, "max_tokens", "verify"),
        temperature=_require_float(cfg, "temperature", "verify"),
        reasoning_effort=_require_str(cfg, "reasoning_effort", "verify"),
        system_prompt=_require_str(cfg, "system_prompt", "verify"),
        user_prompt_template=_require_str(cfg, "user_prompt_template", "verify"),
    )


def build_judge_messages(
    question: str,
    claims: Sequence[Claim],
    config: VerifyConfig,
) -> list[dict[str, str]]:
    """Build system + user messages treating question, claims, and passages as data."""
    claim_blocks: list[str] = []
    for idx, claim in enumerate(claims, start=1):
        passage_lines: list[str] = []
        for p in claim.passages:
            passage_lines.append(
                "    <passage "
                f"chunk_id={quoteattr(p.chunk_id)} "
                f"drug={quoteattr(p.drug)}>"
                f"{escape(p.text)}"
                "</passage>"
            )
        if not passage_lines:
            passage_lines.append("    (none)")
        claim_blocks.append(
            f'<claim index="{idx}">\n'
            f"  <text>{escape(claim.text)}</text>\n"
            f"  <passages>\n" + "\n".join(passage_lines) + "\n  </passages>\n</claim>"
        )

    user_content = config.user_prompt_template.format(
        question=escape(question.strip()),
        claims="\n".join(claim_blocks),
        count=len(claims),
    )
    return [
        {"role": "system", "content": config.system_prompt},
        {"role": "user", "content": user_content},
    ]


def parse_judge_verdicts(raw_content: str, expected_count: int) -> list[ClaimVerdict]:
    """Parse strict JSON verdicts list; raise ValueError on any bad or missing reply."""
    cleaned = raw_content.strip()
    if not cleaned:
        raise ValueError("Judge returned an empty response")

    fence = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Judge response is not valid JSON: {exc.msg}") from exc

    if not isinstance(data, list) or len(data) != expected_count:
        got = len(data) if isinstance(data, list) else type(data).__name__
        raise ValueError(
            f"Judge must return a JSON list of length {expected_count}, got {got}"
        )

    by_index: dict[int, ClaimVerdict] = {}
    for pos, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise TypeError(f"Judge verdict at position {pos} is not an object")
        raw_idx = item.get("index", pos)
        if isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
            raise TypeError(f"Judge verdict missing integer index at position {pos}")
        if raw_idx in by_index or raw_idx < 1 or raw_idx > expected_count:
            raise ValueError(
                f"Invalid or duplicate judge verdict index {raw_idx!r} (expected 1..{expected_count})"
            )
        supported = item.get("supported")
        if not isinstance(supported, bool):
            raise TypeError(
                f"Judge verdict {raw_idx} has non-boolean 'supported': {supported!r}"
            )
        raw_reason = item.get("reason", "")
        if raw_reason is None:
            raw_reason = ""
        if not isinstance(raw_reason, str):
            raise TypeError(
                f"Judge verdict {raw_idx} has non-string 'reason': {raw_reason!r}"
            )
        by_index[raw_idx] = ClaimVerdict(supported=supported, reason=raw_reason.strip())

    return [by_index[i] for i in range(1, expected_count + 1)]


def make_llm_judge(
    config: VerifyConfig,
    llm_client: ChatClientProtocol,
    *,
    on_tokens: Callable[[int], None] | None = None,
) -> Judge:
    """Create a one-call-per-answer Judge using LLMClient (defaults to openai/gpt-oss-20b)."""

    def _judge(question: str, claims: Sequence[Claim]) -> list[ClaimVerdict]:
        messages = build_judge_messages(question, claims, config)
        response = llm_client.chat(
            messages,
            model=config.model,
            temperature=config.temperature,
            max_tokens=config.max_tokens,
            reasoning_effort=config.reasoning_effort,
        )
        if on_tokens is not None:
            on_tokens(response.total_tokens)
        return parse_judge_verdicts(response.content, len(claims))

    return _judge


def _extract_segment_cited_ids(segment: str, cited_set: set[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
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


def build_claims_from_answer(
    answer: str,
    cited_ids: Sequence[str],
    *,
    lookup_passage: Callable[[str], CitedPassage | None],
) -> list[Claim]:
    """Split an answer into claim sentences paired with their cited passages."""
    cited_set = {
        cid.strip() for cid in cited_ids if isinstance(cid, str) and cid.strip()
    }

    def _has_cited_id(segment: str) -> bool:
        return bool(_extract_segment_cited_ids(segment, cited_set))

    segments = split_answer_segments(
        answer.strip(),
        trailing_citation_re=_BRACKET_TRAILING_CITE_RE,
        cited_predicate=_has_cited_id,
    )
    claims: list[Claim] = []
    for seg in segments:
        seg_cids = _extract_segment_cited_ids(seg, cited_set)
        passages: list[CitedPassage] = []
        for cid in seg_cids:
            passage = lookup_passage(cid)
            if passage is not None:
                passages.append(passage)
        claims.append(Claim(text=seg, passages=tuple(passages)))
    return claims


@dataclass
class VerifiedCheckHook:
    """Adapter connecting verify_answer to run_agent()'s check_answer(text, cited) hook."""

    question: str
    format_checker: Callable[[str, list[str]], str | None]
    judge: Judge
    lookup_passage: Callable[[str], CitedPassage | None]
    attempts: list[VerificationAttempt] = field(default_factory=list)
    final_result: VerificationResult | None = None
    retry_used: bool = False
    judge_tokens: int = 0
    _current_call_tokens: int = 0

    def record_tokens(self, tokens: int) -> None:
        self._current_call_tokens += tokens
        self.judge_tokens += tokens

    def __call__(self, answer: str, cited_ids: list[str]) -> str | None:
        format_err = self.format_checker(answer, cited_ids)
        if format_err is not None:
            return format_err

        claims = build_claims_from_answer(
            answer, cited_ids, lookup_passage=self.lookup_passage
        )
        self._current_call_tokens = 0
        vr = verify_answer(
            self.question,
            claims,
            self.judge,
            is_retry=self.retry_used,
        )
        self.attempts.append(
            VerificationAttempt(
                attempt=len(self.attempts) + 1,
                is_retry=self.retry_used,
                result=vr,
                tokens_used=self._current_call_tokens,
            )
        )

        if vr.decision == "retry":
            self.retry_used = True
            reasons = [
                f"{claim.text[:80]} -> {verdict.reason or 'unsupported by cited passage'}"
                for claim, verdict in zip(claims, vr.verdicts, strict=True)
                if not verdict.supported
            ]
            return (
                "Verification found unsupported claims; revise or remove them using only "
                "facts stated in cited passages: " + "; ".join(reasons)
            )

        # For both "accept" and "abstain", exit run_agent cleanly so we do not trigger
        # another model turn; serve/agent applies the kept sentences or standard refusal.
        self.final_result = vr
        return None


def make_toolkit_passage_lookup(
    toolkit: LabelToolkit,
) -> Callable[[str], CitedPassage | None]:
    """Build a CitedPassage lookup function backed by LabelToolkit."""

    def _lookup(chunk_id: str) -> CitedPassage | None:
        chunk = toolkit.get_chunk(chunk_id)
        if chunk is None:
            return None
        return CitedPassage(chunk_id=chunk.chunk_id, drug=chunk.drug, text=chunk.text)

    return _lookup


def build_verified_check_hook(
    *,
    question: str,
    verify_config: VerifyConfig,
    llm_client: ChatClientProtocol,
    lookup_passage: Callable[[str], CitedPassage | None],
    format_checker: Callable[[str, list[str]], str | None],
) -> VerifiedCheckHook:
    """Create a VerifiedCheckHook bound to the real LLM judge."""
    tokens_box: list[int] = []
    judge = make_llm_judge(verify_config, llm_client, on_tokens=tokens_box.append)

    def _tracked_judge(q: str, claims: Sequence[Claim]) -> list[ClaimVerdict]:
        start_idx = len(tokens_box)
        try:
            verdicts = list(judge(q, claims))
        finally:
            added = sum(tokens_box[start_idx:])
            if added:
                hook.record_tokens(added)
        return verdicts

    hook = VerifiedCheckHook(
        question=question,
        format_checker=format_checker,
        judge=_tracked_judge,
        lookup_passage=lookup_passage,
    )
    return hook


def apply_verification(
    result: AgentResult,
    verification: VerificationResult | None,
) -> tuple[AgentResult, int]:
    """Apply VerificationResult decisions ('accept' filtering or 'abstain' refusal) to AgentResult."""
    if verification is None or result.outcome != "answer":
        return result, 0

    if verification.decision == "abstain":
        if _is_verifier_error(verification.reason):
            return (
                AgentResult(
                    outcome="refuse",
                    answer=ERROR,
                    cited_ids=[],
                    steps=result.steps,
                    total_tokens=result.total_tokens,
                    stop_reason="verifier_error",
                ),
                0,
            )
        return (
            AgentResult(
                outcome="refuse",
                answer=REFUSAL,
                cited_ids=[],
                steps=result.steps,
                total_tokens=result.total_tokens,
                stop_reason=f"abstain:{verification.reason or 'unverified'}",
            ),
            len(verification.verdicts),
        )

    if verification.decision == "accept":
        removed_count = (
            sum(1 for v in verification.verdicts if not v.supported)
            if verification.verdicts
            else 0
        )
        if removed_count == 0 and verification.verdicts:
            return result, 0

        cited_set = set(result.cited_ids)

        def _has_cited_id(segment: str) -> bool:
            return bool(_extract_segment_cited_ids(segment, cited_set))

        filtered_answer = (
            filter_answer_by_claims(
                result.answer.strip(),
                [v.supported for v in verification.verdicts],
                trailing_citation_re=_BRACKET_TRAILING_CITE_RE,
                cited_predicate=_has_cited_id,
            )
            if verification.verdicts
            else None
        )
        if filtered_answer is None:
            filtered_answer = "\n".join(verification.kept_sentences) or result.answer
            removed_count = max(
                removed_count,
                len(verification.verdicts) - len(verification.kept_sentences),
            )

        kept_seen: set[str] = set()
        kept_cited: list[str] = []
        for cid in _extract_segment_cited_ids(filtered_answer, cited_set):
            if cid not in kept_seen:
                kept_seen.add(cid)
                kept_cited.append(cid)
        return (
            AgentResult(
                outcome="answer",
                answer=filtered_answer,
                cited_ids=kept_cited,
                steps=result.steps,
                total_tokens=result.total_tokens,
                stop_reason=result.stop_reason,
            ),
            removed_count,
        )

    return result, 0
