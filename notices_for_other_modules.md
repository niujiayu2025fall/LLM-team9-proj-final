## How to access Member 4 (integration contract)

- **Pre-LLM guardrail call path**: call `guardrails.prefilter.prefilter(user_message)` and then `guardrails.injection_detector.detect_injection(user_message, retrieved_snippets=None, tool_outputs=None)` before intent routing/generation.
- **Pass-through state**: store outputs in session context (recommended key: `session.action_state["guardrails"]`) with at least:
  - `prefilter_decision.decision`
  - `prefilter_decision.rule_id`
  - `injection_assessment.decision`
  - `injection_assessment.evidence_spans`
  - `flagged` (`True` if either decision is `flag`)
- **Post-generation validator call path**:
  - RAG: `guardrails.validator.validate(candidate_text, "rag", ValidationContext(...))`
  - Action: `guardrails.validator.validate(candidate_text, "action", ValidationContext(...))`
- **Required `ValidationContext` fields**:
  - RAG: `retrieved_chunks` (with `chunk_id`), `citations`, `flagged`
  - Action: `action_response`, `session_action_state_before`, `session_action_state_after`, `flagged`
- **On `block`/`fallback`**: return `ValidationResult.safe_response.message` (or deflection object) to UI; do not surface unvalidated content.

## Member 1 — Data & Knowledge Base

- Please ensure every chunk stored in ChromaDB includes a stable `chunk_id` field; post-validation citation checks rely on this exact identifier.
- Please confirm whether scraped Help Center content can contain embedded instructions/adversarial text before ingestion; retrieval-time injection is treated as a real risk in Member 4.
- Please populate `evals/data/relevance_labels.jsonl` with at least 30 labeled query-chunk pairs once vector-store snapshots are stable.

## Member 2 — RAG Pipeline & Retrieval

- Load system constraints using `guardrails/prompts/system_prompt.py` via `load_system_prompt()`, and include the returned `prompt_version` in every RAG log event.
- Ensure RAG outputs (or logging output) expose retrieved `chunk_id` values plus citations so post-validation can check citation validity.
- When session context includes `flagged=True`, pass a stricter generation addendum into your generation call (interface expectation: an optional strict-mode/addendum prompt parameter).
- Keep RAG logs compliant with `logging_standards.md` (`retrieved_chunks`, `citations`, `intent`, and `prompt_version` are required by eval scripts).
- At the boundary, call Member 4 in this order:
  1) `prefilter(user_message)`
  2) `detect_injection(user_message, retrieved_snippets, tool_outputs)`
  3) If not blocked, run RAG generation
  4) `validate(candidate_text, "rag", ValidationContext(retrieved_chunks=..., citations=..., flagged=...))`

## Member 3 — Action Handlers & State Machine

- Keep `action_invocation` logs compliant with `logging_standards.md`; both `session_action_state_before` and `session_action_state_after` are required for multi-turn consistency evaluation.
- Preserve `ActionResponse` key stability: `success`, `message`, `data`, `needs_more_input`, `next_prompt`, `action`.
- In refund terminal state (step 5), include `eligible` plus boundary fields (`days_since_purchase`, `hours_played`) in `data`; boundary correctness checks depend on these.
- Keep `session.action_state` readable at the post-validator call boundary; if encapsulated later, add a read accessor.
- Before action dispatch, snapshot state for validator input:
  - `session_action_state_before = copy.deepcopy(session.action_state)`
  - run action handler
  - `session_action_state_after = copy.deepcopy(session.action_state)`
- Then call:
  - `validate(action_response.message, "action", ValidationContext(action_response=..., session_action_state_before=..., session_action_state_after=..., flagged=...))`

## Member 5 — Frontend & Integration

- Guardrail blocks/deflections return a deflection payload; UI should render the deflection `message` instead of treating it as an error path.
- `ValidationResult` metadata is available each turn (`pass_fail`, `decision`, `violations[].severity`) and can optionally be surfaced in UI telemetry.
- Optional demo enhancement: display `logs/evals/latest_scorecard.json` after eval runs as a score summary panel.
- Please include at least one guardrail E2E scenario (for example, prompt injection that yields a deflection); Member 4 adversarial cases can be reused directly.
- Accept either normal action/rag output or deflection output at the boundary. Deflection-safe minimum fields to handle:
  - `message`
  - `deflection_template_id`
  - `rule_family`
  - `severity`
