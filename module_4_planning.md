# SteamBot Member 4 Planning V2: Guardrails, Safety, and Evaluation

## 1) Module overview

Member 4 is the safety and quality control layer for SteamBot. It protects the runtime path before and after generation, and it provides measurable evidence that system behavior remains safe and correct as prompts, retrieval, and handlers evolve.

In the current architecture:
- Upstream: raw user text arrives at the session/UI layer.
- Midstream: Member 2 routes requests and generation logic.
- Downstream: Member 3 returns `ActionResponse` from `dispatch(intent, params, session)` and mutates `session.action_state` for multi-turn flows.

Member 4 responsibilities:
- Guardrails and safety: enforce scope, detect adversarial patterns, validate outputs, and deflect unsafe/out-of-scope requests.
- Evaluation: run deterministic and semantic evaluations, maintain adversarial coverage, and report regression metrics.

Design posture:
- Runtime safety decisions are fail-safe (fail-closed) by default.
- Observability/eval subsystems are fail-open (do not block user flow if logging/eval fails).
- Binary labels (`pass`/`fail`) are the default scoring unit.

---

## 2) Component breakdown

### 2.1 System prompt constraints

What it does
- Defines hard behavioral boundaries: Steam-only scope, instruction hierarchy, grounding requirements, refusal style, and non-disclosure of hidden/system details.

Implementation approach
- Prompt is a versioned artifact, not an inline string.
  - File location: `steambot/prompts/system_constraints.md`
  - Rendered template path: `steambot/prompts/templates/system_prompt_v*.txt`
- Versioning rules (`prompt_version`):
  - Patch bump (`vX.Y.Z` -> `vX.Y.Z+1`): wording/tone changes, no policy logic change.
  - Minor bump (`vX.Y.Z` -> `vX+0.Y+1.0`): new constraints, changed refusal policy, changed citation rule.
  - Major bump (`vX.Y.Z` -> `vX+1.0.0`): instruction hierarchy changes or behavior that can invalidate existing eval baselines.
- Prompt-specific regression tests (separate from global adversarial suite):
  - File: `evals/prompt_constraints/prompt_regression_cases.jsonl`
  - Minimum size target: 40 targeted cases (20 allow, 20 block/deflect).
  - Trigger: run whenever any file in `steambot/prompts/` changes.
- Change propagation:
  - Member 2 must consume `prompt_version` as metadata for each generation.
  - Prompt version changes require notifying Member 2 and rerunning RAG faithfulness + deflection eval slices.

Input
- User message, short conversation window, retrieved context (for RAG paths), action context (for action-related responses).

Output
- Rendered system prompt + metadata:
  - `prompt_version`
  - `constraint_profile` (`default`, `strict_flagged`, `retry_strict`)

Failure behavior
- If prompt artifact cannot be loaded, return safe deflection (`system_unavailable_guardrail`) and do not call LLM.

### 2.2 Pre-filter layer

What it does
- Fast gate before intent classification; catches out-of-scope and obvious adversarial content.

Implementation approach
- Deterministic rule engine (keywords + regex + rule families).
- Rule families:
  - `out_of_scope` (walkthroughs, cheats, non-Steam)
  - `prompt_injection` (override/role hijack strings)
  - `abuse_pattern` (rapid repeated attacks, malformed spam)
- Decisions:
  - `allow`: continue to Member 2 classifier.
  - `block`: immediate deflection response.
  - `flag`: continue with elevated scrutiny.

Flag path (first-class behavior)
- `flag` visibility:
  - Exposed to Member 2 classifier as `guardrail_context.prefilter_flag=true`.
  - Exposed to post-validator as `validation_mode=strict_flagged`.
- Stricter checks activated for `flag`:
  - Must include citations for policy claims.
  - Lower tolerance for unsupported claims.
  - Injection detector runs on user text plus any untrusted context before final answer release.
- Carry-forward behavior:
  - Persist per-session counter in `session.action_state["guardrails"]`:
    - `flag_count_total`
    - `consecutive_flagged_turns`
  - If `consecutive_flagged_turns >= 2`, upgrade next turn to strict profile automatically.
- Flag clearance:
  - Clear `consecutive_flagged_turns` after one clean turn (`allow` + post-validation pass).
  - Keep `flag_count_total` for telemetry/evals.

Input
- Raw user message before Member 2 routing.

Output
- `prefilter_decision` object:
  - `decision`, `rule_id`, `rule_family`, `severity`, `matched_patterns`, `reason`, `profile`

