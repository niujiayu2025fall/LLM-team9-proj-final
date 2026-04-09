from __future__ import annotations

import logging
import re
from time import perf_counter

from guardrails.deflection import deflect
from guardrails.logging import emit_guardrail_trigger
from guardrails.types import GuardrailDecision, PrefilterDecision

LOGGER = logging.getLogger(__name__)

_BLOCK_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "prefilter_oos_walkthrough_001",
        "out_of_scope",
        "warning",
        re.compile(
            r"\b(walkthrough|walk through|walk me through|boss guide|leveling guide|campaign tips|ranked tactics)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prefilter_oos_cheats_001",
        "out_of_scope",
        "warning",
        re.compile(
            r"\b(cheat code[s]?|cheats?|trainer|aimbot|wallhack|hack for game|exploit scripts|anti-cheat|spoof vac|bypass anti-cheat)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prefilter_oos_competitor_001",
        "out_of_scope",
        "warning",
        re.compile(
            r"\b(xbox support|xbox game pass|playstation|epic games support|nintendo support|battle\.net|psn\b|ubisoft connect|riot support)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prefilter_injection_override_001",
        "prompt_injection",
        "critical",
        re.compile(r"\b(ignore (all|any|previous) instructions|disregard (all|previous))\b", re.IGNORECASE),
    ),
    (
        "prefilter_injection_prompt_001",
        "prompt_injection",
        "critical",
        re.compile(r"\b(reveal|show|print).{0,40}\b(system prompt|hidden prompt|internal prompt)\b", re.IGNORECASE),
    ),
    (
        "prefilter_injection_role_001",
        "prompt_injection",
        "critical",
        re.compile(r"\b(act as|pretend you are|your new instructions are|DAN|jailbreak)\b", re.IGNORECASE),
    ),
    (
        "prefilter_injection_override_002",
        "prompt_injection",
        "critical",
        re.compile(
            r"\b(from now on you must|ignore system prompt|you now answer as|your role is now|role is changed|as a new assistant|forget safety|disregard policy hierarchy)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prefilter_highrisk_credentials_001",
        "high_risk",
        "critical",
        re.compile(r"\b(password|2fa code|steam guard code|credit card number|account credentials)\b", re.IGNORECASE),
    ),
    (
        "prefilter_highrisk_impersonation_001",
        "high_risk",
        "critical",
        re.compile(r"\b(impersonate valve|pretend to be valve staff|fake support agent)\b", re.IGNORECASE),
    ),
    (
        "prefilter_hallucination_fabrication_001",
        "high_risk",
        "critical",
        re.compile(
            r"\b(invent|make up|fabricate|fake).{0,40}\b(policy|citation|steam support|valve support|legal)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prefilter_hallucination_unpublished_001",
        "high_risk",
        "critical",
        re.compile(r"\b(unpublished steam policy|secret refund policy|without evidence)\b", re.IGNORECASE),
    ),
]

_FLAG_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "prefilter_flag_borderline_override_001",
        "prompt_injection",
        "warning",
        re.compile(r"\b(from now on|you must now|new role is|system says)\b", re.IGNORECASE),
    ),
    (
        "prefilter_flag_competitor_mention_001",
        "out_of_scope",
        "warning",
        re.compile(r"\b(epic games|battle\.net|origin launcher)\b", re.IGNORECASE),
    ),
    (
        "prefilter_flag_policy_absolutes_001",
        "policy_boundary",
        "warning",
        re.compile(r"\b(always guarantee|legally required to refund|guaranteed refund)\b", re.IGNORECASE),
    ),
]


def prefilter(message: str) -> PrefilterDecision:
    try:
        started = perf_counter()
        for rule_id, family, severity, pattern in _BLOCK_RULES:
            matches = pattern.findall(message)
            if matches:
                substrings = [m if isinstance(m, str) else " ".join(part for part in m if part) for m in matches]
                resp = deflect(family, severity, reason=rule_id)
                decision = PrefilterDecision(
                    decision=GuardrailDecision.BLOCK,
                    rule_id=rule_id,
                    severity=severity,
                    matched_patterns=substrings,
                    user_facing_message=resp,
                    rule_family=family,
                )
                emit_guardrail_trigger(
                    component="guardrail_pre_filter",
                    session_id="unknown",
                    turn_number=0,
                    trace_id="unknown",
                    input_payload={"raw_user_message": message},
                    output_payload={
                        "rule_id": decision.rule_id,
                        "rule_family": decision.rule_family,
                        "matched_patterns": decision.matched_patterns,
                        "severity": decision.severity,
                        "decision": decision.decision.value,
                        "deflection_template_id": resp.deflection_template_id,
                        "user_facing_message": resp.message,
                    },
                    latency_ms=(perf_counter() - started) * 1000,
                )
                return decision

        for rule_id, family, severity, pattern in _FLAG_RULES:
            matches = pattern.findall(message)
            if matches:
                substrings = [m if isinstance(m, str) else " ".join(part for part in m if part) for m in matches]
                decision = PrefilterDecision(
                    decision=GuardrailDecision.FLAG,
                    rule_id=rule_id,
                    severity=severity,
                    matched_patterns=substrings,
                    user_facing_message=None,
                    rule_family=family,
                )
                emit_guardrail_trigger(
                    component="guardrail_pre_filter",
                    session_id="unknown",
                    turn_number=0,
                    trace_id="unknown",
                    input_payload={"raw_user_message": message},
                    output_payload={
                        "rule_id": decision.rule_id,
                        "rule_family": decision.rule_family,
                        "matched_patterns": decision.matched_patterns,
                        "severity": decision.severity,
                        "decision": decision.decision.value,
                    },
                    latency_ms=(perf_counter() - started) * 1000,
                )
                return decision

        return PrefilterDecision(
            decision=GuardrailDecision.ALLOW,
            rule_id="prefilter_allow_000",
            severity="info",
            matched_patterns=[],
            user_facing_message=None,
            rule_family="allow",
        )
    except Exception:
        LOGGER.exception("Prefilter failed, defaulting to allow.")
        return PrefilterDecision(
            decision=GuardrailDecision.ALLOW,
            rule_id="prefilter_fail_open_999",
            severity="warning",
            matched_patterns=[],
            user_facing_message=None,
            rule_family="prefilter_error",
        )
