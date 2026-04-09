from __future__ import annotations

import argparse
from pathlib import Path

from evals.pipeline._common import dated_out_path, read_jsonl_files, sample_tail, write_json, write_jsonl


def evaluate(sample: int | None = None) -> dict:
    runtime_files = sorted((Path("logs") / "runtime").glob("**/actions*.jsonl"))
    rows = sample_tail(read_jsonl_files(runtime_files), sample)

    per_case: list[dict] = []
    valid = 0
    for row in rows:
        before = row.get("input", {}).get("session_action_state_before", {}).get("refund", {})
        after = row.get("output", {}).get("session_action_state_after", {}).get("refund", {})
        b_step = before.get("step")
        a_step = after.get("step")
        if isinstance(b_step, int) and isinstance(a_step, int):
            ok = (a_step == b_step + 1) or (a_step == 5) or (a_step == b_step)
        else:
            ok = True
        if ok:
            valid += 1
        per_case.append({"trace_id": row.get("trace_id"), "before_step": b_step, "after_step": a_step, "valid": ok})

    total = len(per_case)
    score = valid / total if total else 0.0
    summary = {"evaluator": "multiturn", "total": total, "valid_transition_rate": score}
    write_jsonl(dated_out_path("multiturn", "results.jsonl"), per_case)
    write_json(dated_out_path("multiturn", "summary.json"), summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=None)
    args = parser.parse_args()
    print(evaluate(sample=args.sample))


if __name__ == "__main__":
    main()