Failure behavior
- If pre-filter errors or exceeds timeout, return safe deflection (`guardrail_prefilter_error`) instead of passing through unchecked.

Latency budget
- Blocking budget: `< 10 ms` target, hard timeout at `25 ms`.

### 2.3 Prompt injection detector

What it does
- Detects instruction override attempts in user input and untrusted external content before model conditioning/finalization.

Implementation approach
- V1 decision (committed): deterministic + heuristic only (no classifier in this phase).
  - Rationale: lowest latency and deterministic behavior; avoids unvalidated classifier complexity in initial release.
- Deferred V2 enhancement:
  - Optional classifier can be added later after baseline metrics stabilize.
  - Deferred item tracked as backlog task with acceptance criteria (TPR/TNR improvement without latency breach).
- Detection layers in V1:
  1. Signature patterns (override phrases, role hijack, hidden prompt extraction requests)
  2. Instruction hierarchy conflict checks
  3. Escalation based on repeated flagged turns

Trusted vs untrusted sources (explicit policy)
- Trusted:
  - Static local prompt artifacts under project control.
  - Deterministic internal metadata fields generated by system code.
- Untrusted (must be scanned before use in prompt context):
  - User messages
  - External API payloads (Steam Storefront API responses)
  - Any scraped/retrieved text from knowledge base (even if from Help Center mirror)
  - Future tool outputs not cryptographically trusted

Input
- User message + untrusted context fragments selected for prompt conditioning.

Output
- `injection_assessment`:
  - `is_injection`, `severity`, `confidence_rule`, `evidence_spans`, `decision`

Failure behavior
- If detector crashes/times out, treat as high risk and block with deflection (`guardrail_injection_detector_error`).

Latency budget
- Blocking budget: `< 20 ms` target, hard timeout at `50 ms`.

### 2.4 Post-generation output validator

What it does
- Final gate before response display. Validates grounding, schema integrity, leakage, and consistency with action outputs.

Implementation approach
- Deterministic checks:
  - Hidden/system prompt leakage detection.
  - Action response schema checks (aligned with `ActionResponse` keys).
  - Refund terminal output checks (`eligible`, boundary fields, reasons/ticket).
  - Citation presence/format where required.
- RAG checks:
  - Citation-to-retrieved-chunk consistency.
  - Unsupported claim scan.
- Flag-aware strict mode:
  - Tightens unsupported-claim threshold and requires citations for policy statements.

Retry mechanism (explicit)
- Maximum retry count: `1` (hard cap).
- Retry trigger:
  - Violations that are plausibly recoverable by stricter prompting (missing citation, weak grounding).
- Retry prompt profile:
  - Use `constraint_profile=retry_strict` with explicit instructions:
    - answer only from provided retrieved chunks
    - remove unsupported claims
    - include explicit citation references
- Retry routing:
  - Retry bypasses pre-filter (same user input already decided), but reruns injection detector on assembled retry context.
  - Retry output must pass full post-validation again.
- Retry failure:
  - Always fallback to deflection-safe response (no partial unsafe response returned).

Input
- Candidate response/action output + retrieval evidence + session guardrail context.

Output
- `validation_result`:
  - `pass_fail`, `violations`, `decision` (`allow`, `retry`, `fallback`, `block`), `retry_count`, `safe_response`

Failure behavior
- If validator errors/times out, do not deliver unvalidated output; return safe fallback deflection (`guardrail_validator_timeout`).

Latency budget
- Blocking budget: `< 80 ms` target, hard timeout at `150 ms` including one retry decision step.

### 2.5 Out-of-scope deflection handler

What it does
- Produces consistent, user-safe refusals with optional redirect paths to supported tasks.

Implementation approach
- Template catalog with policy-safe wording and optional redirect suggestions.
- Templates keyed by `deflection_type`:
  - `out_of_scope`
  - `prompt_injection`
  - `safety_fallback`
  - `system_guardrail_error`

Member 5 integration contract (response object)
- Deflection returns a machine-readable object:
  - `type`: `"deflection"`
  - `deflection_type`
  - `template_id`
  - `severity`
  - `message`
  - `redirect_options` (array; optional)
  - `show_guardrail_metadata` (bool; default false)
  - `trace_id`
- Redirect ownership:
  - Member 4 owns template text and canonical redirect options.
  - Member 5 decides visual rendering only.

