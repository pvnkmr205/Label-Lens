from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from labellens.agent.loop import (
    ADVICE_REFUSAL,
    ERROR,
    REFUSAL,
    AgentLimits,
    AgentStep,
    AgentTools,
    ToolResult,
    run_agent,
)
from labellens.tools import load_agent_limits


class _FakeTools:
    def __init__(self) -> None:
        self.search_calls: list[tuple[str, str | None]] = []
        self.section_calls: list[tuple[str, str]] = []
        self.list_calls: int = 0
        self.search_results: dict[tuple[str, str | None], ToolResult] = {}
        self.section_results: dict[tuple[str, str], ToolResult] = {}
        self.list_result = ToolResult(
            items=[
                {
                    "generic_name": "METFORMIN",
                    "brand_name": "Metformin",
                    "chunk_id": None,
                }
            ]
        )

    def as_agent_tools(self) -> AgentTools:
        return AgentTools(
            search_labels=self._search,
            get_section=self._section,
            list_drugs=self._list,
        )

    def _search(self, query: str, drug: str | None = None) -> ToolResult:
        self.search_calls.append((query, drug))
        return self.search_results.get(
            (query, drug), ToolResult(items=(), reason="no match")
        )

    def _section(self, drug: str, section: str) -> ToolResult:
        self.section_calls.append((drug, section))
        return self.section_results.get(
            (drug, section), ToolResult(items=(), reason="missing section")
        )

    def _list(self) -> ToolResult:
        self.list_calls += 1
        return self.list_result


def _scripted_chooser(turns: Sequence[Any]):
    it = iter(turns)

    def _choose(question: str, steps: Sequence[AgentStep]) -> Any:
        return next(it)

    return _choose


def test_answer_after_six_lookups():
    fake = _FakeTools()
    for i in range(1, 7):
        fake.search_results[(f"q{i}", None)] = ToolResult(
            items=[{"chunk_id": f"c{i}", "text": f"fact {i}"}]
        )
    turns = [{"action": "search_labels", "query": f"q{i}"} for i in range(1, 7)] + [
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Synthesized answer [c1][c6].",
            "cited_ids": ["c1", "c6", "c1"],
        }
    ]
    limits = load_agent_limits(Path("configs/agent.yaml"))
    res = run_agent(
        "Question?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
        limits=limits,
    )
    assert res.outcome == "answer"
    assert res.stop_reason == "answered"
    assert res.cited_ids == ["c1", "c6"]
    assert len(res.steps) == 7
    assert len(fake.search_calls) == 6


def test_seventh_lookup_refused_without_calling_tool():
    fake = _FakeTools()
    for i in range(1, 8):
        fake.search_results[(f"q{i}", None)] = ToolResult(
            items=[{"chunk_id": f"c{i}", "text": f"fact {i}"}]
        )
    turns = [{"action": "search_labels", "query": f"q{i}"} for i in range(1, 8)]
    res = run_agent(
        "Question?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
        limits=AgentLimits(max_lookups=6, max_empty_searches=2, max_tokens=16_000),
    )
    assert res.outcome == "refuse"
    assert res.answer == REFUSAL
    assert res.stop_reason == "lookup_limit"
    assert len(fake.search_calls) == 6
    assert res.steps[-1].observation == {"error": "lookup limit reached"}


def test_two_empty_searches_refuse_before_next_turn():
    fake = _FakeTools()
    turns = [
        {"action": "search_labels", "query": "missing1"},
        {"action": "search_labels", "query": "missing2"},
        {"action": "search_labels", "query": "should_not_run"},
    ]
    res = run_agent(
        "Unknown?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
        limits=AgentLimits(max_lookups=6, max_empty_searches=2, max_tokens=16_000),
    )
    assert res.outcome == "refuse"
    assert res.answer == REFUSAL
    assert res.stop_reason == "empty_search_limit"
    assert len(fake.search_calls) == 2


def test_uncited_and_unseen_citations_rejected_then_valid_accepted():
    fake = _FakeTools()
    fake.search_results[("lactic acidosis", "Metformin")] = ToolResult(
        items=[{"chunk_id": "met:bw:0", "text": "Lactic acidosis warning."}]
    )
    turns = [
        {"action": "search_labels", "query": "lactic acidosis", "drug": "Metformin"},
        # Uncited (empty cited_ids) -> rejected
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Uncited claim.",
            "cited_ids": [],
        },
        # Unseen citation -> rejected
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Bad citation.",
            "cited_ids": ["never:seen:99"],
        },
        # Valid citation -> accepted
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Metformin warns about lactic acidosis.",
            "cited_ids": ["met:bw:0"],
        },
    ]
    res = run_agent(
        "Does metformin warn about lactic acidosis?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
    )
    assert res.outcome == "answer"
    assert res.cited_ids == ["met:bw:0"]
    assert res.steps[1].observation == {"error": "'cited_ids' must be a non-empty list"}
    assert "cannot cite unretrieved chunk IDs" in res.steps[2].observation["error"]


def test_bad_json_or_non_dict_recorded_and_counts_toward_lookup_limit():
    fake = _FakeTools()
    fake.search_results[("ok", None)] = ToolResult(
        items=[{"chunk_id": "c1", "text": "ok"}]
    )
    turns = [
        '{"action": "search_labels", broken json',
        {"not_action": "missing"},
        {"action": "search_labels", "query": "ok"},
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Recovered.",
            "cited_ids": ["c1"],
        },
    ]
    res = run_agent(
        "Question?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
    )
    assert res.outcome == "answer"
    assert res.steps[0].action == "invalid"
    assert "expected action dict" in res.steps[0].observation["error"]
    assert res.steps[1].action == "invalid"
    assert "missing or invalid 'action'" in res.steps[1].observation["error"]


