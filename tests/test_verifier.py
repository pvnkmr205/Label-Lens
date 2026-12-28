from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from labellens.verify.verifier import (
    CitedPassage,
    Claim,
    ClaimVerdict,
    VerificationResult,
    verify_answer,
)


def _claim(text: str, cid: str | None = "c1", drug: str = "METFORMIN") -> Claim:
    passages = (
        (CitedPassage(chunk_id=cid, drug=drug, text="Label evidence."),)
        if cid is not None
        else ()
    )
    return Claim(text=text, passages=passages)


def test_verify_empty_claims_abstains_without_calling_judge():
    called = False

    def _judge(question: str, claims: Sequence[Claim]) -> Sequence[ClaimVerdict]:
        nonlocal called
        called = True
        return []

    res = verify_answer("Question?", [], _judge)
    assert res == VerificationResult(decision="abstain", reason="no_claims")
    assert called is False


def test_verify_all_supported_accepts_and_keeps_all():
    seen: list[tuple[str, int]] = []

    def _judge(question: str, claims: Sequence[Claim]) -> Sequence[ClaimVerdict]:
        seen.append((question, len(claims)))
        return [ClaimVerdict(supported=True) for _ in claims]

    claims = [_claim("Fact 1 [c1].", "c1"), _claim("Fact 2 [c2].", "c2")]
    res = verify_answer("Q?", claims, _judge)
    assert seen == [("Q?", 2)]
    assert res.decision == "accept"
    assert res.reason == "all_supported"
    assert res.kept_sentences == ["Fact 1 [c1].", "Fact 2 [c2]."]


def test_verify_half_or_minority_unsupported_accepts_partial():
    def _judge_half(question: str, claims: Sequence[Claim]) -> Sequence[ClaimVerdict]:
        return [
            ClaimVerdict(supported=True),
            ClaimVerdict(supported=False, reason="not stated"),
        ]

    res = verify_answer(
        "Q?", [_claim("A [c1].", "c1"), _claim("B [c2].", "c2")], _judge_half
    )
    assert res.decision == "accept"
    assert res.reason == "partial_supported"
    assert res.kept_sentences == ["A [c1]."]
    assert res.verdicts[1].reason == "not stated"


def test_verify_majority_unsupported_retries_then_abstains_on_retry():
    def _judge(question: str, claims: Sequence[Claim]) -> Sequence[ClaimVerdict]:
        return [
            ClaimVerdict(supported=True),
            ClaimVerdict(supported=False, reason="bad dose"),
            ClaimVerdict(supported=False, reason="wrong drug"),
        ]

    claims = [_claim("A [c1].", "c1"), _claim("B [c2].", "c2"), _claim("C [c3].", "c3")]
    first = verify_answer("Q?", claims, _judge, is_retry=False)
    assert first.decision == "retry"
    assert first.reason == "majority_unsupported"
    assert first.kept_sentences == []

    second = verify_answer("Q?", claims, _judge, is_retry=True)
    assert second.decision == "abstain"
    assert second.reason == "majority_unsupported_on_retry"
    assert second.kept_sentences == []


def test_verify_empty_passages_claim_cannot_be_supported():
    def _judge(question: str, claims: Sequence[Claim]) -> Sequence[ClaimVerdict]:
        return [ClaimVerdict(supported=True), ClaimVerdict(supported=True)]

    claims = [_claim("A [c1].", "c1"), _claim("B without passage.", None)]
    res = verify_answer("Q?", claims, _judge)
    assert res.verdicts[1] == ClaimVerdict(supported=False, reason="no cited passage")
    assert res.decision == "accept"
    assert res.kept_sentences == ["A [c1]."]

    # Single claim with no passage -> majority unsupported -> retry/abstain
    res_single = verify_answer(
        "Q?", [_claim("Only claim.", None)], lambda q, c: [ClaimVerdict(True)]
    )
    assert res_single.decision == "retry"


def test_verify_judge_exception_mismatched_count_and_invalid_verdicts_abstain():
    claims = [_claim("A [c1].", "c1"), _claim("B [c2].", "c2")]

    def _boom(q: str, c: Sequence[Claim]) -> Sequence[ClaimVerdict]:
        raise RuntimeError("timeout")

    res_err = verify_answer("Q?", claims, _boom)
    assert res_err.decision == "abstain"
    assert res_err.reason == "judge_error: RuntimeError"

    res_short = verify_answer("Q?", claims, lambda q, c: [ClaimVerdict(True)])
    assert res_short.decision == "abstain"
    assert "verdict_count_mismatch" in res_short.reason

    @dataclass
    class _FakeVerdict:
        supported: Any = "yes"

    res_bad_type = verify_answer(
        "Q?",
        claims,
        lambda q, c: [_FakeVerdict(), _FakeVerdict()],  # type: ignore[list-item]
    )
    assert res_bad_type.decision == "abstain"
    assert res_bad_type.reason == "invalid_verdict"

    # Python bool subclass guard: int 1 is not bool
    res_int_bool = verify_answer(
        "Q?",
        [_claim("A [c1].", "c1")],
        lambda q, c: [ClaimVerdict(supported=1)],  # type: ignore[arg-type]
    )
    assert res_int_bool.decision == "abstain"
    assert res_int_bool.reason == "invalid_verdict"
