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
- refund_request: user wants to SUBMIT or PROCESS a refund for a specific game (action-oriented, e.g. "I want to refund X", "refund my purchase")
- sale_report: user asks about discounts, sales, current prices, or deals on games
- game_recommendation: user wants game suggestions or recommendations
- out_of_scope: policy/info questions, general Steam knowledge, walkthroughs, account issues, or anything else

IMPORTANT: "What is the refund policy?", "How do refunds work?", "What are Steam's refund rules?" are out_of_scope (knowledge questions answered by RAG), NOT refund_request. Only use refund_request when the user clearly wants to START a refund for a purchase.

Reply with ONLY a JSON object: {{"intent": "<intent>", "params": {{<extracted entities>}}}}

Examples:
User: "Can I get a refund for Elden Ring I bought yesterday?"
{{"intent": "refund_request", "params": {{"game_name": "Elden Ring"}}}}

User: "I want to refund my purchase"
{{"intent": "refund_request", "params": {{}}}}

User: "What is Steam's refund policy?"
{{"intent": "out_of_scope", "params": {{}}}}

User: "How do refunds work on Steam?"
{{"intent": "out_of_scope", "params": {{}}}}

User: "Is Cyberpunk on sale right now?"
{{"intent": "sale_report", "params": {{"game_names": ["Cyberpunk"]}}}}

User: "I like Hollow Knight, suggest me something similar"
{{"intent": "game_recommendation", "params": {{"liked_games": ["Hollow Knight"], "query": "similar to Hollow Knight"}}}}

User: "How do I beat the final boss in Dark Souls?"
{{"intent": "out_of_scope", "params": {{}}}}

User message: "{user_message}"
"""

# Patterns that look like refund keywords but are actually policy/info questions → out_of_scope
_POLICY_QUESTION = re.compile(
    r"\b(what is|what are|how does|how do|tell me about|explain|describe)\b.{0,40}"
    r"\b(refund|return|policy|policies|rule|rules|eligible|eligibility)\b",
    re.I,
)

# Keyword fallback rules — ordered by specificity
_KEYWORD_RULES = [
    # refund_request: only when user wants to DO a refund, not ask about policy
    (re.compile(r"\b(i want (a |to )?refund|refund my|request a refund|get a refund for|money back|bought by mistake|can i (get |have )?a refund)\b", re.I), "refund_request"),
    (re.compile(r"\b(on sale|discount|deal|price drop|how much|current price)\b", re.I), "sale_report"),
    (re.compile(r"\b(recommend|recommendation|suggestion|suggest|similar to|like .+, what)\b", re.I), "game_recommendation"),
]

_SKIP_WORDS = {
    "games", "something", "me", "you", "them", "it", "this",
    "some", "any", "more", "other", "similar", "recommend", "game",
}


def _extract_rec_params(message: str) -> dict:
    """Extract liked_games from 'like X', 'similar to X', 'enjoy/love/played X'."""
    params: dict = {"query": message}
    liked = []
    # Match one-to-four consecutive Title-Case words after trigger verbs
    pat = re.compile(
        r"\b(?:like|similar to|enjoy|love|played)\s+"
        r"([A-Z][a-zA-Z0-9':!\-]{1,20}"
        r"(?:\s+[A-Z][a-zA-Z0-9':!\-]{1,20}){0,3})",
        re.I,
    )
    for m in pat.finditer(message):
        candidate = m.group(1).strip()
        # Require actual uppercase first letter (re.I can match lowercase too)
        if candidate[0].isupper() and candidate.lower() not in _SKIP_WORDS:
            liked.append(candidate)
    if liked:
        params["liked_games"] = liked
    return params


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
    # Policy/info questions must be handled by RAG, not the refund state machine
    if _POLICY_QUESTION.search(user_message):
        return "out_of_scope", {}
    for pattern, intent in _KEYWORD_RULES:
        if pattern.search(user_message):
            params: dict = {}
            if intent == "game_recommendation":
                params = _extract_rec_params(user_message)
            return intent, params
    return "out_of_scope", {}