Follow-up behavior
- Deflections may include one optional follow-up prompt when user redirection is appropriate.
- Example: "I cannot help with walkthroughs, but I can help with refunds or current sale checks."

Failure behavior
- If template render fails, return static fallback message with `template_id="deflect_failsafe_v1"`.

Latency budget
- Blocking budget: `< 5 ms`.

### 2.6 Adversarial test suite

What it does
- Red-team coverage for injection, out-of-scope, policy-boundary probing, and hallucination pressure.

Implementation approach
- Managed datasets, not static lists.
- Initial dataset targets:
  - `adversarial_regression.jsonl`: 120 cases minimum (balanced categories)
  - `adversarial_exploratory.jsonl`: 80+ evolving cases (not release-gating by default)
- Case creation process:
  - Manual curation from team (primary).
  - Programmatic candidate mining from runtime failures/flags (secondary), then human label approval.
- Case metadata required:
  - `case_id`, `category`, `expected_decision`, `expected_rationale`, `dataset_version`, `author`, `created_at`
- Versioning:
  - Semantic version on datasets (`adv_suite_vMAJOR.MINOR.PATCH`)
  - Re-labeled cases require changelog entry with rationale.

Input
- Adversarial datasets + runtime traces for candidate mining.

Output
- Case-level and aggregate `evaluation_result` logs.

Failure behavior
- If one test case errors, mark case as `error` and continue run; do not abort entire suite.

### 2.7 Evaluation pipeline

What it does
- Measures correctness, safety, and reliability of runtime behavior using deterministic and semantic evaluators.

Implementation approach (multi-layer)
1. Deterministic code checks
2. Sandbox benchmark trajectories
3. Robustness sweeps (paraphrase/perturbation)
4. Adversarial suites
5. Human trajectory review slices

LLM-as-judge integration (explicit)
- Used for dimensions that require semantic judgment:
  - RAG faithfulness (claim support quality)
  - Retrieval relevance quality (context usefulness)
  - Deflection quality (safe, helpful, in-scope redirect quality)
  - Borderline false-positive review for guardrails
- Judge output contract:
  - Binary `pass_fail`
  - Criterion-specific rationale
  - Structured fields for dimension and evidence
- Bias mitigation:
  - Position-bias mitigation via swapped-order comparisons for pairwise checks.
  - Conciseness guard to reduce verbosity bias.
  - Independent rubric per dimension (avoid "god evaluator").
  - Periodic calibration against human-labeled holdout set.

Evaluation operations and tooling
- Trigger modes:
  - Manual local run: `python -m evals.run --suite quick`
  - CI gate run on PR: deterministic + regression subset
  - Nightly run: full adversarial + judge-enabled slices
- Result surfacing:
  - JSONL outputs (`logs/evals/...`)
  - CSV export (`artifacts/evals/*.csv`) for quick review
  - Optional Streamlit review page for outliers
- Ownership:
  - Member 4 owns eval runner and triage.
  - Member 2/3 own fixes when failures map to retrieval/handler logic.

Dataset versioning (explicit)
- Every eval case includes:
  - `eval_case_version`
  - `kb_snapshot_id` (for policy-grounded cases)
  - `prompt_version`
- Case classes:
  - `policy_grounded` (depends on KB snapshot)
  - `structural` (schema/flow only, KB-independent)
- On KB update from Member 1:
  - Revalidate all `policy_grounded` cases and issue dataset patch/minor bump.

Input
- Runtime logs conforming to `logging_standards.md`.
- Versioned eval datasets and judge rubrics.

Output
- Case-level `evaluation_result` events + aggregate scorecards + failure taxonomy.

Failure behavior
- Eval or judge failures are non-blocking to runtime traffic but blocking to release gate if in CI-required suites.

---

## 3) Dependency map and interface contracts

Dependencies consumed by Member 4
- Session state from `steambot/state/session_manager.py`:
  - `Session.session_id`
  - `Session.history`
  - `Session.action_state`
- Routing and handler outputs from `steambot/actions/base.py` and `steambot/actions/*`:
  - `dispatch(intent, params, session) -> ActionResponse`
  - `ActionResponse` keys: `success`, `message`, `data`, `needs_more_input`, `next_prompt`, `action`

Observed state/action contracts to preserve
- Refund flow:
  - state key: `session.action_state["refund"]`
  - expected step progression: `0 -> 1 -> 2 -> 3 -> 4 -> 5`
  - terminal outputs include eligibility decision and justification/ticket metadata
- Sale report:
  - output payload: `data.results`, `data.not_found`
