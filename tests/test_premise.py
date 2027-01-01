from labellens.agent.premise import build_correction

CHECK = {"status": "contradicted", "correction": "Use is limited.", "chunk_id": "a"}


def test_contradiction_gives_cited_sentence():
    assert build_correction(CHECK, {"a"}) == "Use is limited [a]."


def test_no_correction_unless_contradicted():
    for status in ("supported", "not_found", "none", None):
        assert build_correction({**CHECK, "status": status}, {"a"}) is None


def test_unretrieved_or_missing_passage_is_rejected():
    assert build_correction(CHECK, {"b"}) is None
    assert build_correction({**CHECK, "chunk_id": None}, {"a"}) is None


def test_empty_correction_is_rejected():
    assert build_correction({**CHECK, "correction": "  "}, {"a"}) is None
    assert build_correction({}, {"a"}) is None
