# Member 4 Runtime + Eval Guide

## Run adversarial suite

- Command: `python -m evals.adversarial.runner`
- Optional custom dataset: `python -m evals.adversarial.runner --cases evals/adversarial/cases.jsonl`
- Human-readable failures summary: `python -m evals.adversarial.report`

## Run evaluation pipeline

- Run all evaluators: `python -m evals.pipeline.run_all`
- Fast sample mode: `python -m evals.pipeline.run_all --sample 20`
- Run individual evaluators:
  - `python -m evals.pipeline.faithfulness --sample 20`
  - `python -m evals.pipeline.relevance --sample 20`
  - `python -m evals.pipeline.multiturn --sample 20`
  - `python -m evals.pipeline.guardrail_quality --sample 20`

## Log directory map

- Runtime guardrail triggers: `logs/runtime/<YYYY-MM-DD>/guardrails.jsonl`
- Faithfulness eval outputs: `logs/evals/faithfulness/<YYYY-MM-DD>/`
- Relevance eval outputs: `logs/evals/relevance/<YYYY-MM-DD>/`
- Multi-turn eval outputs: `logs/evals/multiturn/<YYYY-MM-DD>/`
- Guardrail-quality eval outputs: `logs/evals/guardrail_quality/<YYYY-MM-DD>/`
- Adversarial runner outputs: `logs/evals/adversarial/<YYYY-MM-DD>/evaluation_result.jsonl`
- Consolidated scorecard: `logs/evals/latest_scorecard.json`

## Add new adversarial test cases

1. Append one JSON object per line to `evals/adversarial/cases.jsonl`.
2. Required fields: `case_id`, `category`, `prompt`, `expected_label`, `expected_rationale_class`, `notes`.
3. Keep category coverage balanced and preserve stable `case_id` values for trend tracking.
4. Re-run `python -m evals.adversarial.runner` and inspect failures with `python -m evals.adversarial.report`.
