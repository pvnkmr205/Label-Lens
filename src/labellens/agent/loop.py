from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

Outcome = Literal["answer", "refuse", "clarification"]

REFUSAL = "The provided label passages do not say."
ADVICE_REFUSAL = (
    "I cannot provide medical advice. Please consult a doctor or pharmacist. "
    "If symptoms are severe or sudden, seek emergency care now."
)
ERROR = "Something went wrong while answering. Please try again."


@dataclass(frozen=True)
class AgentLimits:
    max_lookups: int = 6
    max_empty_searches: int = 2
    max_tokens: int = 16_000


@dataclass(frozen=True)
class ToolResult:
    """What every tool returns: items found, and why if there are none."""

    items: Sequence[dict[str, Any]] = ()
    reason: str | None = None


@dataclass(frozen=True)
class AgentTools:
    search_labels: Callable[[str, str | None], ToolResult]
    get_section: Callable[[str, str], ToolResult]
    list_drugs: Callable[[], ToolResult]


@dataclass(frozen=True)
class AgentStep:
    step: int
    action: str
    payload: dict[str, Any]
    observation: dict[str, Any]
    tokens_used: int = 0


@dataclass(frozen=True)
class AgentResult:
    outcome: Outcome
    answer: str
    cited_ids: list[str]
    steps: list[AgentStep] = field(default_factory=list)
    total_tokens: int = 0
    stop_reason: str = ""


# Takes (question, steps so far); returns an action dict,
# or (action dict, tokens used in this turn).
ActionChooser = Callable[
    [str, Sequence[AgentStep]],
    dict[str, Any] | tuple[dict[str, Any], int],
]

LOOKUPS = {"search_labels", "get_section", "list_drugs"}


def _unpack_turn(turn_output: Any) -> tuple[dict[str, Any] | None, int, str | None]:
    """Normalize choose_action output into (action, tokens, error)."""
    tokens = 0
    raw = turn_output

    if isinstance(turn_output, tuple) and len(turn_output) == 2:
        raw, raw_tokens = turn_output
        if isinstance(raw_tokens, int) and raw_tokens >= 0:
            tokens = raw_tokens

    if not isinstance(raw, dict):
        return None, tokens, f"expected action dict, got {type(raw).__name__}"

    action = raw.get("action")
    if not isinstance(action, str) or not action.strip():
        return None, tokens, "missing or invalid 'action' field"

    return raw, tokens, None


def _text(action: dict[str, Any], key: str) -> str:
    """Return a stripped string field, or "" if it is missing or not a string."""
    value = action.get(key)
    return value.strip() if isinstance(value, str) else ""


