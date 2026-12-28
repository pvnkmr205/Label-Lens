from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from labellens.agent.loop import AgentLimits, AgentTools, ToolResult
from labellens.tools.labels import (
    DEFAULT_TOOLS_CONFIG_PATH,
    LabelToolkit,
    ListDrugsResult,
    SearchLabelsResult,
    SectionResult,
    get_section,
    list_drugs,
    search_labels,
)

DEFAULT_AGENT_CONFIG_PATH = Path("configs/agent.yaml")


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_positive_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Expected integer >= 1 for '{key}' in {context}")
    return value


def load_agent_limits(path: Path = DEFAULT_AGENT_CONFIG_PATH) -> AgentLimits:
    """Load agent loop limits from configs/agent.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("agent"), "agent")

    return AgentLimits(
        max_lookups=_require_positive_int(cfg, "max_lookups", "agent"),
        max_empty_searches=_require_positive_int(cfg, "max_empty_searches", "agent"),
        max_tokens=_require_positive_int(cfg, "max_tokens", "agent"),
    )


def adapt_list_drugs_result(result: ListDrugsResult) -> ToolResult:
    """Convert a ListDrugsResult into ToolResult with chunk_id key on each item."""
    items = [{**entry.model_dump(), "chunk_id": None} for entry in result.drugs]
    return ToolResult(items=items, reason=result.reason)


def adapt_search_labels_result(result: SearchLabelsResult) -> ToolResult:
    """Convert a SearchLabelsResult into ToolResult with dict items containing chunk_id."""
    items = [hit.model_dump() for hit in result.hits]
    return ToolResult(items=items, reason=result.reason)


def adapt_section_result(result: SectionResult) -> ToolResult:
    """Convert a SectionResult into ToolResult with dict items containing chunk_id."""
    items = [chunk.model_dump() for chunk in result.chunks]
    return ToolResult(items=items, reason=result.reason)


def build_agent_tools(
    config_path: Path = DEFAULT_TOOLS_CONFIG_PATH,
    *,
    toolkit: LabelToolkit | None = None,
) -> AgentTools:
    """Wire real label tools into AgentTools adapters for run_agent()."""

    def _search_labels(query: str, drug: str | None = None) -> ToolResult:
        res = search_labels(query, drug=drug, config_path=config_path, toolkit=toolkit)
        return adapt_search_labels_result(res)

    def _get_section(drug: str, section: str) -> ToolResult:
        res = get_section(drug, section, config_path=config_path, toolkit=toolkit)
        return adapt_section_result(res)

    def _list_drugs() -> ToolResult:
        res = list_drugs(config_path=config_path, toolkit=toolkit)
        return adapt_list_drugs_result(res)

    return AgentTools(
        search_labels=_search_labels,
        get_section=_get_section,
        list_drugs=_list_drugs,
    )
