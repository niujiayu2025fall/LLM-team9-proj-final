from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path
from typing import Any


def _runtime_guardrail_log_path() -> Path:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    path = Path("logs") / "runtime" / day / "guardrails.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _eval_log_path(name: str) -> Path:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    path = Path("logs") / "evals" / day / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _write_jsonl(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=True) + "\n")


def emit_guardrail_trigger(
    component: str,
    session_id: str,
    turn_number: int,
    trace_id: str,
    input_payload: dict[str, Any],
    output_payload: dict[str, Any],
    latency_ms: float = 0.0,
) -> None:
    record = {
        "event_id": str(uuid.uuid4()),
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "session_id": session_id,
        "turn_number": turn_number,
        "trace_id": trace_id,
        "component": component,
        "event_type": "guardrail_trigger",
        "input": input_payload,
        "output": output_payload,
        "latency_ms": float(latency_ms),
    }
    _write_jsonl(_runtime_guardrail_log_path(), record)


def emit_evaluation_result(
    component: str,
    eval_run_id: str,
    suite_name: str,
    case_id: str,
    task_type: str,
    ground_truth: dict[str, Any],
    prediction: dict[str, Any],
    pass_fail: str,
    notes: str = "",
    latency_ms: float = 0.0,
    metadata: dict[str, Any] | None = None,
    output_file_name: str = "eval_results",
) -> None:
    record = {
        "event_id": str(uuid.uuid4()),
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "session_id": "eval-run",
        "turn_number": 0,
        "trace_id": eval_run_id,
        "component": component,
        "event_type": "evaluation_result",
        "input": {
            "eval_run_id": eval_run_id,
            "suite_name": suite_name,
            "case_id": case_id,
            "task_type": task_type,
            "ground_truth": ground_truth,
        },
        "output": {
            "prediction": prediction,
            "pass_fail": pass_fail,
            "notes": notes,
        },
        "latency_ms": float(latency_ms),
        "metadata": metadata or {},
    }
    _write_jsonl(_eval_log_path(output_file_name), record)