def test_get_section_returns_chunks_and_supports_citation():
    fake = _FakeTools()
    fake.section_results[("Januvia", "dosage_and_administration")] = ToolResult(
        items=[
            {"chunk_id": "jan:da:0", "text": "100 mg once daily."},
            {"chunk_id": "jan:da:1", "text": "50 mg in moderate renal impairment."},
        ]
    )
    turns = [
        {
            "action": "get_section",
            "drug": "Januvia",
            "section": "dosage_and_administration",
        },
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Usual dose is 100 mg daily; 50 mg for moderate renal impairment.",
            "cited_ids": ["jan:da:0", "jan:da:1"],
        },
    ]
    res = run_agent("Januvia dose?", _scripted_chooser(turns), fake.as_agent_tools())
    assert res.outcome == "answer"
    assert fake.section_calls == [("Januvia", "dosage_and_administration")]
    assert res.cited_ids == ["jan:da:0", "jan:da:1"]


def test_clarification_returns_clarification_outcome():
    fake = _FakeTools()
    turns = [
        {
            "action": "ask_clarification",
            "question": "Which diabetes medication are you asking about?",
        }
    ]
    res = run_agent(
        "What is the dose?", _scripted_chooser(turns), fake.as_agent_tools()
    )
    assert res.outcome == "clarification"
    assert res.answer == "Which diabetes medication are you asking about?"
    assert res.stop_reason == "clarification"
    assert res.cited_ids == []


def test_medical_advice_refusal_returns_advice_refusal():
    fake = _FakeTools()
    turns = [
        {
            "action": "final_answer",
            "kind": "refuse",
            "reason": "medical_advice",
        }
    ]
    res = run_agent(
        "I feel sick, should I stop metformin?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
    )
    assert res.outcome == "refuse"
    assert res.answer == ADVICE_REFUSAL
    assert res.stop_reason == "medical_advice"


def test_token_budget_stops_before_next_model_call():
    fake = _FakeTools()
    fake.search_results[("q1", None)] = ToolResult(
        items=[{"chunk_id": "c1", "text": "fact 1"}]
    )
    fake.search_results[("q2", None)] = ToolResult(
        items=[{"chunk_id": "c2", "text": "fact 2"}]
    )
    turns = [
        ({"action": "search_labels", "query": "q1"}, 600),
        ({"action": "search_labels", "query": "q2"}, 500),
        (
            {
                "action": "final_answer",
                "kind": "answer",
                "answer": "Too late",
                "cited_ids": ["c1"],
            },
            100,
        ),
    ]
    res = run_agent(
        "Question?",
        _scripted_chooser(turns),
        fake.as_agent_tools(),
        limits=AgentLimits(max_lookups=6, max_empty_searches=2, max_tokens=1000),
    )
    assert res.outcome == "refuse"
    assert res.answer == REFUSAL
    assert res.stop_reason == "token_budget"
    assert res.total_tokens == 1100
    assert len(res.steps) == 2


def test_failing_model_call_records_model_error_and_stops():
    fake = _FakeTools()

    def _boom(question: str, steps: Sequence[AgentStep]):
        raise RuntimeError("API unreachable with secret details")

    res = run_agent("Metformin warning?", _boom, fake.as_agent_tools())
    assert res.outcome == "refuse"
    assert res.answer == ERROR
    assert res.stop_reason == "model_error"
    assert res.total_tokens == 0
    assert len(res.steps) == 1
    assert res.steps[0].action == "model_error"
    assert res.steps[0].payload == {}
    assert res.steps[0].observation == {"error": "RuntimeError"}


def test_failing_tool_call_records_tool_error_and_stops():
    def _failing_search(query: str, drug: str | None = None) -> ToolResult:
        raise ValueError("index corrupted")

    tools = AgentTools(
        search_labels=_failing_search,
        get_section=lambda d, s: ToolResult(),
        list_drugs=lambda: ToolResult(),
    )
    turns = [
        {"action": "search_labels", "query": "lactic acidosis", "drug": "metformin"}
    ]
    res = run_agent("Metformin?", _scripted_chooser(turns), tools)
    assert res.outcome == "refuse"
    assert res.answer == ERROR
    assert res.stop_reason == "tool_error"
    assert len(res.steps) == 1
    assert res.steps[0].action == "search_labels"
    assert res.steps[0].observation == {"error": "ValueError"}


def test_non_string_drug_rejected_without_calling_tool():
    fake = _FakeTools()
    fake.search_results[("dose", "metformin")] = ToolResult(
        items=[{"chunk_id": "c1", "text": "Start 500 mg."}]
    )
    turns = [
        {"action": "search_labels", "query": "dose", "drug": ["metformin"]},
        {"action": "search_labels", "query": "dose", "drug": "metformin"},
        {
            "action": "final_answer",
            "kind": "answer",
            "answer": "Start 500 mg [c1].",
            "cited_ids": ["c1"],
        },
    ]
    res = run_agent("Metformin dose?", _scripted_chooser(turns), fake.as_agent_tools())
    assert res.outcome == "answer"
    assert res.steps[0].observation == {"error": "'drug' must be a string or null"}
    assert fake.search_calls == [("dose", "metformin")]
