# SteamBot — Work Division

There are 5 members on this project. Each member owns a distinct module. Do not touch or modify work belonging to other members.

---

## Member 1 — Data & Knowledge Base

- Scrape the Steam Help Center (policy documents: refunds, payments, account security, technical issues), robots.txt compliant
- Chunk and embed documents using all-MiniLM-L6-v2, store in ChromaDB (local)
- Ingest the FronkonGames games CSV (122K rows), clean and normalize fields (price, platform flags, genres, Metacritic scores, user reviews)
- Maintain backup/mirror of Help Center pages locally during development; evaluate PCGamingWiki and SteamDB as supplemental sources if needed
- Evaluate retrieval quality: run sample queries, assess top-k recall, iterate on chunk size and embedding strategy

---

## Member 2 — RAG Pipeline & Retrieval

- Build the LangChain RAG QA chain: query → top-k ChromaDB lookup → LLM response generation
- Build the intent classifier: route user queries to RAG QA, action handlers, or out-of-scope rejection
- Implement policy edge case logic for the 14-day / 2-hour refund boundary; ensure responses are grounded in retrieved documents only (no hallucination)
- Design prompt templates: system prompt format, context injection, retrieval citation formatting
- Run retrieval evaluation: test policy lookups against known Q&A pairs, measure faithfulness

---

## Member 3 — Action Handlers & State Machine

- Implement the refund & support multi-turn flow: 6-parameter state machine (purchase date → hours played → reason → eligibility → mock ticket ID)
- Implement the on sale report action: Steam Storefront API integration, appid lookup step, batch chunking (~200 req / 5 min), fallback to cached sample responses when API is unavailable
- Implement the game recommendation action: takes liked games + freeform query, returns tailored results using the games dataset and embeddings
- Manage session state: in-memory conversation history dict per session, SQLite persistence across sessions
- Define and test full multi-turn state transitions as specified in the proposal

---

## Member 4 — Guardrails & Safety Layer  ← this is your scope

- Design and enforce system prompt constraints (what the agent is and is not permitted to do; topic scope enforcement)
- Build the pre-filter layer: intercepts raw user queries before they reach the LLM; catches out-of-scope topics (game walkthroughs, non-Steam topics) and obvious adversarial patterns
- Build the prompt injection detector: identify instructions embedded in user messages that attempt to override the system prompt or agent behavior
- Build the post-generation output validator: checks whether responses are grounded in retrieved content, flags unsupported claims or internal state leakage
- Implement out-of-scope deflection: graceful, consistent rejection responses for queries outside the agent's domain
- Build the adversarial test suite: red-team prompts covering injection, out-of-scope queries, policy boundary probing, and hallucination-inducing inputs
- Design and implement the evaluation pipeline for the agent and its LLM components (informed by `evals_framework.pdf`)

---

## Member 5 — Frontend, Integration & Demo

- Build the Streamlit demo UI: chat interface, session display, action result panels (refund outcome, sale report table, recommendations)
- Wire all components (RAG chain, action handlers, guardrails, state manager) into a single runnable application
- Run end-to-end testing: validate full conversation scenarios including the 4-turn refund flow
- Handle deployment and reproducibility: requirements.txt, environment setup, README with run instructions
- Prepare the demo script: walkthrough covering all three actions and at least one guardrail scenario

---

## Dependency order (for sequencing)

1. Member 1 must deliver a populated ChromaDB before Member 2 can test retrieval
2. Member 2's intent classifier must be in place before Member 3's action routing can be tested end-to-end
3. Member 4's pre-filter sits upstream of Member 2's intent classifier — it must be integrated before full pipeline tests
4. Member 4's post-generation validator sits downstream of Member 3's action outputs — logging from Member 2 and Member 3 must conform to `logging_standards.md`
5. Member 5 integrates last, once all other components are stable