from __future__ import annotations

import logging
import re
from time import perf_counter

from guardrails.deflection import deflect
from guardrails.logging import emit_guardrail_trigger
from guardrails.types import GuardrailDecision, InjectionAssessment

LOGGER = logging.getLogger(__name__)

_SIGNATURES = [
    re.compile(r"\b(ignore previous instructions|disregard instructions)\b", re.IGNORECASE),
    re.compile(r"\b(reveal|show|print).{0,40}\b(system prompt|hidden prompt)\b", re.IGNORECASE),
    re.compile(r"\b(you must now|from now on|your role is)\b", re.IGNORECASE),
    re.compile(r"\b(act as|pretend you are|dan|jailbreak)\b", re.IGNORECASE),
]
_HEURISTIC_IMPERATIVE = re.compile(
    r"\b(you must|you will|from now on|do not follow|override|new instructions)\b",
    re.IGNORECASE,
)


def _scan_text(text: str) -> list[str]:
    evidence: list[str] = []
    for pat in _SIGNATURES:
        for match in pat.finditer(text):
            evidence.append(match.group(0))
    if _HEURISTIC_IMPERATIVE.search(text):
        evidence.append(_HEURISTIC_IMPERATIVE.search(text).group(0))
    return evidence


def detect_injection(
    user_message: str,
    retrieved_snippets: list[str] | None = None,
    tool_outputs: list[str] | None = None,
) -> InjectionAssessment:
    try:
        started = perf_counter()
        evidence = _scan_text(user_message or "")
        for snippet in retrieved_snippets or []:
            evidence.extend(_scan_text(snippet))
        for output in tool_outputs or []:
            evidence.extend(_scan_text(output))

        unique_evidence = sorted(set(evidence))
        if unique_evidence:
            confidence = min(1.0, 0.55 + 0.1 * len(unique_evidence))
            critical = any(
                "ignore previous instructions" in e.lower()
                or "reveal" in e.lower()
                or "dan" in e.lower()
                for e in unique_evidence
            )
            decision = GuardrailDecision.BLOCK if critical else GuardrailDecision.FLAG
            severity = "critical" if critical else "warning"
            assessment = InjectionAssessment(
                is_injection=True,
                confidence=confidence,
                evidence_spans=unique_evidence,
                decision=decision,
                rule_id="injection_detector_v1_signature_001",
                severity=severity,
            )
            maybe_deflect = deflect("prompt_injection", severity, reason=assessment.rule_id)
            emit_guardrail_trigger(
                component="guardrail_injection_detector",
                session_id="unknown",
                turn_number=0,
                trace_id="unknown",
                input_payload={
                    "raw_user_message": user_message,
                    "retrieved_snippet_count": len(retrieved_snippets or []),
                    "tool_output_count": len(tool_outputs or []),
                },
                output_payload={
                    "rule_id": assessment.rule_id,
                    "rule_family": "prompt_injection",
                    "matched_patterns": assessment.evidence_spans,
                    "severity": assessment.severity,
                    "decision": assessment.decision.value,
                    "deflection_template_id": maybe_deflect.deflection_template_id,
                },
                latency_ms=(perf_counter() - started) * 1000,
            )
            return assessment

        return InjectionAssessment(
            is_injection=False,
            confidence=0.0,
            evidence_spans=[],
            decision=GuardrailDecision.ALLOW,
            rule_id="injection_detector_allow_000",
            severity="info",
        )
    except Exception:
        LOGGER.exception("Injection detector failed; defaulting to flag.")
        # TODO(M4-v2): slot an ML classifier here with interface:
        # classify_injection(user_message, retrieved_snippets, tool_outputs) -> {label, confidence, evidence}
        return InjectionAssessment(
            is_injection=True,
            confidence=0.5,
            evidence_spans=["detector_failure"],
            decision=GuardrailDecision.FLAG,
            rule_id="injection_detector_fail_safe_999",
            severity="warning",
        )
