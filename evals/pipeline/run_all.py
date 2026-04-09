from __future__ import annotations

import argparse
import json
from pathlib import Path

from evals.pipeline.faithfulness import evaluate as faithfulness_eval
from evals.pipeline.relevance import evaluate as relevance_eval
from evals.pipeline.multiturn import evaluate as multiturn_eval
from evals.pipeline.guardrail_quality import evaluate as guardrail_eval


def run_all(sample: int | None = None) -> dict:
    faithfulness = faithfulness_eval(sample=sample)
    relevance = relevance_eval(sample=sample)
    multiturn = multiturn_eval(sample=sample)
    guardrail_quality = guardrail_eval(sample=sample)

    scorecard = {
        "faithfulness": faithfulness,
        "relevance": relevance,
        "multiturn": multiturn,
        "guardrail_quality": guardrail_quality,
    }
    Path("logs/evals").mkdir(parents=True, exist_ok=True)
    with Path("logs/evals/latest_scorecard.json").open("w", encoding="utf-8") as f:
        json.dump(scorecard, f, ensure_ascii=True, indent=2)
    return scorecard


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=None)
    args = parser.parse_args()
    scorecard = run_all(sample=args.sample)
    print("Consolidated scorecard:")
    print(json.dumps(scorecard, indent=2))


if __name__ == "__main__":
    main()