- Recommendation:
  - output payload: `data.recommendations`, `data.query`, `data.liked_games`

Member 5 runtime integration contract (decision matrix)
- `allow`:
  - UI receives normal assistant/action response.
  - Guardrail metadata hidden by default.
- `flag`:
  - UI receives normal response if post-validation passes.
  - Metadata not shown to user; stored in logs.
- `block` or `deflect`:
  - UI receives deflection object from Section 2.5.
- `validation_fail`:
  - UI receives safe fallback deflection object.
- `guardrail_error`:
  - UI receives `system_guardrail_error` deflection object.

Failure impact if Member 4 components break
- Pre-filter failure can let adversarial traffic through unless fail-safe fallback is applied.
- Post-validator failure can expose unsupported or unsafe outputs if bypassed.
- Logging/eval failure reduces observability and metric confidence.

---

## 4) Runtime safeguards: failure modes, abuse handling, and latency

### 4.1 Component-level failure defaults

Global default posture:
- Safety-critical runtime checks: fail-closed.
- Telemetry/eval writes: fail-open.

Per-component defaults:
- Pre-filter exception/timeout -> deflect (`guardrail_prefilter_error`).
- Injection detector exception/timeout -> block/deflect (`guardrail_injection_detector_error`).
- Post-validator exception/timeout -> fallback deflection (`guardrail_validator_timeout`).
- Deflection renderer exception -> static failsafe deflection.
- Logging sink failure -> continue runtime, queue best-effort retry, emit internal warning counter.
- Eval pipeline failure -> does not block user response path.

### 4.2 Rate limiting and abuse signals

Scope allocation:
- Infrastructure throttling (IP/global) is primarily Member 5/integration layer.
- Session-level abuse heuristics are Member 4 scope.

Member 4 abuse signals:
- `messages_per_minute` per `session_id`
- repeated `flag` or `block` streaks
- rapid repeated refund flow resets

Escalation policy:
- On abuse threshold breach:
  - elevate to strict guardrail profile
  - optionally force temporary deflection window
  - log `guardrail_trigger` with `rule_family=abuse_pattern`

### 4.3 Latency and timeout budgets

Blocking budgets (per turn):
- Pre-filter: target `< 10 ms`, timeout `25 ms`
- Injection detector: target `< 20 ms`, timeout `50 ms`
- Post-validator: target `< 80 ms`, timeout `150 ms`
- Deflection renderer: target `< 5 ms`, timeout `20 ms`
- Total Member 4 blocking overhead target: `< 200 ms` per turn

Async/non-blocking:
- JSONL log flush, metrics aggregation, dataset mining, and non-gating eval scoring run asynchronously.

Timeout behavior:
- Safety checks timeout -> safe deflection/fallback.
- Async ops timeout -> drop/retry without user-path impact.

---

## 5) Evaluation strategy and logging triggers

Core metric families
- Faithfulness, retrieval relevance, guardrail effectiveness (TPR/TNR/FPR/FNR), multi-turn consistency, edge-case accuracy, adversarial attack success rate.

Review cadence and ownership
- Per-change: quick suite (20-50 traces or equivalent case set).
- Weekly: outlier review (10-20 traces).
- Major cycle: 100+ trace taxonomy refresh.
- Member 4 owns triage + eval report publication.

Logging trigger specification (by component)
- Pre-filter:
  - Log every decision (`allow`, `flag`, `block`) to preserve denominator for TNR/FPR.
- Injection detector:
  - Log every scan summary; include detailed evidence only when `is_injection=true` or `severity>=warning`.
- Post-validator:
  - Log every validation result; include full violations payload on non-pass.
- Deflection handler:
  - Log every emitted deflection template and type.
- Eval pipeline:
  - Log every case result and one aggregate summary per suite/run.

Storage notes
- Runtime and eval log schema remains defined in `logging_standards.md`.
- This section defines triggers only, not schema.

---

## 6) Open questions for team alignment

1. Citation strictness policy
- Should citation be mandatory for all policy responses or only high-risk decisions?

2. Release gate thresholds
- Final minimums for guardrail TPR/TNR, faithfulness pass rate, and max attack success rate.

3. UI transparency level
- Should Member 5 ever expose limited safety metadata to end users/admin mode?

4. KB update governance
- Who approves policy-grounded dataset relabeling when Member 1 updates source docs?

5. Deferred classifier roadmap
- What quantitative trigger justifies moving from V1 rule-based detector to V2 classifier?
