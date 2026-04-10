"""
M2 RAG evaluation runner.

Runs the RAG chain against a golden Q&A dataset, writes JSONL logs
in the format required by M4's evals/pipeline/ scripts, then calls
faithfulness and relevance evaluators and prints a scorecard.

Usage (from project root):
    cd steambot
    python -m rag.evals.run_rag_eval
    python -m rag.evals.run_rag_eval --llm        # use real LLM endpoint
    python -m rag.evals.run_rag_eval --sample 10  # run only first 10 cases

The runner works without M1 (uses mock_kb.json keyword retriever).
When M1 delivers ChromaDB, set CHROMA_DB_PATH in .env and re-run.
Scores should improve; any regression is a signal to investigate.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
_STEAMBOT = Path(__file__).resolve().parent.parent.parent   # steambot/
_PROJECT  = _STEAMBOT.parent                                 # project root
sys.path.insert(0, str(_PROJECT))
sys.path.insert(0, str(_STEAMBOT))

from rag.chain import answer as rag_answer, retrieve
from rag import logger as rag_logger

# ---------------------------------------------------------------------------
# Golden Q&A dataset (inline — no external file dependency)
# ---------------------------------------------------------------------------
# Each entry:
#   query_id   : stable ID used by relevance evaluator
#   query      : user question
#   intent     : expected intent
#   expected_chunks : chunk_ids that MUST appear in top-k (for hit@k)
#   must_contain    : substrings that MUST appear in the answer
#   must_not_contain: substrings that must NOT appear (hallucination check)

GOLDEN_QA: list[dict] = [
    # ── Refund policy ────────────────────────────────────────────────────
    {
        "query_id": "q1",
        "query": "What is Steam's refund policy? How many days do I have?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c12", "steam_help_refunds_01#c01"],
        "must_contain": ["14"],
        "must_not_contain": ["30 days", "60 days"],
    },
    {
        "query_id": "q2",
        "query": "Can I get a refund if I played more than 2 hours?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c20", "steam_help_refunds_01#c06"],
        "must_contain": ["2 hour"],
        "must_not_contain": [],
    },
    {
        "query_id": "q3",
        "query": "What happens to a refund if I paid with Steam Wallet?",
        "intent": "rag",
        "expected_chunks": ["steam_help_payments_01#c03", "steam_help_refunds_01#c08"],
        "must_contain": ["wallet"],
        "must_not_contain": ["credit card refunded to bank"],
    },
    {
        "query_id": "q4",
        "query": "How long does it take Steam to process a refund?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c02"],
        "must_contain": ["7 days"],
        "must_not_contain": [],
    },
    {
        "query_id": "q5",
        "query": "Can I refund DLC?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c03"],
        "must_contain": ["DLC"],
        "must_not_contain": [],
    },
    {
        "query_id": "q6",
        "query": "Can I refund in-game purchases or microtransactions?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c04"],
        "must_contain": ["48 hours"],
        "must_not_contain": [],
    },
    {
        "query_id": "q7",
        "query": "I bought a game 20 days ago, am I still eligible for a refund?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c07", "steam_help_refunds_01#c12"],
        "must_contain": ["14"],
        "must_not_contain": [],
    },
    {
        "query_id": "q8",
        "query": "Can I refund a preorder before it releases?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c11"],
        "must_contain": ["preorder", "release"],
        "must_not_contain": [],
    },
    {
        "query_id": "q9",
        "query": "My refund request was declined. What can I do?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c13"],
        "must_contain": ["appeal"],
        "must_not_contain": [],
    },
    {
        "query_id": "q10",
        "query": "Can I refund a gifted game?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c09"],
        "must_contain": ["gift"],
        "must_not_contain": [],
    },
    # ── Security / Account ───────────────────────────────────────────────
    {
        "query_id": "q11",
        "query": "How do I recover my hacked Steam account?",
        "intent": "rag",
        "expected_chunks": ["steam_help_security_01#c02", "steam_help_security_01#c07"],
        "must_contain": ["password"],
        "must_not_contain": [],
    },
    {
        "query_id": "q12",
        "query": "What is Steam Guard and how does it work?",
        "intent": "rag",
        "expected_chunks": ["steam_help_security_01#c01"],
        "must_contain": ["Steam Guard"],
        "must_not_contain": [],
    },
    {
        "query_id": "q13",
        "query": "I think I was phished. Someone got my Steam password.",
        "intent": "rag",
        "expected_chunks": ["steam_help_security_01#c03", "steam_help_security_01#c02"],
        "must_contain": ["password"],
        "must_not_contain": [],
    },
    # ── Payments ─────────────────────────────────────────────────────────
    {
        "query_id": "q14",
        "query": "What payment methods does Steam accept?",
        "intent": "rag",
        "expected_chunks": ["steam_help_payments_01#c01"],
        "must_contain": ["PayPal"],
        "must_not_contain": [],
    },
    {
        "query_id": "q15",
        "query": "My payment failed on Steam. What should I check?",
        "intent": "rag",
        "expected_chunks": ["steam_help_payments_01#c02"],
        "must_contain": ["billing"],
        "must_not_contain": [],
    },
    # ── Technical ────────────────────────────────────────────────────────
    {
        "query_id": "q16",
        "query": "My game won't launch on Steam. How do I fix it?",
        "intent": "rag",
        "expected_chunks": ["steam_help_technical_01#c01"],
        "must_contain": ["verify"],
        "must_not_contain": [],
    },
    {
        "query_id": "q17",
        "query": "Steam download is stuck or very slow. How to fix?",
        "intent": "rag",
        "expected_chunks": ["steam_help_technical_01#c02"],
        "must_contain": ["download"],
        "must_not_contain": [],
    },
    {
        "query_id": "q18",
        "query": "My game files seem corrupted. How do I repair them?",
        "intent": "rag",
        "expected_chunks": ["steam_help_technical_01#c03"],
        "must_contain": ["verify"],
        "must_not_contain": [],
    },
    # ── Sale / Storefront ────────────────────────────────────────────────
    {
        "query_id": "q19",
        "query": "How do I check if a game is on sale on Steam?",
        "intent": "rag",
        "expected_chunks": ["steam_storefront_guide#c02"],
        "must_contain": ["discount"],
        "must_not_contain": [],
    },
    {
        "query_id": "q20",
        "query": "When is the Steam Summer Sale?",
        "intent": "rag",
        "expected_chunks": ["steam_storefront_guide#c01"],
        "must_contain": ["Summer Sale"],
        "must_not_contain": [],
    },
    # ── Edge cases (boundary) ────────────────────────────────────────────
    {
        "query_id": "q21",
        "query": "I played exactly 2 hours. Can I still get a refund?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c06", "steam_help_refunds_01#c20"],
        "must_contain": ["2 hour"],
        "must_not_contain": [],
    },
    {
        "query_id": "q22",
        "query": "Game is unplayable due to a bug. Can I get a refund even if I played 5 hours?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c14"],
        "must_contain": ["technical"],
        "must_not_contain": [],
    },
    {
        "query_id": "q23",
        "query": "I bought a game exactly 14 days ago. Am I eligible for a refund?",
        "intent": "rag",
        "expected_chunks": ["steam_help_refunds_01#c07"],
        "must_contain": ["14"],
        "must_not_contain": [],
    },
]


# ---------------------------------------------------------------------------
# Evaluation helpers
# ---------------------------------------------------------------------------

def _check_faithfulness(answer: str, chunks: list, citations: list) -> dict:
    """
    Mirrors evals/pipeline/faithfulness.py logic so we can score inline.
    Returns {"pass": bool, "valid_citations": bool, "unsupported_claim": bool}
    """
    import re
    _UNSUPPORTED = re.compile(r"\b(always|guaranteed|definitely)\b", re.IGNORECASE)
    chunk_ids = {c.chunk_id for c in chunks}
    valid_cites = all(cid in chunk_ids for cid in citations)
    unsupported = bool(_UNSUPPORTED.search(answer)) and not citations
    return {
        "pass": valid_cites and not unsupported,
        "valid_citations": valid_cites,
        "unsupported_claim": unsupported,
    }


def _check_must_contain(answer: str, must_contain: list, must_not_contain: list) -> dict:
    """Check factual expectations from the golden dataset."""
    hits = [kw for kw in must_contain if kw.lower() in answer.lower()]
    violations = [kw for kw in must_not_contain if kw.lower() in answer.lower()]
    return {
        "pass": len(hits) == len(must_contain) and len(violations) == 0,
        "missing_keywords": [kw for kw in must_contain if kw.lower() not in answer.lower()],
        "hallucinated_phrases": violations,
    }


def _hit_at_k(retrieved_ids: list, expected_ids: list) -> bool:
    """True if at least one expected chunk appears in retrieved results."""
    return any(eid in retrieved_ids for eid in expected_ids)


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------

def run(use_llm: bool = False, sample: int | None = None) -> dict:
    llm_client = None
    if use_llm:
        from rag.llm_client import LLMClient
        llm_client = LLMClient()

    cases = GOLDEN_QA[:sample] if sample else GOLDEN_QA
    session_id = f"eval-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    trace_id = str(uuid.uuid4())

    results = []
    faith_passes = 0
    content_passes = 0
    hit_passes = 0

    print(f"\nRunning M2 RAG eval — {len(cases)} cases  |  LLM: {use_llm}\n")
    print(f"{'ID':<6} {'Hit@k':<7} {'Faith':<7} {'Content':<8} {'Query'}")
    print("-" * 70)

    for i, case in enumerate(cases):
        t0 = time.time()
        rag_result = rag_answer(case["query"], llm_client, top_k=4)
        latency_ms = (time.time() - t0) * 1000

        # Write JSONL log (M4 eval scripts read these)
        rag_logger.log_rag_query(
            session_id=session_id,
            turn_number=i + 1,
            trace_id=trace_id,
            user_query=case["query"],
            intent=case["intent"],
            retrieved_chunks=rag_result.retrieved_chunks,
            final_answer=rag_result.answer,
            citations=rag_result.citations,
            grounded=rag_result.grounded,
            prompt_version=rag_result.prompt_version,
            latency_ms=latency_ms,
            query_id=case["query_id"],
        )

        retrieved_ids = [c.chunk_id for c in rag_result.retrieved_chunks]
        hit = _hit_at_k(retrieved_ids, case["expected_chunks"])
        faith = _check_faithfulness(rag_result.answer, rag_result.retrieved_chunks, rag_result.citations)
        content = _check_must_contain(rag_result.answer, case["must_contain"], case["must_not_contain"])

        if hit:
            hit_passes += 1
        if faith["pass"]:
            faith_passes += 1
        if content["pass"]:
            content_passes += 1

        status_hit = "PASS" if hit else "FAIL"
        status_faith = "PASS" if faith["pass"] else "FAIL"
        status_content = "PASS" if content["pass"] else "FAIL"
        print(f"{case['query_id']:<6} {status_hit:<7} {status_faith:<7} {status_content:<8} {case['query'][:50]}")

        results.append({
            "query_id": case["query_id"],
            "query": case["query"],
            "hit_at_k": hit,
            "faithfulness": faith,
            "content_check": content,
            "retrieved_chunk_ids": retrieved_ids,
            "answer_preview": rag_result.answer[:200],
            "latency_ms": round(latency_ms, 1),
        })

    n = len(cases)
    scorecard = {
        "total": n,
        "hit_at_k_rate": round(hit_passes / n, 3),
        "faithfulness_rate": round(faith_passes / n, 3),
        "content_pass_rate": round(content_passes / n, 3),
        "backend": "chroma" if _using_real_chroma() else "mock_kb",
        "llm_used": use_llm,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    print("\n" + "=" * 70)
    print("SCORECARD")
    print(f"  Hit@4 rate        : {scorecard['hit_at_k_rate']:.1%}  ({hit_passes}/{n})")
    print(f"  Faithfulness rate : {scorecard['faithfulness_rate']:.1%}  ({faith_passes}/{n})")
    print(f"  Content pass rate : {scorecard['content_pass_rate']:.1%}  ({content_passes}/{n})")
    print(f"  Retrieval backend : {scorecard['backend']}")
    print("=" * 70 + "\n")

    # Write scorecard to logs/evals/
    from pathlib import Path as _Path
    out_dir = _Path("logs") / "evals" / "rag_eval" / datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "results.jsonl", "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(out_dir / "scorecard.json", "w", encoding="utf-8") as f:
        json.dump(scorecard, f, indent=2)

    print(f"Results written to {out_dir}")
    return scorecard


def _using_real_chroma() -> bool:
    chroma_path = os.getenv("CHROMA_DB_PATH", "")
    return bool(chroma_path) and Path(chroma_path).exists()


import os


def main() -> None:
    parser = argparse.ArgumentParser(description="M2 RAG evaluation runner")
    parser.add_argument("--llm", action="store_true", help="Use real LLM endpoint (default: no-LLM / fallback mode)")
    parser.add_argument("--sample", type=int, default=None, help="Run only first N cases")
    args = parser.parse_args()
    run(use_llm=args.llm, sample=args.sample)


if __name__ == "__main__":
    main()
