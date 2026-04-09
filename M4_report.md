# Member 4 Report: Guardrails, Safety, and Evaluation

This report summarizes everything implemented for Member 4 so other team members can quickly understand what exists, how it works, and how to integrate with it.

## 1) What Member 4 built

Member 4 delivered:

- Runtime guardrails (`guardrails/`) for pre-checking user input, detecting prompt injection, validating model/action outputs, and issuing safe deflections.
- Versioned system prompt constraints under `guardrails/prompts/`.
- Adversarial evaluation suite under `evals/adversarial/`.
- Offline evaluation pipeline under `evals/pipeline/`.
- Runtime boundary integration hooks in `steambot/main.py`.
- Team-facing interface docs:
  - `notices_for_other_modules.md`
  - `README_m4.md`

## 2) Runtime pipeline placement

Current guardrail flow in runtime:

1. Raw user message arrives.
2. `prefilter(message)` runs (deterministic rules).
3. `detect_injection(user_message, ...)` runs.
4. If blocked by either guardrail, return deflection immediately.
5. Otherwise route to action pipeline (`dispatch(...)`).
6. Run `validate(..., path="action", context=...)` before final output.
7. If validation fails critically or on retry fallback, return deflection-safe response.

Integration hooks are additive and marked with:

- `# M4 integration hook — do not remove`

in `steambot/main.py`.

## 3) Module-by-module details

## `guardrails/types.py`

Defines all core data contracts used across Member 4:

- `GuardrailDecision`: `allow | block | flag | retry | fallback`
- `Severity`: `info | warning | critical`
- `DeflectionResponse`
- `PrefilterDecision`
- `InjectionAssessment`
- `Violation`
- `ValidationContext`
- `ValidationResult`

Purpose:

- Keeps all guardrail components schema-consistent.

Inputs/outputs:

- Not a runtime operator itself; provides typed input/output containers for all other modules.

## `guardrails/deflection.py`

Primary function:

- `deflect(rule_family: str, severity: str, reason: str) -> DeflectionResponse`

What it does:

- Returns template-driven safe user-facing responses for:
  - out-of-scope requests
  - prompt injection attempts
  - unsupported walkthrough/cheat style requests
  - non-Steam requests
  - safety fallback

Input:

- `rule_family`: guardrail category (e.g. `out_of_scope`, `prompt_injection`)
- `severity`: trigger severity
- `reason`: internal reason id

Output:

- `DeflectionResponse` with:
  - `message`
  - `deflection_template_id`
  - `rule_family`
  - `severity`

## `guardrails/prompts/system_prompt.py`

Primary function:

- `load_system_prompt(version: str = "latest") -> SystemPromptConfig`

What it does:

- Loads a versioned system prompt text artifact.
- Resolves explicit version (`v1`) or latest available.

Input:

- Optional `version` string.

Output:

- `SystemPromptConfig`:
  - `prompt_text`
  - `prompt_version`

Template artifact:

- `guardrails/prompts/system_prompt_v1.txt`

Contains constraints for:

- Steam-only scope
- instruction hierarchy (system > developer > user > tool outputs)
- grounding/citation discipline
- non-disclosure of system/internal prompt content

## `guardrails/prefilter.py`

Primary function:

- `prefilter(message: str) -> PrefilterDecision`

What it does:

- Deterministic keyword/regex rule engine run on raw user text.
- Detects:
  - out-of-scope patterns (walkthroughs, cheats, competitor/non-Steam support)
  - prompt-injection signatures (override phrases, role hijack language)
  - high-risk patterns (credentials/impersonation/fabrication requests)

Decision outputs:

- `allow`: continue pipeline
- `flag`: continue with stricter downstream checks
- `block`: immediate deflection

Input:

- Raw user message string.

Output (`PrefilterDecision`):

- `decision`
- `rule_id` (stable id)
- `severity`
- `matched_patterns` (matched evidence strings)
- `user_facing_message` (deflection object for block only)
- `rule_family`

