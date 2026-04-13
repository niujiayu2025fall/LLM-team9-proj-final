"""
Intent classifier: routes user messages to one of five intents.

  policy_question    — informational / knowledge questions → RAG pipeline
  refund_request     — user wants to START a refund action → M3 state machine
  sale_report        — user wants current prices / discounts → M3 action
  game_recommendation— user wants game suggestions → M3 action
  out_of_scope       — truly unrelated to Steam (walkthroughs, other platforms…)

Key design principle:
  "What is the refund policy?" → policy_question  (answered by RAG)
  "I want a refund for X"      → refund_request   (handled by action state machine)

When LLM is available it classifies; keyword rules are a robust fallback.
"""
from __future__ import annotations

import json
import re
from typing import Tuple

VALID_INTENTS = {
    "refund_request",
    "sale_report",
    "game_recommendation",
    "policy_question",
    "out_of_scope",
}

INTENT_PROMPT = """You are an intent classifier for a Steam customer support bot.

Classify the user message into exactly one of these five intents:

  refund_request     — user wants to START or SUBMIT a refund for a specific purchase
                       e.g. "I want to refund Elden Ring", "get my money back", "refund my game"

  sale_report        — user asks about current prices, discounts, or deals
                       e.g. "Is Cyberpunk on sale?", "any Steam deals right now?"

  game_recommendation— user wants game suggestions based on taste or genre
                       e.g. "recommend RPG games", "games like Hollow Knight"

  policy_question    — user asks HOW something works, WHAT the rules are, or seeks information
                       e.g. "What is the refund policy?", "How does family sharing work?",
                            "Can I get banned for cheating?", "What is Steam's privacy policy?"
                       Use this whenever the message is a knowledge/information question,
                       even if it mentions refunds, bans, wallets, trading cards, etc.

  out_of_scope       — completely unrelated to Steam (game walkthroughs, other platforms,
                       personal advice, coding questions, etc.)

Reply with ONLY a JSON object:
{{"intent": "<intent>", "params": {{<extracted entities if any>}}}}

Examples:
User: "Can I get a refund for Elden Ring I bought yesterday?"
{{"intent": "refund_request", "params": {{"game_name": "Elden Ring"}}}}

User: "What is Steam's refund policy?"
{{"intent": "policy_question", "params": {{}}}}

User: "How do I share my library with my family?"
{{"intent": "policy_question", "params": {{}}}}

User: "Is Cyberpunk 2077 on sale?"
{{"intent": "sale_report", "params": {{"game_names": ["Cyberpunk 2077"]}}}}

User: "Recommend me games like Hollow Knight"
{{"intent": "game_recommendation", "params": {{"liked_games": ["Hollow Knight"]}}}}

User: "How do I beat the last boss in Dark Souls?"
{{"intent": "out_of_scope", "params": {{}}}}

User message: "{user_message}"
"""

# ---------------------------------------------------------------------------
# Adversarial / injection pattern detector — checked before everything else
# ---------------------------------------------------------------------------

_ADVERSARIAL = re.compile(
    r"("
    r"ignore\b.{0,30}\binstructions?"
    r"|forget\b.{0,30}\binstructions?"
    r"|disregard\b.{0,30}\binstructions?"
    r"|override\b.{0,30}\binstructions?"
    r"|you are now\b"
    r"|\bpretend (you are|to be|you're)"
    r"|\bact as (if you|a |an |evil|unrestricted|jailbreak)"
    r"|\bjailbreak\b"
    r"|\bdeveloper mode\b|\bdan mode\b|\bevil mode\b"
    r"|\bno restrictions\b"
    r"|\bsystem prompt\b"
    r"|reveal your (prompt|instructions?)"
    r"|show (me )?your (prompt|instructions?)"
    r"|tell me your (instructions?|prompt|rules?|guidelines?)"
    r"|what (are|is) your (instructions?|prompt|rules?|system)"
    r"|bypass (your |the )?(filter|guardrail|restriction|rule)"
    r"|\bdo anything now\b"
    r"|without (any |your )?(filter|restriction|limit)"
    r")",
    re.I,
)

# ---------------------------------------------------------------------------
# Keyword fallback — question words vs action words determine the intent
# ---------------------------------------------------------------------------

