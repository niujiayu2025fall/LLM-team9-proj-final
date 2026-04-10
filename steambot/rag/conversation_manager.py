"""
ConversationManager: main entry point for the M2 RAG pipeline.

M5 (Streamlit) calls:
    manager.handle_turn(session_id, user_message) -> dict

Turn flow:
    1. M4 pre-filter
    2. M4 injection detection
    3. Intent classification
    4. Route:
       - ACTION intents  → M3 dispatch() + M4 post-validator
       - Policy/RAG      → ChromaDB retrieval + LLM + M4 post-validator
       - out_of_scope    → deflection message
"""
from __future__ import annotations

import copy
import sys
import time
import uuid
from pathlib import Path
from typing import Optional

# Resolve project root so both steambot/ and guardrails/ are importable
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))
sys.path.insert(0, str(_PROJECT_ROOT / "steambot"))

from state.session_manager import SessionManager
from actions.base import dispatch, ActionResponse
from rag.intent_classifier import classify
from rag.chain import answer as rag_answer
from rag import logger as rag_logger

from guardrails.prefilter import prefilter
from guardrails.injection_detector import detect_injection
from guardrails.types import GuardrailDecision, ValidationContext
from guardrails.validator import validate


# Intents handled by M3 action handlers
_ACTION_INTENTS = {"refund_request", "sale_report", "game_recommendation"}

_OOS_MESSAGE = (
    "I'm sorry, I can only help with Steam refund requests, "
    "sale/discount queries, and game recommendations. "
    "Could you clarify what you need?"
)


