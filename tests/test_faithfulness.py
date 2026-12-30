from labellens.eval.faithfulness import score_faithfulness


def row(status: str, supported: list, variant: str = "E") -> dict:
    claims = [{"supported": value} for value in supported]
    return {"variant": variant, "status": status, "claims": claims}


def test_share_of_supported_claims():
    rows = [row("ok", [True, True, False]), row("ok", [True])]
    assert score_faithfulness(rows)["E"] == {
        "answers": 2,
        "errors": 0,
        "claims": 4,
        "supported": 3,
        "faithfulness": 0.75,
    }


def test_errors_are_left_out():
    rows = [row("ok", [True]), row("error", [None, None])]
    scores = score_faithfulness(rows)["E"]
    assert (scores["answers"], scores["errors"], scores["claims"]) == (1, 1, 1)


def test_no_judged_claims_gives_none():
    scores = score_faithfulness([row("error", [None], "B")])
    assert scores["B"]["faithfulness"] is None
