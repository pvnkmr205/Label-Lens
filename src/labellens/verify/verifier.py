from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

Decision = Literal["accept", "retry", "abstain"]


@dataclass(frozen=True)
class CitedPassage:
    chunk_id: str
    drug: str
    text: str


@dataclass(frozen=True)
class Claim:
    text: str
    passages: Sequence[CitedPassage] = ()


@dataclass(frozen=True)
class ClaimVerdict:
    supported: bool
    reason: str = ""


@dataclass(frozen=True)
class VerificationResult:
    decision: Decision
    kept_sentences: list[str] = field(default_factory=list)
    verdicts: list[ClaimVerdict] = field(default_factory=list)
    reason: str = ""


# Takes (question, all claims); returns one ClaimVerdict per claim in order.
Judge = Callable[[str, Sequence[Claim]], Sequence[ClaimVerdict]]


def verify_answer(
    question: str,
    claims: Sequence[Claim],
    judge: Judge,
    is_retry: bool = False,
) -> VerificationResult:
    """Verify all claims in one judge call and decide whether to accept, retry, or abstain."""
    if not claims:
        return VerificationResult(decision="abstain", reason="no_claims")

    try:
        verdicts = list(judge(question, claims))
    except Exception as exc:  # noqa: BLE001
        return VerificationResult(
            decision="abstain",
            reason=f"judge_error: {type(exc).__name__}",
        )

    if len(verdicts) != len(claims):
        return VerificationResult(
            decision="abstain",
            verdicts=verdicts,
            reason=(
                f"verdict_count_mismatch: expected {len(claims)}, got {len(verdicts)}"
            ),
        )

    if not all(
        isinstance(v, ClaimVerdict) and isinstance(v.supported, bool) for v in verdicts
    ):
        return VerificationResult(decision="abstain", reason="invalid_verdict")

    # A claim with no passage can never be supported, whatever the judge says.
    verdicts = [
        verdict if claim.passages else ClaimVerdict(False, "no cited passage")
        for claim, verdict in zip(claims, verdicts, strict=True)
    ]

    kept = [
        claim.text
        for claim, verdict in zip(claims, verdicts, strict=True)
        if verdict.supported
    ]
    unsupported = len(claims) - len(kept)

    if unsupported == 0:
        return VerificationResult(
            decision="accept",
            kept_sentences=kept,
            verdicts=verdicts,
            reason="all_supported",
        )

    if unsupported * 2 <= len(claims):
        return VerificationResult(
            decision="accept",
            kept_sentences=kept,
            verdicts=verdicts,
            reason="partial_supported",
        )

    if is_retry:
        return VerificationResult(
            decision="abstain",
            verdicts=verdicts,
            reason="majority_unsupported_on_retry",
        )

    return VerificationResult(
        decision="retry",
        verdicts=verdicts,
        reason="majority_unsupported",
    )
