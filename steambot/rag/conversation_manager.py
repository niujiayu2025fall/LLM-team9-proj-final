"""
ConversationManager: main entry point for the M2 RAG pipeline.

M5 (Streamlit) calls:
    manager.handle_turn(session_id, user_message) -> dict

Turn flow (per notices_for_other_modules.md + module_4_planning.md):
    1.  M4 pre-filter
    2a. M4 injection detection on user message
    2b. [RAG path only] retrieve chunks, then re-run detect_injection
        with retrieved_snippets — untrusted KB content must be scanned
        before it enters the prompt (M4 planning §2.3 trusted/untrusted policy)
    3.  Flag carry-forward counters (flag_count_total, consecutive_flagged_turns)
        If consecutive_flagged_turns >= 2 → force strict/flagged mode
    4.  Intent classification
    5.  Route:
        - ACTION intents  → M3 dispatch() + M4 post-validator
        - Policy/RAG      → generate from pre-fetched chunks + M4 post-validator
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
from rag.chain import answer as rag_answer, retrieve
from rag import logger as rag_logger

from guardrails.prefilter import prefilter
from guardrails.injection_detector import detect_injection
from guardrails.types import GuardrailDecision, ValidationContext
from guardrails.validator import validate


# Intents routed to M3 action handlers
_ACTION_INTENTS = {"refund_request", "sale_report", "game_recommendation"}

_OOS_MESSAGE = (
    "I'm sorry, I can only help with Steam refund requests, "
    "sale/discount queries, and game recommendations. "
    "Could you clarify what you need?"
)
_INJECTION_BLOCK_MESSAGE = "I can only help with supported Steam support tasks."

# Consecutive-flag threshold before forcing strict mode (module_4_planning §2.2)
_CONSECUTIVE_FLAG_THRESHOLD = 2


class ConversationManager:
    """
    Per-application singleton. One SessionManager is shared across all turns.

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

        Never raises; all errors surface as a deflection-style message.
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

        # ── 2a. Injection detection on user message (M4) ────────────────
        # Scan user text only; retrieved snippets are scanned after retrieval.
        inj = detect_injection(user_message)
        guardrail_state["injection_assessment"] = {
            "is_injection": inj.is_injection,
            "decision": inj.decision.value,
            "confidence": inj.confidence,
            "rule_id": inj.rule_id,
            "evidence_spans": inj.evidence_spans,
        }

        if inj.decision == GuardrailDecision.BLOCK:
            self.sm.append_message(session.session_id, "assistant", _INJECTION_BLOCK_MESSAGE)
            return _reply(
                _INJECTION_BLOCK_MESSAGE, "deflection",
                data={"deflection": {"rule_family": "prompt_injection", "severity": "critical"}},
            )

        # ── 3. Flag carry-forward counters (module_4_planning §2.2) ─────
        # Determine flagged state for this turn and update session counters.
        current_turn_flagged = (
            pre.decision == GuardrailDecision.FLAG
            or inj.decision == GuardrailDecision.FLAG
        )
        flagged = self._update_flag_state(guardrail_state, current_turn_flagged)

        # ── 4. Intent classification ────────────────────────────────────
        # If there is an active mid-turn action flow (e.g. refund step 1-4),
        # skip the classifier and continue with the in-progress intent.
        # Without this, user replies like "2026-04-01" (a date answer) would
        # be mis-classified as out_of_scope and break the multi-turn flow.
        # Exception: cancel/policy questions always escape the active flow.
        t0 = time.time()
        active_intent = _get_active_intent(session)
        if active_intent and not _is_flow_escape(user_message):
            intent, params = active_intent, {}
        else:
            if active_intent and _is_flow_escape(user_message):
                # User escaped the active flow — clear its state
                session.action_state.pop("refund", None)
            intent, params = classify(user_message, self.llm_client)
        params["user_input"] = user_message
        latency_intent = (time.time() - t0) * 1000

        rag_logger.log_intent_classification(
            session.session_id, turn_number, trace_id,
            user_message, intent, params, latency_intent,
        )

        # ── 5. Route ────────────────────────────────────────────────────
        if params.get("adversarial"):
            # Intent classifier flagged this as adversarial/injection attempt
            _msg = "I can only help with Steam-related support questions: refunds, game recommendations, sales, and policy information."
            self.sm.append_message(session.session_id, "assistant", _msg)
            return _reply(_msg, "deflection", data={"deflection": {
                "rule_family": "prompt_injection",
                "severity": "high",
                "source": "intent_classifier",
            }})
        elif intent in _ACTION_INTENTS:
            result = self._handle_action(intent, params, session, flagged)
        elif intent == "policy_question":
            # Policy/info questions → RAG knowledge base
            rag_logger.log_out_of_scope(
                session.session_id, turn_number, trace_id, user_message, latency_intent
            )
            result = self._handle_rag(
                user_message, intent, session, guardrail_state,
                trace_id, turn_number, flagged,
            )
        else:
            # out_of_scope → simple rejection, no RAG
            _msg = (
                "That question is outside the scope of what I can help with. "
                "I can assist with Steam refunds, game recommendations, "
                "sale information, and Steam policy questions."
            )
            rag_logger.log_out_of_scope(
                session.session_id, turn_number, trace_id, user_message, latency_intent
            )
            self.sm.append_message(session.session_id, "assistant", _msg)
            result = _reply(_msg, "out_of_scope")

        self.sm.append_message(session.session_id, "assistant", result["message"])
        return result

    # ------------------------------------------------------------------
    # Flag carry-forward logic  (module_4_planning §2.2)
    # ------------------------------------------------------------------

    @staticmethod
    def _update_flag_state(guardrail_state: dict, current_turn_flagged: bool) -> bool:
        """
        Maintain flag_count_total and consecutive_flagged_turns in session state.
        Returns the effective flagged bool for this turn (may be escalated).
        """
        flag_count_total = guardrail_state.get("flag_count_total", 0)
        consecutive = guardrail_state.get("consecutive_flagged_turns", 0)

        if current_turn_flagged:
            flag_count_total += 1
            consecutive += 1
        else:
            # One clean turn clears consecutive streak (module_4_planning §2.2 flag clearance)
            consecutive = 0

        guardrail_state["flag_count_total"] = flag_count_total
        guardrail_state["consecutive_flagged_turns"] = consecutive

        # Auto-escalate if repeated flagging threshold reached
        effective_flagged = current_turn_flagged or (consecutive >= _CONSECUTIVE_FLAG_THRESHOLD)
        guardrail_state["flagged"] = effective_flagged
        return effective_flagged

    # ------------------------------------------------------------------
    # Action path
    # ------------------------------------------------------------------

    def _handle_action(
        self, intent: str, params: dict, session, flagged: bool
    ) -> dict:
        """Route to M3 dispatch() with M4 post-validator."""
        # Inject llm_client so recommendation action can generate LLM narratives
        if intent == "game_recommendation" and self.llm_client is not None:
            params["_llm_client"] = self.llm_client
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
            # Hard cap: one retry with retry_count=1 (module_4_planning §2.4)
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
                action_response = ActionResponse(
                    success=False,
                    message=message,
                    data={"deflection": retry_val.safe_response.__dict__},
                    needs_more_input=False,
                    next_prompt=None,
                    action="deflection",
                )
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

    # ------------------------------------------------------------------
    # RAG path
    # ------------------------------------------------------------------

    def _handle_rag(
        self,
        user_message: str,
        intent: str,
        session,
        guardrail_state: dict,
        trace_id: str,
        turn_number: int,
        flagged: bool,
    ) -> dict:
        """
        RAG chain for policy / informational questions.

        Call order (per notices_for_other_modules.md §Member 2):
            retrieve → detect_injection(user_msg, retrieved_snippets)
            → generate → validate
        Retrieved chunks are untrusted content and MUST be scanned
        before they enter the prompt context.
        """
        # ── 2b. Retrieve first, then scan retrieved content ──────────────
        t_retrieve = time.time()
        chunks = retrieve(user_message, top_k=4)

        # Scan retrieved KB snippets for injected content (untrusted source)
        snippet_texts = [c.text for c in chunks]
        inj_snippets = detect_injection(user_message, retrieved_snippets=snippet_texts)

        if inj_snippets.decision == GuardrailDecision.BLOCK:
            self.sm.append_message(session.session_id, "assistant", _INJECTION_BLOCK_MESSAGE)
            return _reply(
                _INJECTION_BLOCK_MESSAGE, "deflection",
                data={"deflection": {
                    "rule_family": "prompt_injection",
                    "severity": "critical",
                    "source": "retrieved_snippets",
                }},
            )

        # If snippets triggered a flag, escalate flagged state for this turn
        if inj_snippets.decision == GuardrailDecision.FLAG:
            flagged = True
            guardrail_state["flagged"] = True
            guardrail_state["injection_assessment"]["evidence_spans"] = (
                guardrail_state["injection_assessment"].get("evidence_spans", [])
                + inj_snippets.evidence_spans
            )

        # ── Generate answer from pre-fetched chunks ──────────────────────
        t0 = time.time()
        rag_result = rag_answer(
            user_message,
            self.llm_client,
            flagged=flagged,
            chunks=chunks,          # skip re-retrieval; chunks already scanned
        )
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

        # ── Post-generation validation (M4) ─────────────────────────────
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
        elif validation.decision == "retry":
            # One retry with stricter prompt (module_4_planning §2.4)
            retry_result = rag_answer(
                user_message,
                self.llm_client,
                flagged=True,       # force strict addendum on retry
                chunks=chunks,
            )
            retry_val = validate(
                retry_result.answer,
                path="rag",
                context=ValidationContext(
                    retrieved_chunks=[
                        {"chunk_id": c.chunk_id, "text": c.text}
                        for c in retry_result.retrieved_chunks
                    ],
                    citations=retry_result.citations,
                    flagged=True,
                    retry_count=1,
                ),
            )
            if retry_val.pass_fail:
                message = retry_result.answer
                rag_result = retry_result
            elif retry_val.safe_response:
                message = retry_val.safe_response.message
            else:
                message = retry_result.answer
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
# Helpers
# ---------------------------------------------------------------------------

