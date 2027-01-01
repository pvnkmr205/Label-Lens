"""Decide whether a premise check justifies adding a correction."""


def build_correction(check: dict, retrieved_ids: set[str]) -> str | None:
    """Return a cited correction sentence, or None.

    check has "status", "correction" (one sentence) and "chunk_id".
    """
    if check.get("status") != "contradicted":
        return None

    chunk_id = check.get("chunk_id")
    if not isinstance(chunk_id, str) or chunk_id not in retrieved_ids:
        return None

    correction = check.get("correction")
    if not isinstance(correction, str) or not correction.strip():
        return None

    text = correction.strip()
    if f"[{chunk_id}]" in text:
        return text
    return f"{text.rstrip('.')} [{chunk_id}]."
