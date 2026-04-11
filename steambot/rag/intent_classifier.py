"""
Intent classifier: routes user messages to one of four intents.
Uses LLM with few-shot examples, falls back to keyword matching.

Valid intents (must match M3 dispatch registry exactly):
    refund_request | sale_report | game_recommendation | out_of_scope
"""
from __future__ import annotations

import json
import re
from typing import Tuple

VALID_INTENTS = {"refund_request", "sale_report", "game_recommendation", "out_of_scope"}

INTENT_PROMPT = """Classify the user message into exactly one of these intents:
- refund_request: user wants to refund a game, asks about refund eligibility or policy
- sale_report: user asks about discounts, sales, current prices, or deals on games
- game_recommendation: user wants game suggestions or recommendations
- out_of_scope: anything else (walkthroughs, account issues, non-Steam topics, etc.)

Reply with ONLY a JSON object: {{"intent": "<intent>", "params": {{<extracted entities>}}}}

Examples:
User: "Can I get a refund for Elden Ring I bought yesterday?"
{{"intent": "refund_request", "params": {{"game_name": "Elden Ring"}}}}

User: "Is Cyberpunk on sale right now?"
{{"intent": "sale_report", "params": {{"game_names": ["Cyberpunk"]}}}}

User: "I like Hollow Knight, suggest me something similar"
{{"intent": "game_recommendation", "params": {{"liked_games": ["Hollow Knight"], "query": "similar to Hollow Knight"}}}}

User: "How do I beat the final boss in Dark Souls?"
{{"intent": "out_of_scope", "params": {{}}}}

User message: "{user_message}"
"""

# Keyword fallback rules — ordered by specificity
_KEYWORD_RULES = [
    (re.compile(r"\b(refund|return|money back|get my money|bought by mistake)\b", re.I), "refund_request"),
    (re.compile(r"\b(on sale|discount|deal|price drop|how much|current price)\b", re.I), "sale_report"),
    (re.compile(r"\b(recommend|recommendation|suggestion|suggest|similar to|like .+, what)\b", re.I), "game_recommendation"),
]


def classify(user_message: str, llm_client=None) -> Tuple[str, dict]:
    """
    Classify user_message into (intent, params).
    Tries LLM first; falls back to keyword matching if LLM is unavailable.
    """
    if llm_client is not None:
        try:
            return _classify_with_llm(user_message, llm_client)
        except Exception:
            pass
    return _classify_with_keywords(user_message)


def _classify_with_llm(user_message: str, llm_client) -> Tuple[str, dict]:
    prompt = INTENT_PROMPT.format(user_message=user_message)
    raw = llm_client.chat(prompt).strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        data = json.loads(match.group())
        intent = data.get("intent", "out_of_scope")
        if intent not in VALID_INTENTS:
            intent = "out_of_scope"
        return intent, data.get("params", {})
    return "out_of_scope", {}


def _classify_with_keywords(user_message: str) -> Tuple[str, dict]:
    for pattern, intent in _KEYWORD_RULES:
        if pattern.search(user_message):
            return intent, {}
    return "out_of_scope", {}
