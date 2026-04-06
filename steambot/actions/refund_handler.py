"""
RefundHandler — 6-parameter multi-turn state machine.

Slots collected across turns:
    1. game_name       (str)
    2. purchase_date   (str, YYYY-MM-DD)
    3. hours_played    (float)
    4. reason          (str)
    5. order_id        (str, optional)
    6. email           (str, optional)

Steam refund policy (simplified):
    - Within 14 days of purchase AND
    - Less than 2 hours of playtime
    -> Eligible for refund (mock ticket returned)

State machine steps (stored in session.action_state["refund"]):
    STEP 0: Ask for game name
    STEP 1: Ask for purchase date
    STEP 2: Ask for hours played
    STEP 3: Ask for reason
    STEP 4: Ask for order ID (optional)
    STEP 5: Validate + submit mock ticket
"""

from __future__ import annotations

import uuid
from datetime import datetime, date
from typing import TYPE_CHECKING

from actions.base import BaseAction, ActionResponse

if TYPE_CHECKING:
    from state.session_manager import Session

# Days and hours policy limits
POLICY_MAX_DAYS = 14
POLICY_MAX_HOURS = 2.0

STEP_QUESTIONS = {
    0: "Sure, I can help with a refund request. Which game would you like to refund?",
    1: "Got it. What was the purchase date? (Please use YYYY-MM-DD format, e.g. 2026-03-20)",
    2: "How many hours have you played this game? (e.g. 1.5)",
    3: "What is the reason for your refund request?",
    4: "Could you provide your Steam Order ID? (You can find it in your email receipt. Type 'skip' to skip.)",
}


class RefundHandler(BaseAction):
    """Multi-turn refund flow state machine."""

    def execute(self, params: dict, session: "Session") -> ActionResponse:
        state = session.action_state.get("refund", {})

        # If params already contain all slots (e.g., M2 extracted them in one shot),
        # try to fast-forward past collected steps.
        for key in ("game_name", "purchase_date", "hours_played", "reason"):
            if key in params and key not in state:
                state[key] = params[key]

        step = state.get("step", 0)

        # --- Process user input for current step ---
        user_input = params.get("user_input", "").strip()

        if step == 0:
            if user_input:
                state["game_name"] = user_input
                state["step"] = 1
                return self._save_and_ask(session, state, 1)
            return self._save_and_ask(session, state, 0)

        elif step == 1:
            parsed_date = _parse_date(user_input)
            if parsed_date is None:
                return ActionResponse(
                    success=False,
                    message="I couldn't parse that date. Please use YYYY-MM-DD format (e.g. 2026-03-20).",
                    needs_more_input=True,
                    next_prompt=STEP_QUESTIONS[1],
                )
            state["purchase_date"] = parsed_date.isoformat()
            state["step"] = 2
            return self._save_and_ask(session, state, 2)

        elif step == 2:
            try:
                hours = float(user_input)
            except ValueError:
                return ActionResponse(
                    success=False,
                    message="Please enter a number for hours played (e.g. 1.5 or 0).",
                    needs_more_input=True,
                    next_prompt=STEP_QUESTIONS[2],
                )
            state["hours_played"] = hours
            state["step"] = 3
            return self._save_and_ask(session, state, 3)

        elif step == 3:
            if not user_input:
                return ActionResponse(
                    success=False,
                    message="Please provide a reason for the refund.",
                    needs_more_input=True,
                    next_prompt=STEP_QUESTIONS[3],
                )
            state["reason"] = user_input
            state["step"] = 4
            return self._save_and_ask(session, state, 4)

        elif step == 4:
            state["order_id"] = None if user_input.lower() == "skip" else user_input
            state["step"] = 5
            return self._evaluate(session, state)

        # Fallback: re-evaluate if we somehow skipped to step 5
        return self._evaluate(session, state)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _save_and_ask(self, session: "Session", state: dict, step: int) -> ActionResponse:
        state["step"] = step
        _save_state(session, state)
        return ActionResponse(
            success=True,
            message=STEP_QUESTIONS[step],
            needs_more_input=True,
            next_prompt=STEP_QUESTIONS[step],
            data={"collected": dict(state)},
        )

    def _evaluate(self, session: "Session", state: dict) -> ActionResponse:
        """Apply Steam refund policy and return result."""
        game = state.get("game_name", "Unknown Game")
        purchase_date_str = state.get("purchase_date")
        hours = float(state.get("hours_played", 0))
        reason = state.get("reason", "")

        # Eligibility check
        eligible = True
        denial_reasons = []

        if purchase_date_str:
            purchase_date = date.fromisoformat(purchase_date_str)
            days_since = (date.today() - purchase_date).days
            if days_since > POLICY_MAX_DAYS:
                eligible = False
                denial_reasons.append(
                    f"purchase was {days_since} days ago (limit: {POLICY_MAX_DAYS} days)"
                )
        else:
            eligible = False
            denial_reasons.append("purchase date not provided")

        if hours >= POLICY_MAX_HOURS:
            eligible = False
            denial_reasons.append(
                f"{hours:.1f} hours played (limit: {POLICY_MAX_HOURS} hours)"
            )

        # Clear refund state from session
        _clear_state(session)

        if eligible:
            ticket_id = f"REFUND-{uuid.uuid4().hex[:8].upper()}"
            return ActionResponse(
                success=True,
                message=(
                    f"Great news! Your refund request for **{game}** is eligible. "
                    f"A mock refund ticket has been created: **{ticket_id}**. "
                    f"You would normally receive a confirmation email within 24 hours."
                ),
                data={
                    "eligible": True,
                    "ticket_id": ticket_id,
                    "game": game,
                    "purchase_date": purchase_date_str,
                    "hours_played": hours,
                    "reason": reason,
                },
                needs_more_input=False,
            )
        else:
            return ActionResponse(
                success=False,
                message=(
                    f"Unfortunately, your refund request for **{game}** does not meet "
                    f"Steam's refund policy because: {'; '.join(denial_reasons)}. "
                    f"Steam's standard policy requires the purchase to be within "
                    f"{POLICY_MAX_DAYS} days and under {POLICY_MAX_HOURS} hours of playtime."
                ),
                data={
                    "eligible": False,
                    "game": game,
                    "denial_reasons": denial_reasons,
                    "hours_played": hours,
                    "purchase_date": purchase_date_str,
                },
                needs_more_input=False,
            )


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------

def _parse_date(text: str):
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _save_state(session: "Session", state: dict) -> None:
    session.action_state["refund"] = state


def _clear_state(session: "Session") -> None:
    session.action_state.pop("refund", None)
