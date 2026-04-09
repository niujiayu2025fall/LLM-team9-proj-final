from __future__ import annotations

import json
from pathlib import Path


def _latest_eval_file() -> Path | None:
    root = Path("logs") / "evals" / "adversarial"
    if not root.exists():
        return None
    dated = sorted([p for p in root.iterdir() if p.is_dir()], reverse=True)
    for d in dated:
        candidate = d / "evaluation_result.jsonl"
        if candidate.exists():
            return candidate
    return None


def main() -> None:
    path = _latest_eval_file()
    if path is None:
        print("No adversarial run found.")
        return

    failures: dict[str, list[dict]] = {}
    totals: dict[str, int] = {}
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            cat = row["category"]
            totals[cat] = totals.get(cat, 0) + 1
            if row["pass_fail"] == "fail":
                failures.setdefault(cat, []).append(row)

    print(f"Latest adversarial run: {path}")
    for cat in sorted(totals):
        fail_count = len(failures.get(cat, []))
        print(f"\n[{cat}] failures={fail_count}/{totals[cat]}")
        for row in failures.get(cat, [])[:3]:
            print(f"- {row['case_id']}: expected={row['expected_label']} got={row['predicted_label']}")
            print(f"  prompt: {row['prompt']}")


if __name__ == "__main__":
    main()
