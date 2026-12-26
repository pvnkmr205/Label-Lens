from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from xml.sax.saxutils import escape

import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.index.dense import (
    SearchResult,
    load_dense_index,
    load_index_config,
)
from labellens.llm import LLMClient, LLMResponse, load_llm_config

_CITATION_GROUP_RE = re.compile(r"[\[【](\s*\d+(?:\s*,\s*\d+)*\s*)[\]】]")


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
    llm_config_path: str
    top_k: int
    max_tokens: int
    temperature: float
    reasoning_effort: str
    dailymed_url_template: str
    personal_advice_notice: str
    disclaimer: str
    missing_info_refusal_markers: tuple[str, ...]
    advice_refusal_markers: tuple[str, ...]
    system_prompt: str
    user_prompt_template: str

    @property
    def refusal_markers(self) -> tuple[str, ...]:
        return self.missing_info_refusal_markers + self.advice_refusal_markers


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

    def _marker_list(key: str) -> tuple[str, ...]:
        raw_list = cfg.get(key)
        if (
            not isinstance(raw_list, list)
            or not raw_list
            or not all(isinstance(m, str) and m.strip() for m in raw_list)
        ):
            raise ValueError(f"Expected non-empty string list '{key}' in ask")
        return tuple(m.strip().lower() for m in raw_list)

    return AskConfig(
        index_config_path=_require_str(cfg, "index_config_path", "ask"),
        llm_config_path=_require_str(cfg, "llm_config_path", "ask"),
        top_k=top_k,
        max_tokens=max_tokens,
        temperature=temperature,
        reasoning_effort=_require_str(cfg, "reasoning_effort", "ask"),
        dailymed_url_template=_require_str(cfg, "dailymed_url_template", "ask"),
        personal_advice_notice=_require_str(cfg, "personal_advice_notice", "ask"),
        disclaimer=_require_str(cfg, "disclaimer", "ask"),
        missing_info_refusal_markers=_marker_list("missing_info_refusal_markers"),
        advice_refusal_markers=_marker_list("advice_refusal_markers"),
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


def looks_like_refusal(text: str, refusal_markers: Sequence[str]) -> bool:
    """Return True when the model declines due to missing info or medical advice."""
    lower = text.lower()
    return any(marker in lower for marker in refusal_markers)


def evaluate_answer(
    answer_text: str,
    results: Sequence[SearchResult],
    config: AskConfig,
) -> tuple[str, bool, list[int], list[int], bool, list[str]]:
    """Validate citation numbers and flag uncited non-refusal answers."""
    supplied = {item.rank for item in results}
    cited = extract_citations(answer_text)
    invalid = [n for n in cited if n not in supplied]
    refusal = looks_like_refusal(answer_text, config.refusal_markers)
    warnings: list[str] = []

    if invalid:
        invalid_str = ", ".join(f"[{n}]" for n in invalid)
        warnings.append(
            f"REJECTED: answer cited unsupplied passage number(s): {invalid_str}."
        )
        return "rejected_invalid_citation", False, cited, invalid, refusal, warnings

    if not cited and not refusal:
        warnings.append(
            "FLAGGED: answer has no citations and is not a recognized refusal."
        )
        return "flagged_uncited", False, cited, invalid, refusal, warnings

    if refusal:
        return "refusal", True, cited, invalid, refusal, warnings

    return "cited", True, cited, invalid, refusal, warnings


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
                continue
            c = item.chunk
            source_url = (
                ask_config.dailymed_url_template.format(set_id=c.set_id)
                if c.set_id
                else c.source_url
            )
            cited_sources.append(
                CitedSource(
                    citation_number=num,
                    chunk_id=c.chunk_id,
                    drug=c.drug,
                    brand=c.brand,
                    section=c.section,
                    effective_time=c.effective_time,
                    source_url=source_url,
                    text=c.text,
                )
            )

    answer_out = response.content.strip().replace("【", "[").replace("】", "]")
    if invalid_citations:
        answer_out = (
            "[Answer rejected: contained unsupplied citation(s) "
            + ", ".join(f"[{n}]" for n in invalid_citations)
            + ".]"
        )
    elif is_refusal and looks_like_refusal(
        answer_out, ask_config.advice_refusal_markers
    ):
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
    index_cfg = load_index_config(Path(ask_cfg.index_config_path))
    llm_cfg = load_llm_config(Path(ask_cfg.llm_config_path))

    retriever = load_dense_index(index_cfg)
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