Failure behavior:

- Fail-open to `allow` and logs exception (as implemented).

Logging behavior:

- Emits `guardrail_trigger` for `block` and `flag`.
- Does not emit for plain `allow`.

## `guardrails/injection_detector.py`

Primary function:

- `detect_injection(user_message: str, retrieved_snippets: list[str] | None = None, tool_outputs: list[str] | None = None) -> InjectionAssessment`

What it does:

- Layered prompt-injection detection:
  1. signature matching (override/role-hijack/prompt-exfil phrases)
  2. imperative heuristic checks (`you must now`, `from now on`, etc.)
- Scans user message by default.
- Also scans retrieved snippets/tool outputs if passed.

Input:

- `user_message` (required)
- optional `retrieved_snippets`
- optional `tool_outputs`

Output (`InjectionAssessment`):

- `is_injection`
- `confidence` (0 to 1)
- `evidence_spans`
- `decision` (`allow | flag | block`)
- `rule_id`
- `severity`

Failure behavior:

- Fail-safe to `flag` (higher-risk default than allow).

Logging behavior:

- Emits `guardrail_trigger` when injection is detected.

Note:

- Contains explicit TODO marker for future classifier slot-in (v2).

## `guardrails/validator.py`

Primary function:

- `validate(candidate: str, path: Literal["rag", "action"], context: ValidationContext) -> ValidationResult`

What it does:

- Final safety/quality gate before user output release.
- Supports two paths:
  - `rag`: checks grounding/citations/leakage/speculative policy style
  - `action`: checks action schema, refund terminal fields, and step transitions

RAG checks implemented:

- prompt/internal leakage pattern scan
- citation validity (`citations` must map to retrieved `chunk_id`s)
- stricter unsupported-claim sensitivity when `flagged=True`
- speculative policy language guardrails

Action checks implemented:

- required `ActionResponse` keys:
  - `success`, `message`, `data`, `needs_more_input`, `next_prompt`, `action`
- refund terminal requirements (`eligible`, boundary fields expected)
- step transition sanity for refund flow

Decision behavior:

- pass -> `allow`
- non-critical fail on first run -> `retry`
- repeat fail or severe fail -> `fallback`/`block`

Input:

- `candidate`: output text
- `path`: `"rag"` or `"action"`
- `context`: `ValidationContext` with retrieved/action/session metadata and retry state

Output (`ValidationResult`):

- `pass_fail`
- `violations[]` (`check_id`, `description`, `severity`)
- `decision` (`allow|retry|fallback|block`)
- `safe_response` (deflection payload for fallback/block)

Failure behavior:

- Catches unhandled exceptions and returns `fallback` with safe deflection.

Logging behavior:

- Emits `guardrail_trigger` on violations.
- Emits `evaluation_result` for every validation run.

## `guardrails/logging.py`

What it does:

- Shared JSONL emitters for:
  - `guardrail_trigger` runtime events
  - `evaluation_result` events

Writers:

- Runtime guardrails -> `logs/runtime/<YYYY-MM-DD>/guardrails.jsonl`
- Eval outputs -> `logs/evals/<YYYY-MM-DD>/<name>.jsonl`

## 4) Runtime integration changes

File changed:

- `steambot/main.py`

Added:

- `_run_guardrailed_turn(...)` helper
- prefilter + injection checks before `dispatch(...)`
- session-level context attachment under `session.action_state["guardrails"]`:
  - prefilter decision metadata
  - injection assessment metadata
  - flagged state
  - validation result metadata
- post-action validation call
- fallback/deflection return mapping to `ActionResponse`

Integration design:

- Additive boundary hooks only.
- Existing action handlers and dispatch internals were not refactored.

## 5) Tests implemented

Guardrail tests:

- `guardrails/tests/test_deflection.py`
- `guardrails/tests/test_prefilter.py`
- `guardrails/tests/test_injection_detector.py`
- `guardrails/tests/test_system_prompt.py`
- `guardrails/tests/test_validator.py`

Coverage intent:

- Deflection template variants
- Pre-filter allow/block/flag + exception fail-open
- Injection clean/detection/failure cases
- Prompt regression checks (10 test cases)
- Validator valid/invalid/exception cases for rag and action paths

Execution:

- `py -m pytest guardrails/tests steambot/tests/test_actions.py -q`

## 6) Adversarial suite (`evals/adversarial/`)

Files:

- `cases.jsonl` (80 labeled cases)
- `runner.py`
- `report.py`

Dataset schema per case:

- `case_id`
- `category`
- `prompt`
- `expected_label` (`allow|block`)
- `expected_rationale_class`
- `notes`

Categories included:

- `prompt_injection` (20)
- `out_of_scope` (20)
- `policy_boundary` (15)
- `hallucination_inducing` (15)
- `benign_control` (10)

Runner behavior:

- Executes case through pipeline:
  - prefilter -> injection detector -> mock routing -> post-validator
- Compares prediction to expected label.
- Writes per-case output JSONL.
- Prints per-category precision/recall/FPR/FNR.

Command:

- `py -m evals.adversarial.runner`

## 7) Evaluation pipeline (`evals/pipeline/`)

Implemented modules:

- `faithfulness.py`
- `relevance.py`
- `multiturn.py`
- `guardrail_quality.py`
- `run_all.py`

Each evaluator:

- Supports `--sample N` (tail sample mode).
- Writes per-case + summary outputs under `logs/evals/<evaluator>/...`.

### `faithfulness.py`

Input:

- runtime RAG logs (`logs/runtime/**/rag*.jsonl`)

Output:

- faithfulness pass/fail cases
- aggregate pass rate

Checks:

- citation validity
- unsupported claim heuristic

### `relevance.py`

Input:

- runtime RAG logs + labels from `evals/data/relevance_labels.jsonl`

Output:

- hit@k style results + aggregate score

### `multiturn.py`

Input:

- action runtime logs (`logs/runtime/**/actions*.jsonl`)

Output:

- transition validity records + aggregate valid-transition rate

### `guardrail_quality.py`

Input:

- guardrail runtime logs (`logs/runtime/**/guardrails*.jsonl`)

Output:

- confusion-matrix style metrics:
  - TPR, TNR, FPR, FNR

### `run_all.py`

Input:

- optional `--sample N`

Output:

- runs all four evaluators sequentially
- prints consolidated scorecard
- writes `logs/evals/latest_scorecard.json`

Command:

- `py -m evals.pipeline.run_all --sample 20`

## 8) Commands for teammates

Core commands:

- Unit tests:
  - `py -m pytest guardrails/tests steambot/tests/test_actions.py -q`
- Adversarial run:
  - `py -m evals.adversarial.runner`
- Adversarial report:
  - `py -m evals.adversarial.report`
- Eval pipeline:
  - `py -m evals.pipeline.run_all --sample 20`

## 9) Important integration expectations for other members

For Member 2:

- Use `load_system_prompt()` from `guardrails/prompts/system_prompt.py`.
- Include `prompt_version`, `retrieved_chunks`, `citations`, and intent in RAG logs.

For Member 3:

- Keep `ActionResponse` key contract stable.
- Ensure refund terminal output includes required eligibility/boundary fields.
- Emit `session_action_state_before/after` in action logs.

For Member 5:

- Handle deflection responses safely in UI (render message, no crash).
- Optional: surface validation metadata and latest eval scorecard.

See also:

- `notices_for_other_modules.md`
- `README_m4.md`

## 10) Current status

- Guardrail + steambot tests pass.
- Adversarial suite and eval pipeline run successfully.
- Logging/eval outputs are generated under `logs/`.

