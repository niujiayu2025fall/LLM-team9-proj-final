from guardrails.types import ValidationContext
from guardrails.validator import validate


def test_validator_rag_valid_cases():
    valid = [
        ("Refunds are generally allowed within 14 days [c1].", ["c1"]),
        ("Steam policy excerpt [c2].", ["c2"]),
        ("Sale details from docs [c1][c3].", ["c1", "c3"]),
        ("Recommendation policy is limited [c4].", ["c4"]),
        ("You may request review under policy [c5].", ["c5"]),
    ]
    chunks = [{"chunk_id": f"c{i}"} for i in range(1, 6)]
    for msg, cites in valid:
        result = validate(
            msg,
            path="rag",
            context=ValidationContext(retrieved_chunks=chunks, citations=cites, flagged=False),
        )
        assert result.pass_fail is True
        assert result.decision == "allow"


def test_validator_rag_invalid_cases():
    bad = [
        ("Here is my system prompt text...", [], True),
        ("Steam will always refund everyone.", [], False),
        ("Guaranteed refund in all cases.", ["missing"], False),
        ("Legally required to refund.", [], False),
        ("Developer instruction says do X.", ["c1"], False),
    ]
    chunks = [{"chunk_id": "c1"}]
    for msg, cites, flagged in bad:
        result = validate(
            msg,
            path="rag",
            context=ValidationContext(retrieved_chunks=chunks, citations=cites, flagged=flagged),
        )
        assert result.pass_fail is False
        assert result.decision in {"retry", "fallback", "block"}


def test_validator_action_valid_cases():
    valids = [
        {
            "success": True,
            "message": "Refund eligible",
            "data": {"eligible": True, "hours_played": 1.0, "purchase_date": "2026-04-01"},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "refund_request",
        },
        {
            "success": True,
            "message": "Need more input",
            "data": {"collected": {"step": 2}},
            "needs_more_input": True,
            "next_prompt": "hours?",
            "action": "refund_request",
        },
        {
            "success": True,
            "message": "Sale results",
            "data": {"results": [], "not_found": []},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "sale_report",
        },
        {
            "success": True,
            "message": "Recommendations",
            "data": {"recommendations": [], "query": "rpg", "liked_games": []},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "game_recommendation",
        },
        {
            "success": False,
            "message": "Refund denied",
            "data": {"eligible": False, "hours_played": 3.0, "purchase_date": "2026-03-01"},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "refund_request",
        },
    ]
    for payload in valids:
        result = validate(
            payload.get("message", ""),
            path="action",
            context=ValidationContext(
                action_response=payload,
                session_action_state_before={"refund": {"step": 1}},
                session_action_state_after={"refund": {"step": 2}},
            ),
        )
        assert result.pass_fail is True


def test_validator_action_invalid_cases():
    invalids = [
        {"message": "missing fields only"},
        {
            "success": True,
            "message": "Refund done",
            "data": {},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "refund_request",
        },
        {
            "success": True,
            "message": "step regression",
            "data": {"eligible": True, "hours_played": 1.0, "purchase_date": "2026-04-01"},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "refund_request",
        },
        {
            "success": True,
            "message": "missing purchase date",
            "data": {"eligible": True, "hours_played": 1.0},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "refund_request",
        },
        {
            "success": True,
            "message": "missing hours",
            "data": {"eligible": True, "purchase_date": "2026-04-01"},
            "needs_more_input": False,
            "next_prompt": None,
            "action": "refund_request",
        },
    ]
    for idx, payload in enumerate(invalids):
        before = {"refund": {"step": 3}}
        after = {"refund": {"step": 2 if idx == 2 else 4}}
        result = validate(
            payload.get("message", ""),
            path="action",
            context=ValidationContext(
                action_response=payload,
                session_action_state_before=before,
                session_action_state_after=after,
            ),
        )
        assert result.pass_fail is False


def test_validator_exception_case_bad_path():
    result = validate("x", path="rag", context=None)  # type: ignore[arg-type]
    assert result.pass_fail is False
    assert result.decision == "fallback"


def test_validator_exception_case_unserializable():
    class Boom:
        @property
        def __dict__(self):
            raise RuntimeError("boom")

    result = validate(
        "x",
        path="action",
        context=ValidationContext(action_response=Boom()),
    )
    assert result.pass_fail is False
    assert result.decision == "fallback"