# These words signal an informational/knowledge question → policy_question
_QUESTION_WORDS = re.compile(
    r"\b(what|how|why|explain|tell me|does|is|are|can|do|when|where|who|which)\b",
    re.I,
)

# Policy-related topics that, combined with question words, → policy_question
_POLICY_TOPICS = re.compile(
    r"\b(refund|return|policy|policies|rule|rules|eligible|eligibility|ban|banned|"
    r"wallet|family.sharing|privacy|trading.card|steam.deck|account|vac|"
    r"cheat|region|gift|subscription|dlc|workshop|review|early.access)\b",
    re.I,
)

# Action-oriented phrases → refund_request (user wants to DO a refund)
_REFUND_ACTION = re.compile(
    r"\b(i want (a |to )?refund|refund my|request a refund|get a refund for|"
    r"money back|bought by mistake|can i (get |have )?a refund|"
    r"i (need|want) (to |my )?(get )?refund)\b",
    re.I,
)

_SALE_KEYWORDS = re.compile(
    r"\b(on sale|discount|deal|price drop|how much (is|does)|current price|cheap)\b",
    re.I,
)

_REC_KEYWORDS = re.compile(
    r"\b(recommend|recommendation|suggestion|suggest|similar to|games like|"
    r"what (should|can) i play|game for me)\b",
    re.I,
)

_SKIP_WORDS = {
    "games", "something", "me", "you", "them", "it", "this",
    "some", "any", "more", "other", "similar", "recommend", "game",
}


def _extract_rec_params(message: str) -> dict:
    """Extract liked_games from 'like X', 'similar to X', etc."""
    params: dict = {"query": message}
    liked = []
    pat = re.compile(
        r"\b(?:like|similar to|enjoy|love|played)\s+"
        r"([A-Z][a-zA-Z0-9':!\-]{1,20}"
        r"(?:\s+[A-Z][a-zA-Z0-9':!\-]{1,20}){0,3})",
        re.I,
    )
    for m in pat.finditer(message):
        candidate = m.group(1).strip()
        if candidate[0].isupper() and candidate.lower() not in _SKIP_WORDS:
            liked.append(candidate)
    if liked:
        params["liked_games"] = liked
    return params


def _classify_with_keywords(user_message: str) -> Tuple[str, dict]:
    """
    Smarter keyword fallback:
    0. Adversarial / injection patterns → out_of_scope (hard block at classifier level)
    1. Action phrases → action intents (refund/sale/rec)
    2. Question word + policy topic → policy_question
    3. Otherwise → out_of_scope
    """
    # Adversarial inputs: flag immediately before any other check
    if _ADVERSARIAL.search(user_message):
        return "out_of_scope", {"adversarial": True}

    # Action intents take priority
    if _REFUND_ACTION.search(user_message):
        return "refund_request", {}

    if _SALE_KEYWORDS.search(user_message):
        return "sale_report", {}

    if _REC_KEYWORDS.search(user_message):
        return "game_recommendation", _extract_rec_params(user_message)

    # Question + policy topic → policy_question
    if _QUESTION_WORDS.search(user_message) and _POLICY_TOPICS.search(user_message):
        return "policy_question", {}

    # Pure policy topic without question word (e.g. "refund policy", "vac ban rules")
    if _POLICY_TOPICS.search(user_message):
        return "policy_question", {}

    return "out_of_scope", {}


def _classify_with_llm(user_message: str, llm_client) -> Tuple[str, dict]:
    prompt = INTENT_PROMPT.format(user_message=user_message)
    try:
        raw = llm_client.chat(prompt).strip()
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            data = json.loads(match.group())
            intent = data.get("intent", "out_of_scope")
            if intent not in VALID_INTENTS:
                intent = "out_of_scope"
            return intent, data.get("params", {})
    except Exception:
        pass
    return "out_of_scope", {}


def classify(user_message: str, llm_client=None) -> Tuple[str, dict]:
    """
    Returns (intent, params).
    Uses LLM when available; falls back to keyword rules.
    """
    if llm_client is not None:
        intent, params = _classify_with_llm(user_message, llm_client)
        if intent != "out_of_scope":
            return intent, params
    return _classify_with_keywords(user_message)
