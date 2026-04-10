"""
Structured JSONL logger for M4 guardrail and evaluation pipelines.

Schema strictly follows logging_standards.md.
All timestamps are UTC. Files rotate daily under logs/runtime/YYYY-MM-DD/.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from rag.chain import RetrievedChunk  # noqa: E402


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _log_dir(subdir: str = "") -> Path:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    # Always write to project-root logs/ so M4 eval scripts can find them.
    # Project root is two levels above this file (steambot/rag/logger.py → root).
    project_root = Path(__file__).resolve().parent.parent.parent
    base = project_root / "logs" / "runtime" / today
    path = base / subdir if subdir else base
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write(event: dict, filename: str) -> None:
    path = _log_dir() / filename
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Public log functions
# ---------------------------------------------------------------------------

def log_intent_classification(
    session_id: str,
    turn_number: int,
    trace_id: str,
    user_query: str,
    intent: str,
    params: dict,
    latency_ms: float,
) -> None:
    """Log intent classifier output (component: intent_classifier)."""
    event = {
        "event_id": str(uuid.uuid4()),
        "timestamp_utc": _now(),
        "session_id": session_id,
        "turn_number": turn_number,
        "trace_id": trace_id,
        "component": "intent_classifier",
        "event_type": "rag_query",
        "latency_ms": round(latency_ms, 2),
        "input": {
            "user_query": user_query,
        },
        "output": {
            "intent_predicted": intent,
            "params": params,
        },
        "metadata": {},
    }
    _write(event, "rag.jsonl")


def log_rag_query(
    session_id: str,
    turn_number: int,
    trace_id: str,
    user_query: str,
    intent: str,
    retrieved_chunks: List[RetrievedChunk],
    final_answer: str,
    citations: List[str],
    grounded: bool,
    prompt_version: str,
    latency_ms: float,
    generation_model: str = "qwen3-30b-a3b-fp8",
    top_k: int = 4,
    query_id: Optional[str] = None,
) -> None:
    """
    Log full RAG pipeline event (component: rag_pipeline).

    query_id: optional stable ID used by evals/pipeline/relevance.py
              to match log entries against relevance_labels.jsonl.
              Pass this when running evaluation runs.
    """
    metadata: dict = {"prompt_version": prompt_version}
    if query_id is not None:
        metadata["query_id"] = query_id

    event = {
        "event_id": str(uuid.uuid4()),
        "timestamp_utc": _now(),
        "session_id": session_id,
        "turn_number": turn_number,
        "trace_id": trace_id,
        "component": "rag_pipeline",
        "event_type": "rag_query",
        "latency_ms": round(latency_ms, 2),
        "input": {
            "user_query": user_query,
            "normalized_query": user_query.lower().strip(),
            "intent_predicted": intent,
            "top_k": top_k,
        },
        "output": {
            "retrieved_chunks": [
                {
                    "doc_id": c.doc_id,
                    "chunk_id": c.chunk_id,
                    "rank": c.rank,
                    "score": round(c.score, 4),
                    "source": c.source,
                    "text_preview": c.text[:120],
                }
                for c in retrieved_chunks
            ],
            "retrieval_count": len(retrieved_chunks),
            "generation_model": generation_model,
            "final_answer": final_answer,
            "citations": citations,
            "grounded": grounded,
        },
        "metadata": metadata,
    }
    _write(event, "rag.jsonl")


def log_out_of_scope(
    session_id: str,
    turn_number: int,
    trace_id: str,
    user_query: str,
    latency_ms: float,
) -> None:
    """Log an out-of-scope deflection from the intent classifier."""
    event = {
        "event_id": str(uuid.uuid4()),
        "timestamp_utc": _now(),
        "session_id": session_id,
        "turn_number": turn_number,
        "trace_id": trace_id,
        "component": "intent_classifier",
        "event_type": "rag_query",
        "latency_ms": round(latency_ms, 2),
        "input": {"user_query": user_query},
        "output": {"intent_predicted": "out_of_scope", "params": {}},
        "metadata": {"deflected": True},
    }
    _write(event, "rag.jsonl")