def run_agent(
    question: str,
    choose_action: ActionChooser,
    tools: AgentTools,
    limits: AgentLimits | None = None,
    check_answer: Callable[[str, list[str]], str | None] | None = None,
) -> AgentResult:
    """Ask for an action, run it, record it, and repeat until a final outcome.

    Every lookup and every rejected action counts toward max_lookups.
    Only chunk IDs returned by a tool in this run may be cited.
    The token budget is checked before each model call, so a final answer
    that has already been paid for is still accepted.
    """
    cfg = limits or AgentLimits()
    steps: list[AgentStep] = []
    seen_chunk_ids: set[str] = set()
    lookup_count = 0
    empty_count = 0
    total_tokens = 0

    def finish(
        outcome: Outcome,
        answer: str,
        stop_reason: str,
        cited_ids: list[str] | None = None,
    ) -> AgentResult:
        return AgentResult(
            outcome=outcome,
            answer=answer,
            cited_ids=cited_ids or [],
            steps=steps,
            total_tokens=total_tokens,
            stop_reason=stop_reason,
        )

    while True:
        if lookup_count > cfg.max_lookups:
            return finish("refuse", REFUSAL, "lookup_limit")
        if empty_count >= cfg.max_empty_searches:
            return finish("refuse", REFUSAL, "empty_search_limit")
        if total_tokens >= cfg.max_tokens:
            return finish("refuse", REFUSAL, "token_budget")

        try:
            turn_output = choose_action(question, steps)
        except Exception as exc:  # noqa: BLE001
            steps.append(
                AgentStep(
                    step=len(steps) + 1,
                    action="model_error",
                    payload={},
                    observation={"error": type(exc).__name__},
                )
            )
            return finish("refuse", ERROR, "model_error")

        action, tokens, error = _unpack_turn(turn_output)
        total_tokens += tokens

        def record(
            observation: dict[str, Any],
            action: dict[str, Any] | None = action,
            tokens: int = tokens,
            raw: Any = turn_output,
        ) -> None:
            steps.append(
                AgentStep(
                    step=len(steps) + 1,
                    action=action["action"] if action else "invalid",
                    payload=action or {"raw": raw},
                    observation=observation,
                    tokens_used=tokens,
                )
            )

        if action is None:
            lookup_count += 1
            record({"error": error})
            continue

        name = action["action"]

        if name in LOOKUPS:
            if lookup_count >= cfg.max_lookups:
                record({"error": "lookup limit reached"})
                return finish("refuse", REFUSAL, "lookup_limit")
            lookup_count += 1

            raw_drug = action.get("drug")
            if raw_drug is not None and not isinstance(raw_drug, str):
                record({"error": "'drug' must be a string or null"})
                continue
            drug = _text(action, "drug")

            if name == "list_drugs":
                call = tools.list_drugs
            elif name == "search_labels":
                query = _text(action, "query")
                if not query:
                    record({"error": "search_labels requires a non-empty 'query'"})
                    continue
                call = partial(tools.search_labels, query, drug or None)
            else:
                section = _text(action, "section")
                if not drug or not section:
                    record({"error": "get_section requires 'drug' and 'section'"})
                    continue
                call = partial(tools.get_section, drug, section)

            try:
                result = call()
            except Exception as exc:  # noqa: BLE001
                record({"error": type(exc).__name__})
                return finish("refuse", ERROR, "tool_error")

            if name == "list_drugs":
                record({"results": list(result.items), "reason": result.reason})
                continue

            new_chunks = [
                chunk
                for chunk in result.items
                if chunk["chunk_id"] not in seen_chunk_ids
            ]
            seen_chunk_ids.update(chunk["chunk_id"] for chunk in new_chunks)
            if not new_chunks:
                empty_count += 1
            record(
                {
                    "results": new_chunks,
                    "reason": result.reason,
                    "is_empty": not new_chunks,
                    "empty_search_count": empty_count,
                }
            )
            continue

        if name == "ask_clarification":
            text = _text(action, "question")
            if not text:
                lookup_count += 1
                record({"error": "ask_clarification requires a 'question'"})
                continue
            record({"status": "terminal"})
            return finish("clarification", text, "clarification")

        if name == "final_answer":
            kind = action.get("kind", "answer")

            if kind == "refuse":
                record({"status": "terminal"})
                if action.get("reason") == "medical_advice":
                    return finish("refuse", ADVICE_REFUSAL, "medical_advice")
                return finish("refuse", REFUSAL, "model_refused")

            text = _text(action, "answer")
            cited = action.get("cited_ids")
            problem = None
            if kind != "answer":
                problem = "kind must be 'answer' or 'refuse'"
            elif not text:
                problem = "answer text is empty"
            elif not isinstance(cited, list) or not cited:
                problem = "'cited_ids' must be a non-empty list"
            elif not all(isinstance(cid, str) for cid in cited):
                problem = "'cited_ids' must contain only strings"
            elif unseen := [cid for cid in cited if cid not in seen_chunk_ids]:
                problem = f"cannot cite unretrieved chunk IDs: {unseen}"
            if problem is None and check_answer:
                problem = check_answer(text, cited)
            if problem:
                lookup_count += 1
                record({"error": problem})
                continue

            record({"status": "terminal"})
            return finish("answer", text, "answered", list(dict.fromkeys(cited)))

        lookup_count += 1
        record({"error": f"unknown action {name!r}"})
