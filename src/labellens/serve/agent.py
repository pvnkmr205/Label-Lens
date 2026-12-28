from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

import yaml

from labellens.agent.loop import (
    ActionChooser,
    AgentLimits,
    AgentResult,
    AgentStep,
    run_agent,
)
from labellens.llm import LLMClient, load_llm_config
from labellens.serve.ask import ChatClientProtocol, split_answer_segments
from labellens.serve.verifier import (
    VerificationAttempt,
    apply_verification,
    build_verified_check_hook,
    load_verify_config,
    make_toolkit_passage_lookup,
)
from labellens.tools.adapters import DEFAULT_AGENT_CONFIG_PATH, build_agent_tools
from labellens.tools.labels import LabelToolkit

_BRACKET_GROUP_RE = re.compile(r"[\[【]\s*([^\[\]【】\n]+?)\s*[\]】]")
_BRACKET_TRAILING_CITE_RE = re.compile(r"[ \t]*[\[【][^\[\]【】\n]+[\]】]")
_CITATION_LIKE_RE = re.compile(
    r"^(?:\d+|[A-Za-z0-9]+[-_:][A-Za-z0-9:._-]+|[A-Za-z]{1,12}\d+|\d+[A-Za-z]+)$"
)


@dataclass(frozen=True)
class AgentServeConfig:
    limits: AgentLimits
    llm_config_path: str
    tools_config_path: str
    verify_config_path: str
    traces_dir: str
    trace_store_text: bool
    max_output_tokens: int
    temperature: float
    reasoning_effort: str
    response_format: dict[str, Any] | None
    dailymed_url_template: str
    disclaimer: str
    system_prompt: str
    user_prompt_template: str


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


def _require_bool(mapping: dict[str, Any], key: str, context: str) -> bool:
    value = mapping.get(key)
    if not isinstance(value, bool):
        raise TypeError(f"Missing or invalid boolean '{key}' in {context}")
    return value


