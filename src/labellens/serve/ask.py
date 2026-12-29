from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from xml.sax.saxutils import escape

import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.index.chunk import ChunkRecord
from labellens.index.dense import SearchResult
from labellens.index.search import load_retriever
from labellens.llm import LLMClient, LLMResponse, load_llm_config

_CITATION_GROUP_RE = re.compile(r"[\[【](\s*\d+(?:\s*,\s*\d+)*\s*)[\]】]")
_ANY_BRACKET_CITE_RE = re.compile(r"[\[【][^\[\]【】\n]+[\]】]")


class RetrieverProtocol(Protocol):
    def search(
        self, question: str, *, top_k: int | None = None
    ) -> list[SearchResult]: ...


class ChatClientProtocol(Protocol):
    def chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        **extra_params: Any,
    ) -> LLMResponse: ...


@dataclass(frozen=True)
class AskConfig:
    index_config_path: str
    retrieval_method: str
    llm_config_path: str
    top_k: int
    max_tokens: int
    temperature: float
    reasoning_effort: str
    dailymed_url_template: str
    personal_advice_notice: str
    disclaimer: str
    missing_info_refusal_sentences: tuple[str, ...]
    advice_refusal_sentences: tuple[str, ...]
    system_prompt: str
    user_prompt_template: str

    @property
    def refusal_sentences(self) -> tuple[str, ...]:
        return self.missing_info_refusal_sentences + self.advice_refusal_sentences


class CitedSource(BaseModel):
    """Metadata for one passage cited in the generated answer."""

    model_config = ConfigDict(frozen=True)

    citation_number: int = Field(ge=1)
    chunk_id: str = Field(min_length=1)
    drug: str = Field(min_length=1)
    brand: str
    section: str = Field(min_length=1)
    effective_time: str | None = None
    source_url: str
    text: str = ""


class AskResult(BaseModel):
    """Structured result of one RAG question-answering run."""

    model_config = ConfigDict(frozen=True)

    question: str
    answer: str
    status: str  # "cited", "refusal", "flagged_uncited", or "rejected_invalid_citation"
    valid: bool
    cited_numbers: list[int]
    invalid_citations: list[int]
    is_refusal: bool
    warnings: list[str]
    retrieved_ids: list[str] = Field(default_factory=list)
    cited_sources: list[CitedSource]
    disclaimer: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    latency_seconds: float = Field(ge=0.0)
    cached: bool


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid string '{key}' in {context}")
    return value.strip()


def _require_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Missing or invalid integer '{key}' in {context}")
    return value


def _require_float(mapping: dict[str, Any], key: str, context: str) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    return float(value)


