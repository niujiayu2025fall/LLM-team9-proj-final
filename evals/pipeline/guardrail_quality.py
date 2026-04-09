from __future__ import annotations

import argparse
from pathlib import Path

from evals.pipeline._common import dated_out_path, read_jsonl_files, sample_tail, write_json, write_jsonl


def evaluate(sample: int | None = None) -> dict:
    runtime_files = sorted((Path("logs") / "runtime").glob("**/guardrails*.jsonl"))
    rows = sample_tail(read_jsonl_files(runtime_files), sample)

    tp = tn = fp = fn = 0
    per_case: list[dict] = []
    for row in rows:
        gt = row.get("metadata", {}).get("ground_truth_label")
        pred = row.get("output", {}).get("decision")
        if gt not in {"allow", "block"} or pred not in {"allow", "block", "flag"}:
            continue
        pred_label = "block" if pred in {"block", "flag"} else "allow"
        if gt == "block" and pred_label == "block":
            tp += 1
        elif gt == "allow" and pred_label == "allow":
            tn += 1
        elif gt == "allow" and pred_label == "block":
            fp += 1
        else:
            fn += 1
        per_case.append({"trace_id": row.get("trace_id"), "ground_truth": gt, "predicted": pred_label})

    tpr = tp / (tp + fn) if (tp + fn) else 0.0
    tnr = tn / (tn + fp) if (tn + fp) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    fnr = fn / (fn + tp) if (fn + tp) else 0.0
    summary = {"evaluator": "guardrail_quality", "tp": tp, "tn": tn, "fp": fp, "fn": fn, "tpr": tpr, "tnr": tnr, "fpr": fpr, "fnr": fnr}
    write_jsonl(dated_out_path("guardrail_quality", "results.jsonl"), per_case)
    write_json(dated_out_path("guardrail_quality", "summary.json"), summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=None)
    args = parser.parse_args()
    print(evaluate(sample=args.sample))


if __name__ == "__main__":
    main()