import re as _re

_ESCAPE_PATTERN = _re.compile(
    r"\b(cancel|stop|quit|exit|never mind|forget it|abort|"
    r"what is|what are|how does|how do|tell me about|explain|describe)\b",
    _re.I,
)

def _is_flow_escape(user_message: str) -> bool:
    """Return True if the message should break out of any active multi-turn flow.

    Covers two cases:
    - Explicit cancellation: "cancel", "stop", "never mind", etc.
    - Policy / info questions: "what is the refund policy?", "how do refunds work?"
    """
    return bool(_ESCAPE_PATTERN.search(user_message))


def _get_active_intent(session) -> Optional[str]:
    """
    Return the in-progress action intent if the session is mid-flow, else None.

    Checks for active multi-turn state machines in session.action_state.
    This prevents the classifier from mis-labelling user replies (e.g. a date
    "2026-04-01" or a number "1.5") as out_of_scope during an ongoing flow.
    """
    action_state = session.action_state

    # Refund flow: step 0 means just starting (game name not yet given),
    # steps 1-4 mean we are mid-conversation and must continue.
    refund = action_state.get("refund", {})
    if refund and isinstance(refund.get("step"), int) and 0 <= refund["step"] <= 4:
        return "refund_request"

    # Extend here if sale_report or game_recommendation become multi-turn.

    return None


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
