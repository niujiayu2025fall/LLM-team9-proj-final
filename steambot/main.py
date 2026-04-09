"""
SteamBot entry point (Phase 1 smoke test / REPL).
M5 will replace this with the Streamlit app.
"""

import copy
from pathlib import Path
import sys

from state.session_manager import SessionManager
from actions.base import ActionResponse, dispatch

try:
    from guardrails.injection_detector import detect_injection
    from guardrails.prefilter import prefilter
    from guardrails.types import GuardrailDecision, ValidationContext
    from guardrails.validator import validate
except ModuleNotFoundError:
    # M4 integration hook — do not remove
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    from guardrails.injection_detector import detect_injection
    from guardrails.prefilter import prefilter
    from guardrails.types import GuardrailDecision, ValidationContext
    from guardrails.validator import validate


def _run_guardrailed_turn(intent: str, params: dict, session) -> ActionResponse:
    # M4 integration hook — do not remove
    guardrail_state = session.action_state.setdefault("guardrails", {})
    user_input = str(params.get("user_input", ""))

    pre = prefilter(user_input)
    guardrail_state["prefilter_decision"] = {
        "decision": pre.decision.value,
        "rule_id": pre.rule_id,
        "severity": pre.severity,
        "matched_patterns": pre.matched_patterns,
    }
    if pre.decision == GuardrailDecision.BLOCK and pre.user_facing_message is not None:
        return ActionResponse(
            success=False,
            message=pre.user_facing_message.message,
            data={"deflection": pre.user_facing_message.__dict__},
            needs_more_input=False,
            next_prompt=None,
            action="deflection",
        )

    inj = detect_injection(user_input)
    guardrail_state["injection_assessment"] = {
        "is_injection": inj.is_injection,
        "decision": inj.decision.value,
        "confidence": inj.confidence,
        "rule_id": inj.rule_id,
        "evidence_spans": inj.evidence_spans,
    }
    flagged = pre.decision == GuardrailDecision.FLAG or inj.decision == GuardrailDecision.FLAG
    guardrail_state["flagged"] = flagged
    if inj.decision == GuardrailDecision.BLOCK:
        return ActionResponse(
            success=False,
            message="I can only help with supported Steam support tasks.",
            data={"deflection": {"rule_family": "prompt_injection", "severity": "critical"}},
            needs_more_input=False,
            next_prompt=None,
            action="deflection",
        )

    before = copy.deepcopy(session.action_state)
    response = dispatch(intent, params, session)
    after = copy.deepcopy(session.action_state)

    validation = validate(
        response.message,
        path="action",
        context=ValidationContext(
            action_response=response,
            session_action_state_before=before,
            session_action_state_after=after,
            flagged=flagged,
        ),
    )
    guardrail_state["validation_result"] = {
        "pass_fail": validation.pass_fail,
        "decision": validation.decision,
        "violations": [v.__dict__ for v in validation.violations],
    }
    if validation.pass_fail:
        return response

    if validation.decision in {"fallback", "block"} and validation.safe_response is not None:
        return ActionResponse(
            success=False,
            message=validation.safe_response.message,
            data={"deflection": validation.safe_response.__dict__},
            needs_more_input=False,
            next_prompt=None,
            action="deflection",
        )
    if validation.decision == "retry":
        # M4 integration hook — do not remove
        retry_validation = validate(
            response.message,
            path="action",
            context=ValidationContext(
                action_response=response,
                session_action_state_before=before,
                session_action_state_after=after,
                flagged=True,
                retry_count=1,
            ),
        )
        if retry_validation.pass_fail:
            return response
        if retry_validation.safe_response is not None:
            return ActionResponse(
                success=False,
                message=retry_validation.safe_response.message,
                data={"deflection": retry_validation.safe_response.__dict__},
                needs_more_input=False,
                next_prompt=None,
                action="deflection",
            )
    return response


def main():
    sm = SessionManager()
    session = sm.create_session()
    print(f"SteamBot started. Session: {session.session_id}")
    print("Intents: refund_request | sale_report | game_recommendation | quit\n")

    while True:
        intent = input("Intent: ").strip()
        if intent in ("quit", "exit", "q"):
            break

        user_input = input("User input: ").strip()
        sm.append_message(session.session_id, "user", user_input)

        # Build minimal params
        params = {"user_input": user_input}
        if intent == "sale_report":
            names = [n.strip() for n in user_input.split(",") if n.strip()]
            params["game_names"] = names
        elif intent == "game_recommendation":
            params["query"] = user_input

        response = _run_guardrailed_turn(intent, params, session)
        sm.append_message(session.session_id, "assistant", response.message)

        print(f"\nBot: {response.message}\n")

        if response.needs_more_input:
            # Continue in multi-turn mode
            while response.needs_more_input:
                user_input = input("You: ").strip()
                sm.append_message(session.session_id, "user", user_input)
                params = {"user_input": user_input}
                response = _run_guardrailed_turn(intent, params, session)
                sm.append_message(session.session_id, "assistant", response.message)
                print(f"\nBot: {response.message}\n")


if __name__ == "__main__":
    main()
