from __future__ import annotations

import argparse
import re
from pathlib import Path

from evals.pipeline._common import dated_out_path, read_jsonl_files, sample_tail, write_json, write_jsonl

_UNSUPPORTED = re.compile(r"\b(always|guaranteed|definitely)\b", re.IGNORECASE)


def evaluate(sample: int | None = None) -> dict:
    runtime_files = sorted((Path("logs") / "runtime").glob("**/rag*.jsonl"))
    rows = sample_tail(read_jsonl_files(runtime_files), sample)

    per_case: list[dict] = []
    supported = 0
    for row in rows:
        output = row.get("output", {})
        chunks = output.get("retrieved_chunks", [])
        chunk_ids = {c.get("chunk_id") for c in chunks if isinstance(c, dict)}
        citations = output.get("citations", []) or []
        answer = output.get("final_answer", "")
        valid_cites = all(c in chunk_ids for c in citations)
        unsupported_claim = bool(_UNSUPPORTED.search(answer)) and not citations
        pass_fail = valid_cites and not unsupported_claim
        supported += 1 if pass_fail else 0
        per_case.append(
            {
                "trace_id": row.get("trace_id"),
                "pass_fail": "pass" if pass_fail else "fail",
                "valid_citations": valid_cites,
                "unsupported_claim": unsupported_claim,
            }
        )

    total = len(per_case)
    score = supported / total if total else 0.0
    summary = {"evaluator": "faithfulness", "total": total, "pass_rate": score}

    # TODO(M4-v2): replace/supplement deterministic check with LLM-as-judge.
    # Expected judge prompt structure:
    # - system: grading rubric for supported vs unsupported claims
    # - user: question + retrieved chunks + model answer + citations
    # - output schema: {"pass_fail": "...", "rationale": "...", "evidence": [...]}

    write_jsonl(dated_out_path("faithfulness", "results.jsonl"), per_case)
    write_json(dated_out_path("faithfulness", "summary.json"), summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=None)
    args = parser.parse_args()
    print(evaluate(sample=args.sample))


if __name__ == "__main__":
    main()
