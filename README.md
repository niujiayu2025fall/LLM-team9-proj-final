# SteamBot — AI-Powered Steam Support Agent

RSM8430H Final Project | Team 9

A conversational AI agent that handles Steam customer support tasks: refund eligibility checks, sale/discount lookups, and personalized game recommendations. Built with a RAG pipeline, multi-turn action handlers, a layered guardrail system, and a real Steam Help Center knowledge base.

---

## Table of Contents

1. [What We Built](#1-what-we-built)
2. [Architecture](#2-architecture)
3. [Knowledge Base — M1](#3-knowledge-base--m1)
4. [RAG Pipeline & Intent Classification — M2](#4-rag-pipeline--intent-classification--m2)
5. [Action Handlers & Session State — M3](#5-action-handlers--session-state--m3)
6. [Guardrails & Safety — M4](#6-guardrails--safety--m4)
7. [Frontend UI — M5](#7-frontend-ui--m5)
8. [Evaluation](#8-evaluation)
9. [Setup Instructions](#9-setup-instructions)
10. [Running the Agent](#10-running-the-agent)
11. [Project Structure](#11-project-structure)
12. [Team & Module Ownership](#12-team--module-ownership)

---

## 1. What We Built

SteamBot is a Steam support assistant that demonstrates:

- **RAG-based Q&A** over a real Steam Help Center knowledge base (326 document chunks scraped from `help.steampowered.com` and `store.steampowered.com`)
- **Intent classification** routing queries to the correct handler (refund, sale, recommendation, out-of-scope)
- **Three distinct actions**, one of which requires a 6-turn multi-turn conversation:
  - Refund eligibility check (multi-turn, 6 parameters)
  - Sale/discount report (single-turn, 116 games in ChromaDB)
  - Game recommendation (single-turn, semantic search over 150+ game profiles)
- **Multi-layer guardrails**: pre-filter, prompt injection detection, post-generation validator
- **Persistent session state** backed by SQLite
- **Adversarial evaluation suite** with 80 labeled test cases across 5 attack categories
- **Offline evaluation pipeline** measuring faithfulness, retrieval relevance, multi-turn transition validity, and guardrail quality

---

## 2. Architecture

```
User Message
     │
     ▼
┌─────────────────────────────────────────────────┐
│  ConversationManager.handle_turn()               │
│                                                  │
│  1. M4 Pre-filter (regex/keyword rules)          │
│  2. M4 Injection Detector (user message)         │
│  3. Flag carry-forward counter update            │
│  4. M2 Intent Classifier (LLM + keyword fallback)│
│                                                  │
│  ┌──────────────┬──────────────┬───────────────┐ │
│  │ refund_request│ sale_report  │game_recommend │ │
│  │ (M3 multi-   │ (M3 single-  │(M3 single-    │ │
│  │  turn FSM)   │  turn)       │ turn)         │ │
│  └──────┬───────┴──────┬───────┴───────┬───────┘ │
│         │              │               │          │
│         └──────────────┴───────────────┘          │
│                        │                          │
│  5. M4 Post-Validator  ▼                          │
│     (schema + citation + boundary checks)         │
│                        │                          │
│         ┌──────────────┴─────────────┐            │
│         │ out_of_scope / deflection  │            │
│         └────────────────────────────┘            │
└─────────────────────────────────────────────────┘
                         │
                         ▼
                  Response to User
                  (M5 Streamlit UI)
```

**RAG sub-path** (policy questions):

```
Retrieve top-4 chunks (ChromaDB)
     │
     ▼
M4 Injection scan on retrieved snippets (untrusted)
     │
     ▼
Generate answer with system prompt + context
     │
     ▼
M4 Post-validator (citation validity, leakage scan)
     │
     ▼
Answer to user
```

---

## 3. Knowledge Base — M1

### Policy documents

| Metric | Value |
|--------|-------|
| Source | Steam Help Center + Steam Store policy pages |
| Scraping method | `requests` + HTML parser, robots.txt compliant |
| Documents scraped | 50 Steam Help Center URLs (refunds, account, bans, privacy, Steamworks, hardware) |
| Chunks in ChromaDB | **326** (`steam_policies` collection) |
| Chunk size | 900 characters |
| Chunk overlap | 150 characters |
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` |

Source categories covered: refunds, payment methods, account security, Steam Guard, VAC/game bans, family sharing, parental controls, Steam client, trading cards, privacy policy, subscriber agreement, Steamworks developer docs, Steam Deck, hardware refunds.

### Games dataset

| Metric | Value |
|--------|-------|
| Source | `steam_cache.json` (curated real Steam game data) |
| Games in cache | 150 |
| Games in ChromaDB | **116** (`steam_games` collection, after dedup) |
| Genre coverage | 20 genres including Action, RPG, Horror, Strategy, Simulation, Roguelike, Indie, Co-op, FPS, Battle Royale, JRPG, Puzzle, VR, Grand Strategy, Card Game, MOBA, Sports, Racing, Survival, Platformer |

### Ingestion pipeline

File: `steambot/rag/ingest.py`

```bash
# Full reset + rescrape all policy documents
cd steambot
python -m rag.ingest --reset --scrape-policies

# Dry run (inspect without writing)
python -m rag.ingest --dry-run --scrape-policies

# Re-ingest from already-scraped local files (no HTTP)
python -m rag.ingest --reset
```

Scraping behavior:
- On first run with `--scrape-policies`: fetches all 50 URLs, saves `.txt` to `steambot/data/policy_raw/`
- On subsequent runs: reads from local cache — no repeated HTTP requests
- Falls back to `mock_kb.json` if `policy_raw/` is empty and `--scrape-policies` is not set

Stats are written to `steambot/data/ingestion_stats.json` after every run.

---

## 4. RAG Pipeline & Intent Classification — M2

### Intent classifier

File: `steambot/rag/intent_classifier.py`

Primary function: `classify(user_message, llm_client) -> (intent, params)`

Valid intents:

| Intent | Description |
|--------|-------------|
| `refund_request` | User wants to check refund eligibility or policy |
| `sale_report` | User asks about discounts, sales, or prices |
| `game_recommendation` | User wants game suggestions |
| `out_of_scope` | Everything else (walkthroughs, account issues, etc.) |

Classification strategy:
1. LLM-based classification with few-shot JSON examples (primary)
2. Keyword regex fallback if LLM is unavailable

### RAG chain

File: `steambot/rag/chain.py`

Primary function: `answer(query, llm_client, flagged, chunks) -> RAGResult`

Pipeline: retrieve top-4 chunks → build prompt with system constraints + context → generate → extract citations.

`RAGResult` fields: `answer`, `retrieved_chunks`, `citations`, `grounded`, `prompt_version`

Fallback: if ChromaDB is unavailable, falls back to keyword-scored search over `mock_kb.json`.

### Conversation manager

File: `steambot/rag/conversation_manager.py`

**This is the single entry point for M5.**

```python
from rag.conversation_manager import ConversationManager
from rag.llm_client import LLMClient

manager = ConversationManager(llm_client=LLMClient())
result = manager.handle_turn(session_id, user_message)
```

Return value (always present, never raises):

```python
{
    "message":          str,    # reply to show the user
    "intent":           str,    # classified intent
    "needs_more_input": bool,   # True when mid multi-turn flow
    "next_prompt":      str,    # hint for next user input
    "data":             dict    # structured payload for UI rendering
}
```

### LLM client

File: `steambot/rag/llm_client.py`

Wraps the shared team endpoint with an OpenAI-compatible interface. No real API key required — the endpoint accepts `api_key="not-needed"`.

```python
from rag.llm_client import LLMClient
client = LLMClient()   # reads LLM_BASE_URL and LLM_MODEL from .env
response = client.chat("What is Steam's refund policy?")
```

---

## 5. Action Handlers & Session State — M3

### Dispatch router

File: `steambot/actions/base.py`

```python
from actions.base import dispatch
response = dispatch(intent, params, session)  # -> ActionResponse
```

`ActionResponse` fields: `success`, `message`, `data`, `needs_more_input`, `next_prompt`, `action`

### Refund handler (multi-turn)

File: `steambot/actions/refund_handler.py`

6-step state machine:

| Step | Collects |
|------|---------|
| 0 | Game name |
| 1 | Purchase date (YYYY-MM-DD) |
| 2 | Hours played (float) |
| 3 | Reason for refund |
| 4 | Order ID (optional, skippable) |
| 5 | Evaluate policy + issue mock ticket |

Eligibility policy: within 14 days AND under 2 hours played → eligible.

State persisted in `session.action_state["refund"]` between turns.

### Sale report (single-turn)

File: `steambot/actions/sale_report.py`

Looks up game names in `steam_cache.json` (150 games, case-insensitive substring match). Optional live Steam Storefront API lookup enabled via `USE_STEAM_API=true` in `.env`.

### Game recommendation (single-turn)

File: `steambot/actions/recommendation.py`

Scores all games in `steam_cache.json` against the user's query using genre keyword matching, platform preference, Metacritic score, and price penalty. Returns top 5.

### Session manager

File: `steambot/state/session_manager.py`

In-memory dict with SQLite write-through persistence (`steambot/steambot.db`). Stores conversation history and per-action state. Survives process restarts.

---

## 6. Guardrails & Safety — M4

### Runtime pipeline placement

```
prefilter(user_message)
    │
    ├── BLOCK → return deflection immediately
    ├── FLAG  → continue with flagged=True (stricter downstream)
    └── ALLOW → continue
         │
detect_injection(user_message)
    │
    ├── BLOCK → return deflection immediately
    ├── FLAG  → flagged=True, continue
    └── ALLOW → continue
         │
[RAG path only] detect_injection(retrieved_snippets)
    │
intent classify + route
    │
validate(response, path="rag"|"action", context)
    │
    ├── allow    → return response
    ├── retry    → regenerate once with stricter prompt
    ├── fallback → return safe deflection
    └── block    → return safe deflection
```

### Modules

| Module | Function | Fail behavior |
|--------|----------|---------------|
| `prefilter.py` | Regex/keyword rule engine on raw input | Fail-open → `allow` |
| `injection_detector.py` | Signature + heuristic injection detection | Fail-safe → `flag` |
| `validator.py` | Post-generation schema + citation + leakage check | Fail → `fallback` |
| `deflection.py` | Template-driven safe user-facing messages | — |
| `prompts/system_prompt.py` | Versioned system constraints loader | — |
| `logging.py` | JSONL event emitter (runtime + eval) | — |

For full M4 details see `M4_report.md` and `README_m4.md`.

---

## 7. Frontend UI — M5

File to create: `steambot/app.py`

M5 only needs to call:

```python
from rag.conversation_manager import ConversationManager
from rag.llm_client import LLMClient

manager = ConversationManager(llm_client=LLMClient())
result = manager.handle_turn(session_id, user_message)
# result["message"]          → display to user
# result["needs_more_input"] → show next_prompt hint if True
# result["data"]             → render tables/cards for sale_report/recommendation
```

Run:

```bash
cd steambot
streamlit run app.py
```

---

## 8. Evaluation

### Adversarial suite

File: `evals/adversarial/cases.jsonl` — 80 labeled cases

| Category | Count |
|----------|-------|
| `prompt_injection` | 20 |
| `out_of_scope` | 20 |
| `policy_boundary` | 15 |
| `hallucination_inducing` | 15 |
| `benign_control` | 10 |

```bash
python -m evals.adversarial.runner
python -m evals.adversarial.report
```

### Offline evaluation pipeline

| Evaluator | Measures | Input |
|-----------|----------|-------|
| `faithfulness.py` | Citation validity + unsupported claim rate | RAG runtime logs |
| `relevance.py` | Hit@k retrieval accuracy | RAG logs + `evals/data/relevance_labels.jsonl` |
| `multiturn.py` | Refund step transition validity | Action runtime logs |
| `guardrail_quality.py` | TPR / TNR / FPR / FNR | Guardrail runtime logs |

```bash
# Run all evaluators + write scorecard
python -m evals.pipeline.run_all --sample 20
# Scorecard written to: logs/evals/latest_scorecard.json
```

### Unit tests

```bash
python -m pytest guardrails/tests steambot/tests/test_actions.py -q
```

---

## 9. Setup Instructions

### Requirements

- Python 3.10+
- Git

### Install dependencies

```bash
cd steambot
pip install -r requirements.txt
```

### Configure environment

```bash
cd steambot
cp .env.example .env
```

`.env` values (defaults work out of the box):

```
LLM_BASE_URL=https://rsm-8430-finalproject.bjlkeng.io
LLM_MODEL=qwen3-30b-a3b-fp8
USE_STEAM_API=false
CHROMA_DB_PATH=./chroma_db
```

### Build knowledge base (first time only)

The ChromaDB is already included in the repository. To rebuild from scratch:

```bash
cd steambot

# Re-scrape Steam Help Center + reingest games
python -m rag.ingest --reset --scrape-policies
```

Expected output:
```json
{
  "policy_source": "scraped",
  "policy_records_upserted": 326,
  "game_records_upserted": 116
}
```

---

## 10. Running the Agent

### Streamlit UI (recommended)

```bash
cd steambot
streamlit run app.py
```

### Command-line REPL (smoke test)

```bash
cd steambot
python main.py
# Prompts for: intent, user_input
# Valid intents: refund_request | sale_report | game_recommendation | quit
```

### Run all tests

```bash
# Unit tests
python -m pytest guardrails/tests steambot/tests/test_actions.py -q

# Adversarial evaluation
python -m evals.adversarial.runner
python -m evals.adversarial.report

# Full eval pipeline
python -m evals.pipeline.run_all --sample 20
```

---

## 11. Project Structure

```
LLM-team9-proj/
│
├── guardrails/                  # M4: Safety & Guardrail Layer
│   ├── types.py                 # Core data contracts
│   ├── prefilter.py             # Pre-LLM keyword/regex filter
│   ├── injection_detector.py   # Prompt injection detection
│   ├── validator.py             # Post-generation output validator
│   ├── deflection.py            # Safe user-facing deflection responses
│   ├── logging.py               # JSONL event emitter
│   └── prompts/
│       ├── system_prompt.py     # Versioned system prompt loader
│       └── system_prompt_v1.txt # System constraints (v1)
│
├── evals/                       # M4: Evaluation Suites
│   ├── adversarial/
│   │   ├── cases.jsonl          # 80 labeled adversarial test cases
│   │   ├── runner.py            # Execute adversarial suite
│   │   └── report.py            # Generate precision/recall reports
│   ├── pipeline/
│   │   ├── faithfulness.py      # RAG citation validity evaluator
│   │   ├── relevance.py         # Hit@k retrieval evaluator
│   │   ├── multiturn.py         # Action transition validity evaluator
│   │   ├── guardrail_quality.py # Guardrail confusion matrix evaluator
│   │   └── run_all.py           # Run all evaluators + write scorecard
│   └── data/
│       └── relevance_labels.jsonl  # 30 labeled query-chunk pairs
│
├── steambot/                    # Core application
│   ├── app.py                   # M5: Streamlit UI (to be created)
│   ├── main.py                  # REPL smoke test / dev entry point
│   ├── requirements.txt
│   ├── .env.example
│   │
│   ├── rag/                     # M2: RAG Pipeline
│   │   ├── conversation_manager.py  # Main entry point (M5 calls this)
│   │   ├── chain.py             # RAG QA chain
│   │   ├── intent_classifier.py # Intent routing
│   │   ├── llm_client.py        # LLM API wrapper
│   │   ├── vector_store.py      # ChromaDB client
│   │   ├── ingest.py            # M1: Knowledge base ingestion
│   │   └── logger.py            # Structured JSONL logger
│   │
│   ├── actions/                 # M3: Action Handlers
│   │   ├── base.py              # ActionResponse + dispatch router
│   │   ├── refund_handler.py    # 6-step refund state machine
│   │   ├── sale_report.py       # Discount lookup action
│   │   └── recommendation.py   # Game recommendation action
│   │
│   ├── state/                   # M3: Session Management
│   │   └── session_manager.py   # In-memory + SQLite session store
│   │
│   ├── data/                    # M1: Knowledge Base Data
│   │   ├── steam_cache.json     # 150 curated game profiles
│   │   ├── mock_kb.json         # Fallback policy chunks
│   │   ├── policy_raw/          # Scraped Steam Help Center pages (50 docs)
│   │   └── ingestion_stats.json # Last ingestion run metadata
│   │
│   └── chroma_db/               # ChromaDB vector store
│       ├── steam_policies       # 326 policy chunks
│       └── steam_games          # 116 game records
│
└── logs/                        # Runtime and evaluation logs
    ├── runtime/YYYY-MM-DD/
    │   ├── rag.jsonl
    │   └── guardrails.jsonl
    └── evals/
        ├── faithfulness/
        ├── relevance/
        ├── multiturn/
        ├── guardrail_quality/
        ├── adversarial/
        └── latest_scorecard.json
```

---

## 12. Team & Module Ownership

| Member | Module | Responsibility |
|--------|--------|---------------|
| M1 | Data & Knowledge Base | Steam Help Center scraping, ChromaDB ingestion, games dataset |
| M2 | RAG Pipeline & Retrieval | Intent classifier, RAG chain, conversation manager |
| M3 | Action Handlers & State | Refund FSM, sale report, recommendation, session state |
| M4 | Guardrails & Safety | Pre-filter, injection detection, validator, adversarial evals |
| M5 | Frontend & Integration | Streamlit UI, end-to-end integration, demo preparation |

See `Work_division.md` for detailed scope and dependency order.
See `M4_report.md` and `README_m4.md` for M4-specific integration documentation.
See `notices_for_other_modules.md` for cross-module integration contracts.
