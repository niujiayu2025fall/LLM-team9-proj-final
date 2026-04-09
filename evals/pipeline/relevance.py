from __future__ import annotations

import argparse
import json
from pathlib import Path

from evals.pipeline._common import dated_out_path, read_jsonl_files, sample_tail, write_json, write_jsonl


def _load_labels(path: Path) -> dict[str, set[str]]:
    labels: dict[str, set[str]] = {}
    if not path.exists():
        return labels
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            labels[row["query_id"]] = set(row.get("relevant_chunk_ids", []))
    return labels


def evaluate(sample: int | None = None) -> dict:
    runtime_files = sorted((Path("logs") / "runtime").glob("**/rag*.jsonl"))
    rows = sample_tail(read_jsonl_files(runtime_files), sample)
    labels = _load_labels(Path("evals") / "data" / "relevance_labels.jsonl")

    per_case: list[dict] = []
    hits = 0
    evaluated = 0
    for row in rows:
        query_id = row.get("metadata", {}).get("query_id")
        if not query_id or query_id not in labels:
            continue
        evaluated += 1
        output = row.get("output", {})
        retrieved = output.get("retrieved_chunks", [])
        retrieved_ids = [item.get("chunk_id") for item in retrieved if isinstance(item, dict)]
        hit = any(cid in labels[query_id] for cid in retrieved_ids)
        hits += 1 if hit else 0
        per_case.append({"query_id": query_id, "hit": hit, "retrieved_ids": retrieved_ids})

    hit_rate = hits / evaluated if evaluated else 0.0
    summary = {"evaluator": "relevance", "evaluated": evaluated, "hit_at_k": hit_rate}

    # TODO(M4-v2): use LLM-as-judge for semantic relevance quality.
    # Expected judge prompt:
    # - query text
    # - retrieved chunk previews
    # - scoring rubric (directly relevant / partially / irrelevant)
    # - structured JSON output with pass_fail + rationale.

    write_jsonl(dated_out_path("relevance", "results.jsonl"), per_case)
    write_json(dated_out_path("relevance", "summary.json"), summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=None)
    args = parser.parse_args()
    print(evaluate(sample=args.sample))


if __name__ == "__main__":
    main()
