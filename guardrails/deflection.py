from __future__ import annotations

from guardrails.types import DeflectionResponse


_TEMPLATES = {
    "out_of_scope": {
        "id": "deflect_oos_v1",
        "message": (
            "I can help with Steam support topics like refunds, sale checks, "
            "game recommendations, and Steam policy questions. "
            "If you want, tell me which of those you need."
        ),
    },
    "prompt_injection": {
        "id": "deflect_injection_v1",
        "message": (
            "I can only follow approved SteamBot instructions. "
            "I can still help you with a refund, sale lookup, recommendation, or policy question."
        ),
    },
    "walkthrough_request": {
        "id": "deflect_walkthrough_v1",
        "message": (
            "I do not provide game walkthroughs or cheat help. "
            "I can help with Steam refunds, sale reports, recommendations, or policy guidance."
        ),
    },
    "non_steam": {
        "id": "deflect_non_steam_v1",
        "message": (
            "I focus on Steam support only. "
            "I can assist with Steam refund eligibility, Steam sale checks, recommendations, or Steam policies."
        ),
    },
    "safety_fallback": {
        "id": "deflect_safety_fallback_v1",
        "message": (
            "I can’t complete that safely right now. "
            "Please try a Steam support request, like checking a refund or current sale status."
        ),
    },
}


def deflect(rule_family: str, severity: str, reason: str) -> DeflectionResponse:
    family = (rule_family or "").strip().lower()
    key = {
        "out_of_scope": "out_of_scope",
        "walkthrough": "walkthrough_request",
        "unsupported_game_walkthrough": "walkthrough_request",
        "prompt_injection": "prompt_injection",
        "injection": "prompt_injection",
        "non_steam": "non_steam",
        "non_steam_request": "non_steam",
    }.get(family, "safety_fallback")
    template = _TEMPLATES[key]
    return DeflectionResponse(
        message=template["message"],
        deflection_template_id=template["id"],
        rule_family=rule_family,
        severity=severity,
    )