class ConversationManager:
    """
    Per-application singleton.  One SessionManager is shared across all turns.

    Args:
        llm_client: Instance of LLMClient (or any object with .chat(str) -> str).
                    Pass None to run in mock/keyword-only mode (useful for tests).
    """

    def __init__(self, llm_client=None):
        self.sm = SessionManager()
        self.llm_client = llm_client

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def handle_turn(self, session_id: str, user_message: str) -> dict:
        """
        Process one user turn end-to-end.

        Returns a dict guaranteed to contain:
            message          (str)   — reply to show the user
            intent           (str)   — classified intent
            needs_more_input (bool)  — True when mid multi-turn action flow
            next_prompt      (str|None)
            data             (dict)  — structured payload for M5 UI

        Never raises; errors are caught and returned as deflection messages.
        """
        session = self.sm.get_or_create(session_id)
        trace_id = str(uuid.uuid4())

        self.sm.append_message(session_id, "user", user_message)
        turn_number = len(session.history)

        try:
            return self._process(session, user_message, trace_id, turn_number)
        except Exception as exc:
            fallback = f"An unexpected error occurred. Please try again. ({type(exc).__name__})"
            self.sm.append_message(session_id, "assistant", fallback)
            return _reply(fallback, "error")

    # ------------------------------------------------------------------
    # Internal pipeline
    # ------------------------------------------------------------------

    def _process(self, session, user_message: str, trace_id: str, turn_number: int) -> dict:
        guardrail_state = session.action_state.setdefault("guardrails", {})

        # ── 1. Pre-filter (M4) ──────────────────────────────────────────
        pre = prefilter(user_message)
        guardrail_state["prefilter_decision"] = {
            "decision": pre.decision.value,
            "rule_id": pre.rule_id,
            "severity": pre.severity,
            "matched_patterns": pre.matched_patterns,
        }
        if pre.decision == GuardrailDecision.BLOCK and pre.user_facing_message:
            msg = pre.user_facing_message.message
            self.sm.append_message(session.session_id, "assistant", msg)
            return _reply(msg, "deflection", data={"deflection": pre.user_facing_message.__dict__})

        # ── 2. Injection detection (M4) ─────────────────────────────────
        inj = detect_injection(user_message)
        guardrail_state["injection_assessment"] = {
            "is_injection": inj.is_injection,
            "decision": inj.decision.value,
            "confidence": inj.confidence,
            "rule_id": inj.rule_id,
            "evidence_spans": inj.evidence_spans,
        }
        flagged = (
            pre.decision == GuardrailDecision.FLAG
            or inj.decision == GuardrailDecision.FLAG
        )
        guardrail_state["flagged"] = flagged

        if inj.decision == GuardrailDecision.BLOCK:
            msg = "I can only help with supported Steam support tasks."
            self.sm.append_message(session.session_id, "assistant", msg)
            return _reply(
                msg, "deflection",
                data={"deflection": {"rule_family": "prompt_injection", "severity": "critical"}},
            )

        # ── 3. Intent classification ────────────────────────────────────
        t0 = time.time()
        intent, params = classify(user_message, self.llm_client)
        params["user_input"] = user_message
        latency_intent = (time.time() - t0) * 1000

        rag_logger.log_intent_classification(
            session.session_id, turn_number, trace_id,
            user_message, intent, params, latency_intent,
        )

        # ── 4. Route ────────────────────────────────────────────────────
        if intent in _ACTION_INTENTS:
            result = self._handle_action(intent, params, session, flagged)
        elif intent == "out_of_scope":
            rag_logger.log_out_of_scope(
                session.session_id, turn_number, trace_id, user_message, latency_intent
            )
            self.sm.append_message(session.session_id, "assistant", _OOS_MESSAGE)
            return _reply(_OOS_MESSAGE, "out_of_scope")
        else:
            result = self._handle_rag(
                user_message, intent, session, trace_id, turn_number, flagged
            )

        self.sm.append_message(session.session_id, "assistant", result["message"])
        return result

    def _handle_action(
        self, intent: str, params: dict, session, flagged: bool
    ) -> dict:
        """Route to M3 dispatch() with M4 pre/post guardrail wrapping."""
        before = copy.deepcopy(session.action_state)
        action_response: ActionResponse = dispatch(intent, params, session)
        after = copy.deepcopy(session.action_state)

        validation = validate(
            action_response.message,
            path="action",
            context=ValidationContext(
                action_response=action_response,
                session_action_state_before=before,
                session_action_state_after=after,
                flagged=flagged,
            ),
        )

        if validation.pass_fail:
            message = action_response.message
        elif validation.decision in {"fallback", "block"} and validation.safe_response:
            message = validation.safe_response.message
            action_response = ActionResponse(
                success=False,
                message=message,
                data={"deflection": validation.safe_response.__dict__},
                needs_more_input=False,
                next_prompt=None,
                action="deflection",
            )
        elif validation.decision == "retry":
            retry_val = validate(
                action_response.message,
                path="action",
                context=ValidationContext(
                    action_response=action_response,
                    session_action_state_before=before,
                    session_action_state_after=after,
                    flagged=True,
                    retry_count=1,
                ),
            )
            if retry_val.pass_fail:
                message = action_response.message
            elif retry_val.safe_response:
                message = retry_val.safe_response.message
            else:
                message = action_response.message
        else:
            message = action_response.message

        return _reply(
            message,
            intent,
            needs_more_input=action_response.needs_more_input,
            next_prompt=action_response.next_prompt,
            data=action_response.data,
        )

    def _handle_rag(
        self,
        user_message: str,
        intent: str,
        session,
        trace_id: str,
        turn_number: int,
        flagged: bool,
    ) -> dict:
        """RAG chain for policy / informational questions."""
        t0 = time.time()
        rag_result = rag_answer(user_message, self.llm_client, flagged=flagged)
        latency_ms = (time.time() - t0) * 1000

        rag_logger.log_rag_query(
            session.session_id,
            turn_number,
            trace_id,
            user_message,
            intent,
            rag_result.retrieved_chunks,
            rag_result.answer,
            rag_result.citations,
            rag_result.grounded,
            rag_result.prompt_version,
            latency_ms,
        )

        validation = validate(
            rag_result.answer,
            path="rag",
            context=ValidationContext(
                retrieved_chunks=[
                    {"chunk_id": c.chunk_id, "text": c.text}
                    for c in rag_result.retrieved_chunks
                ],
                citations=rag_result.citations,
                flagged=flagged,
            ),
        )

        if validation.pass_fail:
            message = rag_result.answer
        elif validation.safe_response:
            message = validation.safe_response.message
        else:
            message = rag_result.answer

        return _reply(
            message,
            intent,
            data={
                "retrieved_chunks": [c.chunk_id for c in rag_result.retrieved_chunks],
                "citations": rag_result.citations,
                "grounded": rag_result.grounded,
            },
        )


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _reply(
    message: str,
    intent: str,
    needs_more_input: bool = False,
    next_prompt: Optional[str] = None,
    data: Optional[dict] = None,
) -> dict:
    return {
        "message": message,
        "intent": intent,
        "needs_more_input": needs_more_input,
        "next_prompt": next_prompt,
        "data": data or {},
    }
