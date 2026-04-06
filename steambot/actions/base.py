"""
BaseAction abstract class and the central dispatch() router.

Intent strings (agreed with M2):
    refund_request       -> RefundHandler
    sale_report          -> SaleReport
    game_recommendation  -> Recommendation
    out_of_scope         -> fallback response

dispatch() signature (M2 calls this):
    dispatch(intent: str, params: dict, session: Session) -> ActionResponse
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from state.session_manager import Session


# ---------------------------------------------------------------------------
# Response container
# ---------------------------------------------------------------------------

@dataclass
class ActionResponse:
    """Structured result returned by every action handler."""
    success: bool
    message: str                        # Human-readable reply for the user
    data: dict = field(default_factory=dict)   # Structured payload (for M5 UI)
    needs_more_input: bool = False      # True when multi-turn action is mid-flow
    next_prompt: Optional[str] = None  # Question to ask the user next turn
    action: str = ""                   # Echo of the intent that produced this


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class BaseAction(ABC):
    """All action handlers inherit from this."""

    @abstractmethod
    def execute(self, params: dict, session: "Session") -> ActionResponse:
        """
        Process the action.

        Args:
            params:  Intent parameters extracted by M2's classifier.
            session: Current session (read action_state; write via SessionManager).

        Returns:
            ActionResponse
        """
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Dispatch router
# ---------------------------------------------------------------------------

# Lazy imports to avoid circular dependencies at module load time
_REGISTRY: dict = {}


def _get_registry() -> dict:
    """Build the registry on first call so imports stay clean."""
    global _REGISTRY
    if not _REGISTRY:
        from actions.refund_handler import RefundHandler
        from actions.sale_report import SaleReport
        from actions.recommendation import Recommendation
        _REGISTRY = {
            "refund_request": RefundHandler(),
            "sale_report": SaleReport(),
            "game_recommendation": Recommendation(),
        }
    return _REGISTRY


def dispatch(intent: str, params: dict, session: "Session") -> ActionResponse:
    """
    Route an intent to its handler.

    Called by M2's conversation manager after intent classification.

    Args:
        intent:  One of refund_request | sale_report | game_recommendation | out_of_scope
        params:  Dict of extracted entities / slot values.
        session: Active Session object from SessionManager.

    Returns:
        ActionResponse
    """
    registry = _get_registry()

    if intent not in registry:
        return ActionResponse(
            success=False,
            message=(
                "I'm sorry, I can only help with Steam refund requests, "
                "sale/discount queries, and game recommendations. "
                "Could you clarify your request?"
            ),
            action=intent,
        )

    handler: BaseAction = registry[intent]
    response = handler.execute(params, session)
    response.action = intent
    return response