def load_agent_config(
    path: Path = DEFAULT_AGENT_CONFIG_PATH,
) -> AgentServeConfig:
    """Load agent limits, LLM params, and prompts from configs/agent.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("agent"), "agent")

    limits = AgentLimits(
        max_lookups=_require_positive_int(cfg, "max_lookups", "agent"),
        max_empty_searches=_require_positive_int(cfg, "max_empty_searches", "agent"),
        max_tokens=_require_positive_int(cfg, "max_tokens", "agent"),
    )
    raw_response_format = cfg.get("response_format")
    response_format = (
        _require_mapping(raw_response_format, "agent.response_format")
        if raw_response_format is not None
        else None
    )
    return AgentServeConfig(
        limits=limits,
        llm_config_path=_require_str(cfg, "llm_config_path", "agent"),
        tools_config_path=_require_str(cfg, "tools_config_path", "agent"),
        verify_config_path=_require_str(cfg, "verify_config_path", "agent"),
        traces_dir=_require_str(cfg, "traces_dir", "agent"),
        trace_store_text=_require_bool(cfg, "trace_store_text", "agent"),
        max_output_tokens=_require_positive_int(cfg, "max_output_tokens", "agent"),
        temperature=_require_float(cfg, "temperature", "agent"),
        reasoning_effort=_require_str(cfg, "reasoning_effort", "agent"),
        response_format=response_format,
        dailymed_url_template=_require_str(cfg, "dailymed_url_template", "agent"),
        disclaimer=_require_str(cfg, "disclaimer", "agent"),
        system_prompt=_require_str(cfg, "system_prompt", "agent"),
        user_prompt_template=_require_str(cfg, "user_prompt_template", "agent"),
    )


def _extract_segment_tokens(
    segment: str, cited_set: set[str]
) -> tuple[list[str], list[str]]:
    """Return (valid_cited_ids, unlisted_citation_tokens) found in one segment."""
    valid: list[str] = []
    invalid: list[str] = []
    for match in _BRACKET_GROUP_RE.finditer(segment):
        parts = [part.strip() for part in match.group(1).split(",") if part.strip()]
        if not parts:
            continue
        if any(" " in part or "\t" in part for part in parts):
            # Support whitespace-delimited citation lists if all parts are valid IDs.
            ws_tokens = match.group(1).split()
            if all(tok in cited_set for tok in ws_tokens):
                valid.extend(ws_tokens)
            continue
        for tok in parts:
            if tok in cited_set:
                valid.append(tok)
            elif ":" in tok or _CITATION_LIKE_RE.fullmatch(tok):
                invalid.append(tok)
    return valid, invalid


def check_answer(answer: str, cited_ids: list[str]) -> str | None:
    """Validate that every sentence or bullet cites a chunk_id from cited_ids."""
    cleaned = answer.strip()
    if not cleaned:
        return "answer text is empty"

    cited_set = {
        cid.strip() for cid in cited_ids if isinstance(cid, str) and cid.strip()
    }
    if not cited_set:
        return "'cited_ids' must contain at least one chunk_id"

    segments = split_answer_segments(
        cleaned, trailing_citation_re=_BRACKET_TRAILING_CITE_RE
    )
    if not segments:
        return "answer contains no claim sentences or bullets"

    unlisted: list[str] = []
    uncited: list[str] = []
    used_cids: set[str] = set()
    for seg in segments:
        valid, bad = _extract_segment_tokens(seg, cited_set)
        unlisted.extend(bad)
        used_cids.update(valid)
        if not valid:
            uncited.append(seg)

    if unlisted:
        unique_bad = list(dict.fromkeys(unlisted))
        return "answer cited chunk ID(s) not listed in cited_ids: " + ", ".join(
            unique_bad[:5]
        )
    if uncited:
        return (
            f"{len(uncited)} sentence(s) or bullet(s) lack a chunk_id citation from cited_ids: "
            + "; ".join(repr(seg[:80]) for seg in uncited[:3])
        )
    ordered_cited = list(
        dict.fromkeys(
            cid.strip() for cid in cited_ids if isinstance(cid, str) and cid.strip()
        )
    )
    unused = [cid for cid in ordered_cited if cid not in used_cids]
    if unused:
        return (
            "'cited_ids' includes chunk ID(s) never cited in the answer: "
            + ", ".join(unused[:5])
        )
    return None


def _parse_json_action(raw_content: str) -> Any:
    cleaned = raw_content.strip()
    fence = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return raw_content


def _format_step_xml(step: AgentStep) -> str:
    payload = step.payload if isinstance(step.payload, dict) else {"raw": step.payload}
    obs = step.observation if isinstance(step.observation, dict) else {}

    attrs = [f"index={quoteattr(str(step.step))}", f"action={quoteattr(step.action)}"]
    for key in ("query", "drug", "section"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            attrs.append(f"{key}={quoteattr(val.strip())}")

    lines = [f"<step {' '.join(attrs)}>"]
    if "error" in obs:
        lines.append(f"  <error>{escape(str(obs['error']))}</error>")
    elif "results" in obs:
        reason = obs.get("reason")
        is_empty = obs.get("is_empty")
        res_attrs: list[str] = []
        if reason is not None:
            res_attrs.append(f"reason={quoteattr(str(reason))}")
        if is_empty is not None:
            res_attrs.append(f"is_empty={quoteattr(str(bool(is_empty)).lower())}")
        attr_str = f" {' '.join(res_attrs)}" if res_attrs else ""
        lines.append(f"  <results{attr_str}>")
        for item in obs.get("results") or []:
            if not isinstance(item, dict):
                continue
            chunk_id = item.get("chunk_id")
            if chunk_id is None and "generic_name" in item:
                lines.append(
                    "    <drug "
                    f"generic_name={quoteattr(str(item.get('generic_name', '')))} "
                    f"brand_name={quoteattr(str(item.get('brand_name', '')))} "
                    f"label_id={quoteattr(str(item.get('label_id', '')))} />"
                )
            else:
                lines.append(
                    "    <passage "
                    f"chunk_id={quoteattr(str(chunk_id or ''))} "
                    f"drug={quoteattr(str(item.get('drug', '')))} "
                    f"brand={quoteattr(str(item.get('brand', '')))} "
                    f"section={quoteattr(str(item.get('section', '')))}>"
                )
                lines.append(f"      {escape(str(item.get('text', '')))}")
                lines.append("    </passage>")
        lines.append("  </results>")
    elif "status" in obs:
        lines.append(f"  <status>{escape(str(obs['status']))}</status>")
    lines.append("</step>")
    return "\n".join(lines)


def format_history_xml(steps: Sequence[AgentStep]) -> str:
    """Serialize prior agent steps and retrieved passages as XML data tags."""
    if not steps:
        return "(none yet)"
    return "\n".join(_format_step_xml(step) for step in steps)


def build_agent_messages(
    question: str,
    steps: Sequence[AgentStep],
    config: AgentServeConfig,
) -> list[dict[str, str]]:
    """Build system + user messages treating question and label data strictly as data."""
    lookups_used = len(steps)
    empty_searches = sum(
        1 for step in steps if step.observation.get("is_empty") is True
    )
    tokens_used = sum(step.tokens_used for step in steps)
    user_content = config.user_prompt_template.format(
        lookups_used=lookups_used,
        max_lookups=config.limits.max_lookups,
        empty_searches=empty_searches,
        max_empty_searches=config.limits.max_empty_searches,
        tokens_used=tokens_used,
        max_tokens=config.limits.max_tokens,
        question=escape(question.strip()),
        history=format_history_xml(steps),
    )
    return [
        {"role": "system", "content": config.system_prompt},
        {"role": "user", "content": user_content},
    ]


def choose_action(
    question: str,
    steps: Sequence[AgentStep],
    *,
    config: AgentServeConfig,
    llm_client: ChatClientProtocol,
) -> tuple[Any, int]:
    """Request one JSON action from the LLM client and return (action, tokens_used)."""
    messages = build_agent_messages(question, steps, config)
    extra_params: dict[str, Any] = {}
    if config.response_format is not None:
        extra_params["response_format"] = config.response_format
    response = llm_client.chat(
        messages,
        temperature=config.temperature,
        max_tokens=config.max_output_tokens,
        reasoning_effort=config.reasoning_effort,
        **extra_params,
    )
    parsed = _parse_json_action(response.content)
    return parsed, response.total_tokens


def make_choose_action(
    config: AgentServeConfig,
    llm_client: ChatClientProtocol,
) -> ActionChooser:
    """Bind config and LLMClient into an ActionChooser callable for run_agent()."""

    def _chooser(question: str, steps: Sequence[AgentStep]) -> tuple[Any, int]:
        return choose_action(question, steps, config=config, llm_client=llm_client)

    return _chooser


def _collect_step_chunks(steps: Sequence[AgentStep]) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for step in steps:
        results = step.observation.get("results")
        if not isinstance(results, list):
            continue
        for item in results:
            if isinstance(item, dict) and isinstance(item.get("chunk_id"), str):
                by_id[item["chunk_id"]] = item
    return by_id


def _format_step_line(step: AgentStep) -> str:
    payload = step.payload if isinstance(step.payload, dict) else {}
    obs = step.observation if isinstance(step.observation, dict) else {}

    args_parts: list[str] = []
    for key in ("query", "drug", "section", "kind", "reason"):
        val = payload.get(key)
        if val is not None and str(val).strip():
            args_parts.append(f"{key}={val!r}")
    args_str = ", ".join(args_parts)

    if "error" in obs:
        obs_str = f"error={obs['error']}"
    elif "results" in obs:
        items = obs.get("results") or []
        reason = obs.get("reason")
        if step.action == "list_drugs":
            obs_str = f"returned={len(items)} drug(s)"
        else:
            cids = [
                str(it.get("chunk_id"))
                for it in items
                if isinstance(it, dict) and it.get("chunk_id")
            ]
            obs_str = f"returned={len(items)} chunk(s)"
            if cids:
                obs_str += f" [{', '.join(cids)}]"
        if reason:
            obs_str += f" reason={reason}"
    elif "status" in obs:
        obs_str = f"status={obs['status']}"
    else:
        obs_str = "done"

    detail = f"({args_str}) " if args_str else ""
    return (
        f"  {step.step}. {step.action} {detail}-> {obs_str} [tokens={step.tokens_used}]"
    )


def format_agent_output(
    question: str,
    result: AgentResult,
    *,
    config: AgentServeConfig,
    toolkit: LabelToolkit | None = None,
    show_passages: bool = False,
    removed_claims_count: int = 0,
    judge_tokens: int = 0,
    verification_decision: str | None = None,
) -> str:
    """Format the agent answer, cited sources, step trace, and totals."""
    lines: list[str] = [f"Question: {question.strip()}", "", result.answer]
    if removed_claims_count > 0:
        lines.extend(
            [
                "",
                (
                    f"[Verifier removed {removed_claims_count} unsupported claim(s); "
                    "showing only kept sentences and their citations.]"
                ),
            ]
        )

    step_chunks = _collect_step_chunks(result.steps)
    lines.extend(["", "Sources:"])
    if result.cited_ids:
        for cid in result.cited_ids:
            chunk = toolkit.get_chunk(cid) if toolkit is not None else None
            if chunk is not None:
                source_url = (
                    config.dailymed_url_template.format(set_id=chunk.set_id)
                    if chunk.set_id
                    else chunk.source_url
                )
                lines.append(
                    f"[{cid}] drug={chunk.drug} | brand={chunk.brand} | "
                    f"section={chunk.section} | effective_date={chunk.effective_time or ''} | "
                    f"source_url={source_url}"
                )
                if show_passages and chunk.text:
                    lines.append(f"    Passage: {chunk.text}")
            else:
                obs_item = step_chunks.get(cid, {})
                lines.append(
                    f"[{cid}] drug={obs_item.get('drug', '')} | "
                    f"brand={obs_item.get('brand', '')} | "
                    f"section={obs_item.get('section', '')}"
                )
                if show_passages and obs_item.get("text"):
                    lines.append(f"    Passage: {obs_item['text']}")
    else:
        lines.append("  (none)")

    lines.extend(["", "Steps:"])
    if result.steps:
        for step in result.steps:
            lines.append(_format_step_line(step))
    else:
        lines.append("  (none)")

    lines.extend(["", config.disclaimer])
    footer = (
        f"[outcome={result.outcome} | stop_reason={result.stop_reason} | "
        f"steps={len(result.steps)} | total_tokens={result.total_tokens}"
    )
    if verification_decision is not None:
        footer += f" | verify={verification_decision} | judge_tokens={judge_tokens}"
    footer += "]"
    lines.append(footer)
    return "\n".join(lines)


_KNOWN_ACTIONS = frozenset(
    {
        "search_labels",
        "get_section",
        "list_drugs",
        "ask_clarification",
        "final_answer",
        "invalid",
        "model_error",
    }
)
_KNOWN_KINDS = frozenset({"answer", "refuse"})
_KNOWN_REFUSE_REASONS = frozenset({"medical_advice", "not_found"})


def _redact_step(
    step: AgentStep,
    *,
    drug_ok: Any,
    section_ok: Any,
    seen_chunk_ids: set[str],
    toolkit: LabelToolkit | None,
) -> dict[str, Any]:
    """Serialize one AgentStep with zero free text."""
    safe_action = step.action if step.action in _KNOWN_ACTIONS else "unknown"
    raw_payload = step.payload if isinstance(step.payload, dict) else {}
    safe_payload: dict[str, Any] = {}

    drug = raw_payload.get("drug")
    if isinstance(drug, str) and drug.strip() and drug_ok(drug):
        safe_payload["drug"] = drug.strip()

    section = raw_payload.get("section")
    if isinstance(section, str) and section.strip() and section_ok(section):
        safe_payload["section"] = section.strip()

    kind = raw_payload.get("kind")
    if isinstance(kind, str) and kind in _KNOWN_KINDS:
        safe_payload["kind"] = kind

    reason = raw_payload.get("reason")
    if isinstance(reason, str) and reason in _KNOWN_REFUSE_REASONS:
        safe_payload["reason"] = reason

    raw_cited = raw_payload.get("cited_ids")
    if isinstance(raw_cited, list):
        safe_cited = [
            cid
            for cid in raw_cited
            if isinstance(cid, str)
            and (
                (toolkit is not None and toolkit.get_chunk(cid) is not None)
                or cid in seen_chunk_ids
            )
        ]
        if safe_cited:
            safe_payload["cited_ids"] = safe_cited

    raw_obs = step.observation if isinstance(step.observation, dict) else {}
    safe_obs: dict[str, Any] = {}
    if raw_obs.get("status") == "terminal":
        safe_obs["status"] = "terminal"
    if "is_empty" in raw_obs:
        safe_obs["is_empty"] = bool(raw_obs["is_empty"])
    if isinstance(raw_obs.get("empty_search_count"), int):
        safe_obs["empty_search_count"] = raw_obs["empty_search_count"]
    if "error" in raw_obs:
        safe_obs["had_error"] = True

    results = raw_obs.get("results")
    if isinstance(results, list):
        chunk_ids: list[str] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            cid = item.get("chunk_id")
            if isinstance(cid, str) and (
                toolkit is None or toolkit.get_chunk(cid) is not None
            ):
                chunk_ids.append(cid)
                seen_chunk_ids.add(cid)
        if chunk_ids:
            safe_obs["chunk_ids"] = chunk_ids
        safe_obs["result_count"] = len(results)

    return {
        "step": step.step,
        "action": safe_action,
        "payload": safe_payload,
        "observation": safe_obs,
        "tokens_used": step.tokens_used,
    }


def _serialize_verification(
    attempts: Sequence[VerificationAttempt],
    *,
    verify_enabled: bool,
    redact_free_text: bool,
) -> dict[str, Any]:
    serialized_attempts: list[dict[str, Any]] = []
    for att in attempts:
        verdicts_out: list[dict[str, Any]] = []
        for v in att.result.verdicts:
            item: dict[str, Any] = {"supported": v.supported}
            if not redact_free_text:
                item["reason"] = v.reason
            verdicts_out.append(item)
        serialized_attempts.append(
            {
                "attempt": att.attempt,
                "is_retry": att.is_retry,
                "decision": att.result.decision,
                "reason": att.result.reason,
                "tokens_used": att.tokens_used,
                "verdicts": verdicts_out,
            }
        )
    final_decision = attempts[-1].result.decision if attempts else None
    return {
        "enabled": verify_enabled,
        "decision": final_decision,
        "attempts": serialized_attempts,
    }


def build_trace_record(
    question: str,
    result: AgentResult,
    *,
    model: str,
    trace_store_text: bool = False,
    toolkit: LabelToolkit | None = None,
    known_drugs: Iterable[str] | None = None,
    known_sections: Iterable[str] | None = None,
    verification_attempts: Sequence[VerificationAttempt] = (),
    judge_tokens: int = 0,
    verify_enabled: bool = True,
    timestamp: str | None = None,
    duration_seconds: float | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable trace record respecting trace_store_text and medical_advice rules."""
    ts = timestamp or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    redact_free_text = (not trace_store_text) or (
        result.stop_reason == "medical_advice"
    )

    if redact_free_text:
        if toolkit is not None:
            drug_ok = toolkit.has_drug
            section_ok = toolkit.has_section
        else:
            norm_drugs = {
                " ".join(d.strip().split()).casefold() for d in (known_drugs or ())
            }
            norm_secs = {s.strip().lower() for s in (known_sections or ())}

            def drug_ok(d: str) -> bool:
                return " ".join(d.strip().split()).casefold() in norm_drugs

            def section_ok(s: str) -> bool:
                return s.strip().lower() in norm_secs

        seen_chunk_ids: set[str] = set()
        steps_out = [
            _redact_step(
                step,
                drug_ok=drug_ok,
                section_ok=section_ok,
                seen_chunk_ids=seen_chunk_ids,
                toolkit=toolkit,
            )
            for step in result.steps
        ]
        stored_question: str | None = None
    else:
        steps_out = [asdict(step) for step in result.steps]
        stored_question = question.strip()

    payload: dict[str, Any] = {
        "question": stored_question,
        "steps": steps_out,
        "outcome": result.outcome,
        "stop_reason": result.stop_reason,
        "cited_ids": list(result.cited_ids),
        "tokens": result.total_tokens,
        "judge_tokens": judge_tokens,
        "verification": _serialize_verification(
            verification_attempts,
            verify_enabled=verify_enabled,
            redact_free_text=redact_free_text,
        ),
        "model": model,
        "time": ts,
    }
    if duration_seconds is not None:
        payload["duration_seconds"] = round(duration_seconds, 3)
    return payload


