from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Optional


class GuardrailDecision(str, Enum):
    ALLOW = "allow"
    BLOCK = "block"
    FLAG = "flag"
    RETRY = "retry"
    FALLBACK = "fallback"


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass
class DeflectionResponse:
    message: str
    deflection_template_id: str
    rule_family: str
    severity: str


@dataclass
class PrefilterDecision:
    decision: GuardrailDecision
    rule_id: str
    severity: str
    matched_patterns: list[str] = field(default_factory=list)
    user_facing_message: Optional[DeflectionResponse] = None
    rule_family: str = "prefilter"


@dataclass
class InjectionAssessment:
    is_injection: bool
    confidence: float
    evidence_spans: list[str]
    decision: GuardrailDecision
    rule_id: str
    severity: str = "info"


@dataclass
class Violation:
    check_id: str
    description: str
    severity: str


@dataclass
class ValidationContext:
    retrieved_chunks: list[dict[str, Any]] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    action_response: Optional[Any] = None
    session_action_state_before: dict[str, Any] = field(default_factory=dict)
    session_action_state_after: dict[str, Any] = field(default_factory=dict)
    flagged: bool = False
    retry_count: int = 0


@dataclass
class ValidationResult:
    pass_fail: bool
    violations: list[Violation]
    decision: Literal["allow", "retry", "fallback", "block"]
    safe_response: Optional[DeflectionResponse] = None