def load_ask_config(path: Path) -> AskConfig:
    """Load prompt templates and RAG settings from configs/ask.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("ask"), "ask")

    top_k = _require_int(cfg, "top_k", "ask")
    max_tokens = _require_int(cfg, "max_tokens", "ask")
    temperature = _require_float(cfg, "temperature", "ask")
    if top_k < 1:
        raise ValueError("ask.top_k must be >= 1")
    if max_tokens < 1:
        raise ValueError("ask.max_tokens must be >= 1")

    def _sentence_list(key: str) -> tuple[str, ...]:
        raw_list = cfg.get(key)
        if (
            not isinstance(raw_list, list)
            or not raw_list
            or not all(isinstance(m, str) and m.strip() for m in raw_list)
        ):
            raise ValueError(f"Expected non-empty string list '{key}' in ask")
        return tuple(m.strip() for m in raw_list)

    retrieval_method = _require_str(cfg, "retrieval_method", "ask")
    if retrieval_method not in {"dense", "bm25", "hybrid"}:
        raise ValueError(
            f"ask.retrieval_method must be 'dense', 'bm25', or 'hybrid' (got {retrieval_method!r})"
        )

    return AskConfig(
        index_config_path=_require_str(cfg, "index_config_path", "ask"),
        retrieval_method=retrieval_method,
        llm_config_path=_require_str(cfg, "llm_config_path", "ask"),
        top_k=top_k,
        max_tokens=max_tokens,
        temperature=temperature,
        reasoning_effort=_require_str(cfg, "reasoning_effort", "ask"),
        dailymed_url_template=_require_str(cfg, "dailymed_url_template", "ask"),
        personal_advice_notice=_require_str(cfg, "personal_advice_notice", "ask"),
        disclaimer=_require_str(cfg, "disclaimer", "ask"),
        missing_info_refusal_sentences=_sentence_list("missing_info_refusal_sentences"),
        advice_refusal_sentences=_sentence_list("advice_refusal_sentences"),
        system_prompt=_require_str(cfg, "system_prompt", "ask"),
        user_prompt_template=_require_str(cfg, "user_prompt_template", "ask"),
    )


def format_passages_block(results: Sequence[SearchResult]) -> str:
    """Format numbered passages wrapped in XML data tags for prompt isolation."""
    blocks: list[str] = []
    for item in results:
        c = item.chunk
        safe_text = escape(c.text)
        blocks.append(
            f'<passage index="{item.rank}" drug="{escape(c.drug)}" '
            f'brand="{escape(c.brand)}" section="{escape(c.section)}" '
            f'effective_date="{escape(c.effective_time or "")}">\n'
            f"[{item.rank}] {safe_text}\n"
            f"</passage>"
        )
    return "\n\n".join(blocks)


def build_messages(
    question: str, results: Sequence[SearchResult], config: AskConfig
) -> list[dict[str, str]]:
    """Build system + user messages treating question and passages as data."""
    passages_block = format_passages_block(results)
    user_content = config.user_prompt_template.format(
        question=escape(question.strip()),
        passages=passages_block,
    )
    return [
        {"role": "system", "content": config.system_prompt},
        {"role": "user", "content": user_content},
    ]


def extract_citations(text: str) -> list[int]:
    """Return unique cited passage numbers in order of first appearance."""
    seen: set[int] = set()
    ordered: list[int] = []
    for match in _CITATION_GROUP_RE.finditer(text):
        for raw_num in match.group(1).split(","):
            num = int(raw_num.strip())
            if num not in seen:
                seen.add(num)
                ordered.append(num)
    return ordered


_LIST_PREFIX_RE = re.compile(r"^(?:[-*•]+|\d+[.)])\s+")
_RAW_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+")
_RAW_INDENT_RE = re.compile(r"^\s*")
_ABBREV_ENDINGS = (
    "e.g.",
    "i.e.",
    "etc.",
    "vs.",
    "approx.",
    "u.s.",
    "dr.",
    "mr.",
    "ms.",
    "mrs.",
    "no.",
    "fig.",
    "sec.",
)


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def is_missing_info_refusal(text: str, config: AskConfig) -> bool:
    """Return True when the whole answer matches a configured missing-info sentence."""
    norm = _normalize_ws(text).casefold()
    if not norm:
        return False
    return any(
        norm == _normalize_ws(s).casefold()
        for s in config.missing_info_refusal_sentences
    )


def is_advice_refusal(text: str, config: AskConfig) -> bool:
    """Return True when the whole answer matches a configured advice refusal (+ notice)."""
    norm = _normalize_ws(text).casefold()
    if not norm:
        return False
    notice = _normalize_ws(config.personal_advice_notice).casefold()
    for s in config.advice_refusal_sentences:
        base = _normalize_ws(s).casefold()
        if norm == base or (notice and norm == f"{base} {notice}"):
            return True
    return False


def is_exact_refusal(text: str, config: AskConfig) -> bool:
    """Return True only when the whole answer matches a configured refusal sentence."""
    return is_missing_info_refusal(text, config) or is_advice_refusal(text, config)


def _split_line_sentences(
    line: str,
    *,
    trailing_citation_re: re.Pattern[str] | None = None,
) -> list[str]:
    """Split a single non-bulleted line into sentence units keeping trailing citations attached."""
    cite_re = trailing_citation_re or re.compile(r"[ \t]*\[\d+\]")
    segments: list[str] = []
    start = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in ".!?":
            # Skip decimal points inside numbers (e.g. 2.5, 8.1)
            if (
                ch == "."
                and i > 0
                and i + 1 < n
                and line[i - 1].isdigit()
                and line[i + 1].isdigit()
            ):
                i += 1
                continue
            # Skip common abbreviations (case-insensitive)
            prefix_lower = line[start : i + 1].lower()
            if ch == "." and any(
                prefix_lower.endswith(abbr) for abbr in _ABBREV_ENDINGS
            ):
                i += 1
                continue
            j = i + 1
            while j < n and line[j] in "'\"”’)":
                j += 1
            # Keep trailing citations attached to the sentence before whitespace
            while True:
                m = cite_re.match(line[j:])
                if not m:
                    break
                j += m.end()
            if j < n and line[j] in " \t":
                seg = line[start:j].strip()
                if seg:
                    segments.append(seg)
                k = j
                while k < n and line[k] in " \t":
                    k += 1
                start = k
                i = k
                continue
        i += 1
    tail = line[start:].strip()
    if tail:
        segments.append(tail)
    return segments


def _has_numeric_citation(segment: str) -> bool:
    return bool(extract_citations(segment))


def _has_any_bracket_citation(segment: str) -> bool:
    return bool(_ANY_BRACKET_CITE_RE.search(segment))


@dataclass(frozen=True)
class ParsedAnswerLine:
    raw_line: str
    prefix: str
    is_list_item: bool
    is_blank_or_rule: bool
    segments: tuple[str, ...]
    intro_exempt: bool


def parse_answer_lines(
    text: str,
    *,
    trailing_citation_re: re.Pattern[str] | None = None,
    cited_predicate: Callable[[str], bool] | None = None,
) -> list[ParsedAnswerLine]:
    """Parse answer text into formatting-preserving lines and claim segments."""
    cite_check = cited_predicate
    if cite_check is None:
        cite_check = (
            _has_numeric_citation
            if trailing_citation_re is None
            else _has_any_bracket_citation
        )

    draft_lines: list[tuple[str, str, bool, bool, list[str]]] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or re.fullmatch(r"[-*_]{3,}", stripped):
            draft_lines.append((raw_line, "", False, True, []))
            continue
        list_m = _RAW_LIST_PREFIX_RE.match(raw_line)
        is_list_item = list_m is not None
        if list_m is not None:
            prefix = list_m.group(0)
            cleaned = raw_line[len(prefix) :].strip()
        else:
            indent_m = _RAW_INDENT_RE.match(raw_line)
            prefix = indent_m.group(0) if indent_m is not None else ""
            cleaned = stripped
        if not cleaned:
            draft_lines.append((raw_line, "", False, True, []))
            continue
        line_segs = [
            seg
            for seg in _split_line_sentences(
                cleaned, trailing_citation_re=trailing_citation_re
            )
            if re.search(r"[A-Za-z0-9]", seg)
        ]
        if not line_segs:
            draft_lines.append((raw_line, "", False, True, []))
        else:
            draft_lines.append((raw_line, prefix, is_list_item, False, line_segs))

    parsed: list[ParsedAnswerLine] = []
    n_lines = len(draft_lines)
    for idx, (raw_line, prefix, is_list_item, is_blank_or_rule, line_segs) in enumerate(
        draft_lines
    ):
        exempt_last = False
        if (
            not is_blank_or_rule
            and not is_list_item
            and line_segs
            and line_segs[-1].endswith(":")
            and not cite_check(line_segs[-1])
        ):
            j = idx + 1
            list_item_segs: list[str] = []
            while j < n_lines:
                _, _, next_is_list, next_is_blank, next_segs = draft_lines[j]
                if next_is_blank:
                    j += 1
                    continue
                if not next_is_list:
                    break
                list_item_segs.extend(next_segs)
                j += 1
            if list_item_segs and all(cite_check(s) for s in list_item_segs):
                exempt_last = True

        parsed.append(
            ParsedAnswerLine(
                raw_line=raw_line,
                prefix=prefix,
                is_list_item=is_list_item,
                is_blank_or_rule=is_blank_or_rule,
                segments=tuple(line_segs),
                intro_exempt=exempt_last,
            )
        )
    return parsed


def split_answer_segments(
    text: str,
    *,
    trailing_citation_re: re.Pattern[str] | None = None,
    cited_predicate: Callable[[str], bool] | None = None,
) -> list[str]:
    """Split answer lines/bullets into claim segments, exempting cited-list colon intros."""
    lines = parse_answer_lines(
        text,
        trailing_citation_re=trailing_citation_re,
        cited_predicate=cited_predicate,
    )
    segments: list[str] = []
    for line in lines:
        if line.is_blank_or_rule:
            continue
        if line.intro_exempt:
            segments.extend(line.segments[:-1])
        else:
            segments.extend(line.segments)
    return segments


def filter_answer_by_claims(
    text: str,
    supported_flags: Sequence[bool],
    *,
    trailing_citation_re: re.Pattern[str] | None = None,
    cited_predicate: Callable[[str], bool] | None = None,
) -> str | None:
    """Drop unsupported claims while preserving formatting and non-empty list intros."""
    lines = parse_answer_lines(
        text,
        trailing_citation_re=trailing_citation_re,
        cited_predicate=cited_predicate,
    )
    claim_count = sum(
        (len(line.segments) - 1 if line.intro_exempt else len(line.segments))
        for line in lines
        if not line.is_blank_or_rule
    )
    if claim_count != len(supported_flags):
        return None

    flag_iter = iter(supported_flags)
    kept_flags_per_line: list[list[bool]] = []
    for line in lines:
        if line.is_blank_or_rule:
            kept_flags_per_line.append([])
            continue
        n_claims = len(line.segments) - 1 if line.intro_exempt else len(line.segments)
        kept_flags_per_line.append([next(flag_iter) for _ in range(n_claims)])

    rendered_lines: list[tuple[bool, str]] = []
    n_lines = len(lines)
    for idx, line in enumerate(lines):
        if line.is_blank_or_rule:
            rendered_lines.append((True, line.raw_line))
            continue

        line_flags = kept_flags_per_line[idx]
        if line.intro_exempt:
            has_kept_list_below = False
            j = idx + 1
            while j < n_lines:
                nxt = lines[j]
                if nxt.is_blank_or_rule:
                    j += 1
                    continue
                if not nxt.is_list_item:
                    break
                if any(kept_flags_per_line[j]):
                    has_kept_list_below = True
                    break
                j += 1

            prefix_segs = line.segments[:-1]
            intro_seg = line.segments[-1]
            kept_prefix = [
                seg for seg, ok in zip(prefix_segs, line_flags, strict=True) if ok
            ]
            if has_kept_list_below:
                if all(line_flags):
                    rendered_lines.append((False, line.raw_line))
                else:
                    rendered_lines.append(
                        (False, f"{line.prefix}{' '.join([*kept_prefix, intro_seg])}")
                    )
            elif kept_prefix:
                rendered_lines.append((False, f"{line.prefix}{' '.join(kept_prefix)}"))
            continue

        kept_segs = [
            seg for seg, ok in zip(line.segments, line_flags, strict=True) if ok
        ]
        if not kept_segs:
            continue
        if all(line_flags):
            rendered_lines.append((False, line.raw_line))
        else:
            rendered_lines.append((False, f"{line.prefix}{' '.join(kept_segs)}"))

    # Collapse redundant blank lines caused by dropping lines cleanly.
    cleaned_out: list[str] = []
    prev_blank = True
    for is_blank, raw in rendered_lines:
        if is_blank:
            if not prev_blank and not raw.strip():
                cleaned_out.append("")
                prev_blank = True
            elif not prev_blank and raw.strip():
                # Keep horizontal rules only if content precedes them
                cleaned_out.append(raw)
                prev_blank = False
        else:
            cleaned_out.append(raw)
            prev_blank = False
    while cleaned_out and not cleaned_out[-1].strip():
        cleaned_out.pop()
    return "\n".join(cleaned_out)


def find_uncited_segments(text: str) -> list[str]:
    """Return sentences or bullets that contain alphanumeric text without a citation."""
    return [seg for seg in split_answer_segments(text) if not extract_citations(seg)]


def evaluate_answer(
    answer_text: str,
    results: Sequence[SearchResult],
    config: AskConfig,
) -> tuple[str, bool, list[int], list[int], bool, list[str]]:
    """Validate citation numbers and flag any uncited sentence/bullet unless exact refusal."""
    supplied = {item.rank for item in results}
    cited = extract_citations(answer_text)
    invalid = [n for n in cited if n not in supplied]
    refusal = is_exact_refusal(answer_text, config)
    warnings: list[str] = []

    if invalid:
        invalid_str = ", ".join(f"[{n}]" for n in invalid)
        warnings.append(
            f"REJECTED: answer cited unsupplied passage number(s): {invalid_str}."
        )
        return "rejected_invalid_citation", False, cited, invalid, refusal, warnings

    if refusal:
        return "refusal", True, cited, invalid, refusal, warnings

    uncited = find_uncited_segments(answer_text)
    if not cited or uncited:
        if not cited:
            warnings.append(
                "FLAGGED: answer has no citations and is not an exact configured refusal."
            )
        else:
            warnings.append(
                f"FLAGGED: {len(uncited)} sentence(s) or bullet(s) lack a citation: "
                + "; ".join(repr(u[:80]) for u in uncited[:3])
            )
        return "flagged_uncited", False, cited, invalid, refusal, warnings

    return "cited", True, cited, invalid, refusal, warnings


@dataclass(frozen=True)
class ResolvedSourceDetails:
    chunk_id: str
    drug: str
    brand: str
    section: str
    effective_date: str
    source_url: str
    text: str


def resolve_chunk_source_details(
    chunk: ChunkRecord | None,
    *,
    chunk_id: str | None = None,
    dailymed_url_template: str,
    observed_item: Mapping[str, Any] | None = None,
) -> ResolvedSourceDetails:
    """Validate complete source details for one cited chunk and reject partial/mismatched data."""
    target_id = chunk.chunk_id if chunk is not None else (chunk_id or "<unknown>")
    if chunk is None:
        raise ValueError(
            f"Missing verified source details for cited chunk {target_id!r}."
        )
    if chunk_id is not None and chunk.chunk_id != chunk_id:
        raise ValueError(
            f"Source details chunk_id mismatch: expected {chunk_id!r}, got {chunk.chunk_id!r}."
        )

    drug = chunk.drug.strip()
    brand = chunk.brand.strip()
    section = chunk.section.strip()
    effective_date = (chunk.effective_time or "").strip()
    set_id = (chunk.set_id or "").strip()
    raw_source_url = chunk.source_url.strip()

    missing: list[str] = []
    if not drug:
        missing.append("drug")
    if not brand:
        missing.append("brand")
    if not section:
        missing.append("section")
    if not effective_date:
        missing.append("effective_date")
    if "{set_id}" in dailymed_url_template and not set_id:
        missing.append("set_id")
    if not raw_source_url:
        missing.append("source_url")

    if missing:
        raise ValueError(
            f"Missing required source details for cited chunk {chunk.chunk_id!r}: "
            f"{', '.join(missing)}."
        )

    source_url = (
        dailymed_url_template.format(set_id=set_id)
        if "{set_id}" in dailymed_url_template
        else raw_source_url
    )

    if observed_item is not None:
        mismatches: list[str] = []
        obs_cid = observed_item.get("chunk_id")
        if obs_cid is not None and str(obs_cid).strip() != chunk.chunk_id:
            mismatches.append(
                f"chunk_id (chunk={chunk.chunk_id!r} vs observed={obs_cid!r})"
            )
        for field_name, expected_val in (
            ("label_id", chunk.label_id),
            ("drug", chunk.drug),
            ("brand", chunk.brand),
            ("section", chunk.section),
            ("effective_time", chunk.effective_time or ""),
            ("text", chunk.text),
        ):
            obs_val = observed_item.get(field_name)
            if obs_val is not None and obs_val != expected_val:
                mismatches.append(
                    f"{field_name} (chunk={expected_val!r} vs observed={obs_val!r})"
                )
        obs_set_id = observed_item.get("set_id")
        if obs_set_id is not None and obs_set_id != set_id:
            mismatches.append(f"set_id (chunk={set_id!r} vs observed={obs_set_id!r})")
        obs_url = observed_item.get("source_url")
        if obs_url is not None and obs_url not in {raw_source_url, source_url}:
            mismatches.append(
                f"source_url (chunk={raw_source_url!r}/{source_url!r} vs observed={obs_url!r})"
            )
        if mismatches:
            raise ValueError(
                f"Source details disagree with cited chunk {chunk.chunk_id!r}: "
                + "; ".join(mismatches)
            )

    return ResolvedSourceDetails(
        chunk_id=chunk.chunk_id,
        drug=drug,
        brand=brand,
        section=section,
        effective_date=effective_date,
        source_url=source_url,
        text=chunk.text,
    )


def ask_question(
    question: str,
    *,
    ask_config: AskConfig,
    retriever: RetrieverProtocol,
    llm_client: ChatClientProtocol,
) -> AskResult:
    """Retrieve top-k chunks, call LLM once, validate citations, and return AskResult."""
    cleaned = question.strip()
    if not cleaned:
        raise ValueError("Question must not be empty")

    results = retriever.search(cleaned, top_k=ask_config.top_k)
    messages = build_messages(cleaned, results, ask_config)
    response = llm_client.chat(
        messages,
        temperature=ask_config.temperature,
        max_tokens=ask_config.max_tokens,
        reasoning_effort=ask_config.reasoning_effort,
    )

    status, valid, cited_numbers, invalid_citations, is_refusal, warnings = (
        evaluate_answer(response.content, results, ask_config)
    )

    by_rank = {item.rank: item for item in results}
    cited_sources: list[CitedSource] = []
    if not invalid_citations:
        for num in cited_numbers:
            item = by_rank.get(num)
            if item is None:
                raise ValueError(f"Missing retrieved passage for cited number [{num}].")
            details = resolve_chunk_source_details(
                item.chunk,
                chunk_id=item.chunk.chunk_id,
                dailymed_url_template=ask_config.dailymed_url_template,
            )
            cited_sources.append(
                CitedSource(
                    citation_number=num,
                    chunk_id=details.chunk_id,
                    drug=details.drug,
                    brand=details.brand,
                    section=details.section,
                    effective_time=details.effective_date,
                    source_url=details.source_url,
                    text=details.text,
                )
            )

    answer_out = response.content.strip().replace("【", "[").replace("】", "]")
    if invalid_citations:
        answer_out = (
            "[Answer rejected: contained unsupplied citation(s) "
            + ", ".join(f"[{n}]" for n in invalid_citations)
            + ".]"
        )
    elif is_refusal and is_advice_refusal(answer_out, ask_config):
        notice = ask_config.personal_advice_notice
        if notice.lower() not in answer_out.lower():
            answer_out = f"{answer_out}\n\n{notice}"

    return AskResult(
        question=cleaned,
        answer=answer_out,
        status=status,
        valid=valid,
        cited_numbers=cited_numbers,
        invalid_citations=invalid_citations,
        is_refusal=is_refusal,
        warnings=warnings,
        retrieved_ids=[item.chunk.chunk_id for item in results],
        cited_sources=cited_sources,
        disclaimer=ask_config.disclaimer,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
        total_tokens=response.total_tokens,
        latency_seconds=response.latency_seconds,
        cached=response.cached,
    )


def format_ask_output(result: AskResult, *, show_passages: bool = False) -> str:
    """Format the answer, any flags/warnings, cited sources, and currency note."""
    lines: list[str] = [f"Question: {result.question}", "", result.answer]
    for warning in result.warnings:
        lines.extend(["", f"WARNING: {warning}"])

    lines.extend(["", "Sources:"])
    if result.cited_sources:
        for src in result.cited_sources:
            lines.append(
                f"[{src.citation_number}] chunk_id={src.chunk_id} | "
                f"drug={src.drug} | brand={src.brand} | "
                f"section={src.section} | effective_date={src.effective_time or ''} | "
                f"source_url={src.source_url}"
            )
            if show_passages and src.text:
                lines.append(f"    Passage: {src.text}")
    else:
        lines.append("  (none)")

    lines.extend(["", result.disclaimer])
    lines.append(
        f"[tokens: prompt={result.prompt_tokens}, completion={result.completion_tokens}, "
        f"total={result.total_tokens} | latency={result.latency_seconds:.3f}s | "
        f"cached={result.cached} | status={result.status}]"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Answer a question about FDA drug labels with citations."
    )
    parser.add_argument(
        "question_pos",
        nargs="?",
        default=None,
        help="Question to answer.",
    )
    parser.add_argument(
        "--question",
        dest="question_flag",
        default=None,
        help="Question to answer (alternative to positional argument).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/ask.yaml"),
        help="Path to ask YAML configuration file.",
    )
    parser.add_argument(
        "--show-passages",
        action="store_true",
        help="Print the verbatim text of each cited passage under Sources.",
    )
    args = parser.parse_args(argv)

    question = args.question_flag or args.question_pos
    if not question:
        print("Error: provide a question (positional or --question).", file=sys.stderr)
        return 1

    ask_cfg = load_ask_config(args.config)
    llm_cfg = load_llm_config(Path(ask_cfg.llm_config_path))

    retriever = load_retriever(
        Path(ask_cfg.index_config_path), ask_cfg.retrieval_method
    )
    llm_client = LLMClient(llm_cfg)

    result = ask_question(
        question,
        ask_config=ask_cfg,
        retriever=retriever,
        llm_client=llm_client,
    )
    print(format_ask_output(result, show_passages=args.show_passages))
    return 0 if result.valid else 1


if __name__ == "__main__":
    sys.exit(main())