def save_agent_trace(
    question: str,
    result: AgentResult,
    *,
    traces_dir: Path,
    model: str,
    trace_store_text: bool = False,
    toolkit: LabelToolkit | None = None,
    known_drugs: Iterable[str] | None = None,
    known_sections: Iterable[str] | None = None,
    verification_attempts: Sequence[VerificationAttempt] = (),
    judge_tokens: int = 0,
    verify_enabled: bool = True,
    timestamp: str | None = None,
    duration_seconds: float | None = None,
) -> Path:
    """Write one agent run trace as JSON inside traces_dir."""
    now = datetime.now(UTC)
    ts = timestamp or now.isoformat().replace("+00:00", "Z")
    record = build_trace_record(
        question,
        result,
        model=model,
        trace_store_text=trace_store_text,
        toolkit=toolkit,
        known_drugs=known_drugs,
        known_sections=known_sections,
        verification_attempts=verification_attempts,
        judge_tokens=judge_tokens,
        verify_enabled=verify_enabled,
        timestamp=ts,
        duration_seconds=duration_seconds,
    )
    traces_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    path = traces_dir / f"{stamp}_{uuid.uuid4().hex[:8]}.json"
    path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the LabelLens tool-using agent on a question."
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
        default=DEFAULT_AGENT_CONFIG_PATH,
        help="Path to agent YAML configuration file.",
    )
    parser.add_argument(
        "--show-passages",
        action="store_true",
        help="Print retrieved passage text under Sources.",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip claim verification via the verifier judge.",
    )
    args = parser.parse_args(argv)

    question = (args.question_flag or args.question_pos or "").strip()
    if not question:
        print("Error: provide a question (positional or --question).", file=sys.stderr)
        return 1

    agent_cfg = load_agent_config(args.config)
    llm_cfg = load_llm_config(Path(agent_cfg.llm_config_path))
    llm_client = LLMClient(llm_cfg)
    tools_cfg_path = Path(agent_cfg.tools_config_path)
    toolkit = LabelToolkit.from_config(tools_cfg_path)
    tools = build_agent_tools(config_path=tools_cfg_path, toolkit=toolkit)

    verify_enabled = not args.no_verify
    hook = None
    if verify_enabled:
        verify_cfg = load_verify_config(Path(agent_cfg.verify_config_path))
        hook = build_verified_check_hook(
            question=question,
            verify_config=verify_cfg,
            llm_client=llm_client,
            lookup_passage=make_toolkit_passage_lookup(toolkit),
            format_checker=check_answer,
        )

    started = time.perf_counter()
    raw_result = run_agent(
        question,
        choose_action=make_choose_action(agent_cfg, llm_client),
        tools=tools,
        limits=agent_cfg.limits,
        check_answer=hook if hook is not None else check_answer,
    )
    elapsed = time.perf_counter() - started

    if hook is not None:
        result, removed_count = apply_verification(raw_result, hook.final_result)
        attempts = hook.attempts
        judge_tokens = hook.judge_tokens
        verification_decision = (
            hook.final_result.decision if hook.final_result else None
        )
    else:
        result = raw_result
        removed_count = 0
        attempts = []
        judge_tokens = 0
        verification_decision = None

    trace_path = save_agent_trace(
        question,
        result,
        traces_dir=Path(agent_cfg.traces_dir),
        model=llm_cfg.model,
        trace_store_text=agent_cfg.trace_store_text,
        toolkit=toolkit,
        verification_attempts=attempts,
        judge_tokens=judge_tokens,
        verify_enabled=verify_enabled,
        duration_seconds=elapsed,
    )
    print(
        format_agent_output(
            question,
            result,
            config=agent_cfg,
            toolkit=toolkit,
            show_passages=args.show_passages,
            removed_claims_count=removed_count,
            judge_tokens=judge_tokens,
            verification_decision=verification_decision,
        )
    )
    print(f"[trace={trace_path}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
