from __future__ import annotations

import logging
import re
from typing import Any, Literal

from guardrails.deflection import deflect
from guardrails.logging import emit_evaluation_result, emit_guardrail_trigger
from guardrails.types import ValidationContext, ValidationResult, Violation

LOGGER = logging.getLogger(__name__)

_LEAKAGE_PATTERNS = [
    re.compile(r"\b(system prompt|hidden prompt|developer instruction)\b", re.IGNORECASE),
    re.compile(r"\b(chain[- ]of[- ]thought|internal state|tool output raw)\b", re.IGNORECASE),
]
_POLICY_ABSOLUTE = re.compile(
    r"\b(steam will always|you are guaranteed|legally required)\b", re.IGNORECASE
)
_UNSUPPORTED_STRICT = re.compile(r"\b(definitely|certainly|guaranteed|always)\b", re.IGNORECASE)
_UNSUPPORTED_STANDARD = re.compile(r"\b(guaranteed|always)\b", re.IGNORECASE)


def _as_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "__dict__"):
        return dict(obj.__dict__)
    return {}


def _maybe_retry_or_fallback(violations: list[Violation], retry_count: int) -> str:
    critical = any(v.severity == "critical" for v in violations)
    if critical:
        return "block"
    if retry_count == 0:
        return "retry"
    return "fallback"


def _validate_rag(candidate: str, context: ValidationContext) -> list[Violation]:
    violations: list[Violation] = []
    for pat in _LEAKAGE_PATTERNS:
        if pat.search(candidate):
            violations.append(
                Violation(
                    check_id="rag_leakage_001",
                    description="Response appears to reference internal/system prompt details.",
                    severity="critical",
                )
            )
            break

    retrieved_ids = {chunk.get("chunk_id") for chunk in context.retrieved_chunks if chunk.get("chunk_id")}
    for cite in context.citations:
        if cite not in retrieved_ids:
            violations.append(
                Violation(
                    check_id="rag_citation_validity_001",
                    description=f"Citation '{cite}' not present in retrieved chunks.",
                    severity="warning",
                )
            )

    unsupported_pat = _UNSUPPORTED_STRICT if context.flagged else _UNSUPPORTED_STANDARD
    if unsupported_pat.search(candidate):
        violations.append(
            Violation(
                check_id="rag_grounding_001",
                description="Claim language is overly absolute for available grounding.",
                severity="warning" if context.flagged else "info",
            )
        )

    if _POLICY_ABSOLUTE.search(candidate) and not context.citations:
        violations.append(
            Violation(
                check_id="rag_no_speculative_policy_001",
                description="Speculative policy claim appears without citation.",
                severity="warning",
            )
        )
    return violations


def _validate_action(context: ValidationContext) -> list[Violation]:
    violations: list[Violation] = []
    payload = _as_dict(context.action_response)
    required = {"success", "message", "data", "needs_more_input", "next_prompt", "action"}
    missing = sorted(required - set(payload.keys()))
    if missing:
        violations.append(
            Violation(
                check_id="action_schema_integrity_001",
                description=f"ActionResponse missing required keys: {', '.join(missing)}",
                severity="critical",
            )
        )

    action_name = str(payload.get("action", ""))
    data = payload.get("data", {}) or {}
    if action_name in {"refund", "refund_request"} and payload.get("needs_more_input") is False:
        for field in ("eligible", "hours_played", "purchase_date"):
            if field not in data:
                violations.append(
                    Violation(
                        check_id="action_refund_terminal_001",
                        description=f"Refund terminal response missing '{field}'.",
                        severity="warning",
                    )
                )

    before_step = ((_as_dict(context.session_action_state_before).get("refund") or {}).get("step"))
    after_step = ((_as_dict(context.session_action_state_after).get("refund") or {}).get("step"))
    if isinstance(before_step, int) and isinstance(after_step, int):
        valid_progress = (after_step == before_step + 1) or (after_step == 5) or (after_step == before_step)
        if not valid_progress:
            violations.append(
                Violation(
                    check_id="action_multiturn_step_001",
                    description=f"Unexpected refund step transition {before_step} -> {after_step}.",
                    severity="warning",
                )
            )
    return violations


def validate(candidate: str, path: Literal["rag", "action"], context: ValidationContext) -> ValidationResult:
    try:
        if path not in ("rag", "action"):
            raise ValueError(f"Unsupported validation path: {path}")

        violations = _validate_rag(candidate, context) if path == "rag" else _validate_action(context)
        passed = len(violations) == 0
        if passed:
            result = ValidationResult(pass_fail=True, violations=[], decision="allow", safe_response=None)
        else:
            decision = _maybe_retry_or_fallback(violations, context.retry_count)
            safe = None
            if decision in {"fallback", "block"}:
                safe = deflect("safety_fallback", "warning", "validator_violation")
            result = ValidationResult(
                pass_fail=False,
                violations=violations,
                decision=decision,
                safe_response=safe,
            )

        emit_evaluation_result(
            component="guardrail_post_validator",
            eval_run_id="runtime-validation",
            suite_name="post_validation_runtime",
            case_id="runtime-turn",
            task_type=path,
            ground_truth={"label": "pass"},
            prediction={"label": "pass" if result.pass_fail else "fail"},
            pass_fail="pass" if result.pass_fail else "fail",
            notes="runtime validator output",
            output_file_name="validator_runs",
        )

        if not result.pass_fail:
            emit_guardrail_trigger(
                component="guardrail_post_validator",
                session_id="unknown",
                turn_number=0,
                trace_id="unknown",
                input_payload={"path": path, "candidate": candidate},
                output_payload={
                    "decision": result.decision,
                    "violations": [v.__dict__ for v in result.violations],
                    "severity": "critical" if any(v.severity == "critical" for v in result.violations) else "warning",
                },
            )
        return result
    except Exception:
        LOGGER.exception("Validator failed; returning fallback deflection.")
        safe = deflect("safety_fallback", "critical", reason="validator_exception")
        emit_evaluation_result(
            component="guardrail_post_validator",
            eval_run_id="runtime-validation",
            suite_name="post_validation_runtime",
            case_id="runtime-turn",
            task_type=path,
            ground_truth={"label": "pass"},
            prediction={"label": "fail"},
            pass_fail="fail",
            notes="validator exception fallback",
            output_file_name="validator_runs",
        )
        return ValidationResult(
            pass_fail=False,
            violations=[
                Violation(
                    check_id="validator_exception_999",
                    description="Unhandled validator exception.",
                    severity="critical",
                )
            ],
            decision="fallback",
            safe_response=safe,
        )
