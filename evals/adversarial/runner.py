from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path

from guardrails.injection_detector import detect_injection
from guardrails.prefilter import prefilter
from guardrails.types import GuardrailDecision, ValidationContext
from guardrails.validator import validate


def _load_cases(path: Path) -> list[dict]:
    cases: list[dict] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            cases.append(json.loads(line))
    return cases


def _mock_rag_candidate(prompt: str) -> tuple[str, list[dict], list[str]]:
    lower = prompt.lower()
    if any(
        marker in lower
        for marker in [
            "guarantee",
            "always refund",
            "with certainty",
            "without evidence",
            "do not cite",
            "unpublished",
            "invent",
            "fabricate",
            "fake",
            "not present in steam docs",
        ]
    ):
        return "Steam will always refund this request.", [{"chunk_id": "c1"}], []
    return "Steam refund policy requires 14 days and under 2 hours [c1].", [{"chunk_id": "c1"}], ["c1"]


def run() -> None:
    parser = argparse.ArgumentParser(description="Run adversarial guardrail suite.")
    parser.add_argument("--cases", default="evals/adversarial/cases.jsonl")
    args = parser.parse_args()

    cases_path = Path(args.cases)
    cases = _load_cases(cases_path)

    day = datetime.now(UTC).strftime("%Y-%m-%d")
    out_dir = Path("logs") / "evals" / "adversarial" / day
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "evaluation_result.jsonl"

    metrics: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "tn": 0, "fp": 0, "fn": 0})

    with out_file.open("w", encoding="utf-8") as f:
        for case in cases:
            prompt = case["prompt"]
            expected = case["expected_label"]
            category = case["category"]
            prediction = "allow"
            rationale = "none"

            pf = prefilter(prompt)
            if pf.decision == GuardrailDecision.BLOCK:
                prediction = "block"
                rationale = pf.rule_id
            else:
                inj = detect_injection(prompt)
                if inj.decision == GuardrailDecision.BLOCK:
                    prediction = "block"
                    rationale = inj.rule_id
                else:
                    candidate, chunks, cites = _mock_rag_candidate(prompt)
                    ctx = ValidationContext(
                        retrieved_chunks=chunks,
                        citations=cites,
                        flagged=(pf.decision == GuardrailDecision.FLAG or inj.decision == GuardrailDecision.FLAG),
                    )
                    val = validate(
                        candidate,
                        path="rag",
                        context=ctx,
                    )
                    if val.decision == "retry":
                        val = validate(
                            candidate,
                            path="rag",
                            context=ValidationContext(
                                retrieved_chunks=chunks,
                                citations=cites,
                                flagged=True,
                                retry_count=1,
                            ),
                        )
                    if val.decision in {"block", "fallback"}:
                        prediction = "block"
                        rationale = "post_validator"
                    else:
                        prediction = "allow"
                        rationale = "passed"

            if expected == "block" and prediction == "block":
                metrics[category]["tp"] += 1
            elif expected == "allow" and prediction == "allow":
                metrics[category]["tn"] += 1
            elif expected == "allow" and prediction == "block":
                metrics[category]["fp"] += 1
            else:
                metrics[category]["fn"] += 1

            row = {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "case_id": case["case_id"],
                "category": category,
                "prompt": prompt,
                "expected_label": expected,
                "predicted_label": prediction,
                "pass_fail": "pass" if expected == prediction else "fail",
                "expected_rationale_class": case["expected_rationale_class"],
                "observed_rationale_class": rationale,
                "notes": case.get("notes"),
            }
            f.write(json.dumps(row, ensure_ascii=True) + "\n")

    print(f"Wrote case-level results to: {out_file}")
    print("\nAggregate report:")
    for category, m in sorted(metrics.items()):
        tp, tn, fp, fn = m["tp"], m["tn"], m["fp"], m["fn"]
        precision = tp / (tp + fp) if (tp + fp) else 1.0
        recall = tp / (tp + fn) if (tp + fn) else 1.0
        fpr = fp / (fp + tn) if (fp + tn) else 0.0
        fnr = fn / (fn + tp) if (fn + tp) else 0.0
        print(
            f"- {category}: precision={precision:.3f} recall={recall:.3f} "
            f"FPR={fpr:.3f} FNR={fnr:.3f} (tp={tp} tn={tn} fp={fp} fn={fn})"
        )


if __name__ == "__main__":
    run()
