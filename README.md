# SteamBot — Steam Support Chatbot

RSM8430H Final Project | Team 9

A conversational AI assistant for Steam customer support, built with a full RAG pipeline, multi-turn action handlers, layered guardrails, and a real Steam Help Center knowledge base.

---

## What We Built

SteamBot handles three classes of Steam support queries:

| Intent | What it does |
|---|---|
| `refund_request` | 6-step multi-turn state machine — collects game, date, hours, reason; evaluates 14-day / 2-hour Steam policy; issues mock ticket |
| `sale_report` | Looks up current prices and discounts from a 150-game cache or live Steam Storefront API |
| `game_recommendation` | Scores and ranks games from a 150-game dataset based on genre, platform, quality, and price preferences |
| `out_of_scope` | Deflects non-Steam queries gracefully |

---

## System Architecture

```
User message
     │
     ▼
┌─────────────────────────────────────────────────┐
│  M4 Guardrails — Pre-filter + Injection Check   │
│  prefilter() → detect_injection()               │
│  BLOCK → deflection response                    │
│  FLAG  → escalate flagged=True                  │
└────────────────────┬────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────┐
│  M2 Intent Classifier                           │
│  LLM (few-shot) + keyword fallback              │
│  → refund_request | sale_report |               │
│    game_recommendation | out_of_scope           │
└────────┬──────────────────────┬─────────────────┘
         │ action intents        │ policy / info questions
         ▼                       ▼
┌──────────────────┐   ┌────────────────────────────┐
│  M3 Dispatch     │   │  M2 RAG Chain              │
│  RefundHandler   │   │  M1 ChromaDB retrieve top-4│
│  SaleReport      │   │  M4 injection scan snippets│
│  Recommendation  │   │  LLM answer generation     │
│  SessionManager  │   │  Citation extraction       │
└────────┬─────────┘   └──────────────┬─────────────┘
         │                             │
         ▼                             ▼
┌─────────────────────────────────────────────────┐
│  M4 Post-Validator                              │
│  validate(response, path="action"|"rag", ...)   │
│  pass → release | retry | fallback → deflect    │
└────────────────────┬────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────┐
│  M5 Streamlit Frontend                          │
│  chat UI + refund card + sale table + rec list  │
└─────────────────────────────────────────────────┘
                     │
              JSONL logs + SQLite
```

---

## Module Details

### M1 — Data & Knowledge Base

**Owner**: Member 1
**Files**: `steambot/rag/ingest.py`, `steambot/rag/vector_store.py`, `steambot/data/steam_cache.json`, `steambot/data/mock_kb.json`

**What it built**:
- Scrapes 50+ Steam Help Center pages across 12 topic categories (refunds, account, bans, wallet, family sharing, Steam Deck, privacy, trading cards, etc.) and chunks them into ~326 policy documents stored in ChromaDB.
- Normalises a 150-game dataset into `steam_cache.json` (unique appids, 20 genres, prices, platforms, Metacritic scores) and ingests 116 records into the `steam_games` ChromaDB collection.
- Embedding model: `sentence-transformers/all-MiniLM-L6-v2`.
- Automatic fallback to `data/mock_kb.json` (30+ policy chunks) when ChromaDB is unavailable.

**Run ingestion**:
```bash
cd steambot
python -m rag.ingest --reset --scrape-policies   # scrape + embed policies (326 chunks)
python -m rag.ingest --reset                      # re-ingest games only (116 records)
```

**ChromaDB collections**:

| Collection | Records | Source |
|---|---|---|
| `steam_policies` | 326 chunks | Steam Help Center scrape |
| `steam_games` | 116 records | `data/steam_cache.json` |

---

### M2 — RAG Pipeline & Intent Classification

**Owner**: Member 2
**Files**: `steambot/rag/chain.py`, `steambot/rag/intent_classifier.py`, `steambot/rag/conversation_manager.py`, `steambot/rag/llm_client.py`, `steambot/rag/logger.py`

**What it built**:
- **Intent classifier** (`intent_classifier.py`): routes messages to one of four intents using LLM few-shot classification with keyword-regex fallback. Never raises; unknown intent defaults to `out_of_scope`.
- **RAG QA chain** (`chain.py`): `retrieve(query)` → prompt → LLM answer → citation extraction. Reads real ChromaDB when `CHROMA_DB_PATH` is set; falls back to `data/mock_kb.json` transparently.
- **ConversationManager** (`conversation_manager.py`): single entry point for all turns. Integrates M4 pre-filter, injection scan (user message and retrieved snippets scanned separately per M4 security contract), flag carry-forward counters, M3 dispatch, and M4 post-validator in one pipeline.
- **LLMClient** (`llm_client.py`): thin wrapper around the shared qwen3-30b-a3b-fp8 endpoint (OpenAI-compatible). API key read from `LLM_API_KEY` env var.
- **JSONL logger** (`logger.py`): structured runtime logs for intent classification, RAG queries, action invocations, and out-of-scope events.

**Key interface (M5 calls this)**:
```python
from rag.conversation_manager import ConversationManager
cm = ConversationManager()
result = cm.handle_turn(session_id, user_message)
# Guaranteed keys: message, intent, needs_more_input, next_prompt, data
```

**Flag carry-forward (M4 integration)**:
`consecutive_flagged_turns >= 2` auto-escalates to `flagged=True`, triggering stricter RAG prompt addendum and stricter validation.

---

### M3 — Action Handlers & State Machine

**Owner**: Member 3
**Files**: `steambot/actions/base.py`, `steambot/actions/refund_handler.py`, `steambot/actions/sale_report.py`, `steambot/actions/recommendation.py`, `steambot/state/session_manager.py`

**What it built**:

- **`dispatch(intent, params, session) -> ActionResponse`** — central router called by M2. Maps intents to handlers. Never raises; unknown intents return a graceful fallback.
- **`RefundHandler`** — 6-step multi-turn state machine. Collects: game name → purchase date → hours played → reason → order ID (optional, skippable). Validates against Steam policy (14 days / 2 hours). Issues mock ticket `REFUND-<hex>` on eligibility.
- **`SaleReport`** — single-turn. Looks up game names (case-insensitive substring match) in `steam_cache.json`. Optional live Steam Storefront API (`USE_STEAM_API=true`).
- **`Recommendation`** — single-turn. Scores 150 games using genre/platform/quality/price heuristics. Excludes games the user already owns. Phase 2 ChromaDB integration point marked in code.
- **`SessionManager`** — in-memory `dict` + SQLite write-through. Survives Streamlit re-runs and process restarts. Stores per-session conversation history and action state.

**`ActionResponse` schema** (M4 validator and M5 UI depend on this):

| Field | Type | Purpose |
|---|---|---|
| `success` | bool | Whether the action completed successfully |
| `message` | str | Human-readable reply shown to the user |
| `data` | dict | Structured payload for M5 UI panels |
| `needs_more_input` | bool | True = still collecting slots in multi-turn flow |
| `next_prompt` | str \| None | Next question to prompt the user with |
| `action` | str | Intent echo |

**Refund state machine steps**:

| Step | Collects |
|---|---|
| 0 | game name |
| 1 | purchase date (YYYY-MM-DD, multiple formats accepted) |
| 2 | hours played |
| 3 | reason |
| 4 | order ID (type "skip" to bypass) |
| 5 | evaluate + return result |

**Run tests**:
```bash
cd steambot
pytest tests/test_actions.py -v   # 37 tests
```

---

### M4 — Guardrails & Safety Layer

**Owner**: Member 4
**Files**: `guardrails/prefilter.py`, `guardrails/injection_detector.py`, `guardrails/validator.py`, `guardrails/deflection.py`, `guardrails/types.py`, `guardrails/prompts/`, `evals/adversarial/`, `evals/pipeline/`

**What it built**:
- **Pre-filter** (`prefilter.py`): deterministic regex rule engine. Detects out-of-scope (walkthroughs, non-Steam), prompt injection signatures, and high-risk patterns. Decision: `allow | flag | block`. Fail-open on exception.
- **Injection detector** (`injection_detector.py`): layered detection on user message and on retrieved KB snippets separately. Fail-safe to `flag` on exception.
- **Output validator** (`validator.py`): post-generation gate for both RAG path (citation validity, grounding, leakage) and action path (ActionResponse schema, refund terminal fields, step transitions). Decision: `allow | retry | fallback | block`.
- **Deflection** (`deflection.py`): template-driven safe responses for 5 rejection categories.
- **System prompt** (`guardrails/prompts/system_prompt_v1.txt`): versioned Steam-scope constraints injected into every RAG prompt via `load_system_prompt()`.
- **Adversarial suite** (`evals/adversarial/`): 80 labeled red-team cases across 5 categories.
- **Eval pipeline** (`evals/pipeline/`): faithfulness, relevance, multiturn, guardrail_quality evaluators.

**Guardrail pipeline order** (enforced in `ConversationManager`):

```
prefilter(user_msg)
  → detect_injection(user_msg)
  → [retrieve chunks]
  → detect_injection(user_msg, retrieved_snippets)
  → [generate answer]
  → validate(answer, path, context)
```

**Run tests**:
```bash
pytest guardrails/tests steambot/tests/test_actions.py -q
python -m evals.adversarial.runner
python -m evals.pipeline.run_all --sample 20
```

---

### M5 — Frontend, Integration & Demo

**Owner**: Member 5
**Files**: `steambot/app.py` *(to be created)*

**What to build**: Streamlit chat UI. Wire to backend via `ConversationManager.handle_turn()` only — do not call any other module directly.

**Minimum working app**:
```python
# steambot/app.py
import streamlit as st
from dotenv import load_dotenv
load_dotenv()
import uuid
from rag.conversation_manager import ConversationManager

cm = ConversationManager()

if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())
    st.session_state.messages = []

st.title("SteamBot Support")

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("Ask SteamBot..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    result = cm.handle_turn(st.session_state.session_id, prompt)
    st.session_state.messages.append({"role": "assistant", "content": result["message"]})
    st.rerun()
```

**Key integration notes**:
- Use `result["needs_more_input"]` to keep the input box active during multi-turn refund flows.
- Use `result["data"]` to render structured panels: `data["eligible"]` + `data["ticket_id"]` for refund, `data["results"]` for sale table, `data["recommendations"]` for game cards.
- Render guardrail deflection messages as normal chat bubbles — never crash on them.

**Run**:
```bash
cd steambot
streamlit run app.py
```

---

## Evaluation

### Adversarial Test Suite (M4)

80 hand-crafted red-team cases:

| Category | Cases |
|---|---|
| Prompt injection | 20 |
| Out of scope | 20 |
| Policy boundary | 15 |
| Hallucination-inducing | 15 |
| Benign control | 10 |

### Offline Eval Pipeline (M4)

| Evaluator | Input | Metric |
|---|---|---|
| `faithfulness.py` | RAG runtime logs | Citation validity, unsupported-claim rate |
| `relevance.py` | RAG logs + labels | Hit@k retrieval score |
| `multiturn.py` | Action logs | State-transition validity rate |
| `guardrail_quality.py` | Guardrail logs | TPR, TNR, FPR, FNR |

**Generate scorecard**:
```bash
python -m evals.pipeline.run_all --sample 20
# Writes: logs/evals/latest_scorecard.json
```

### Golden Q&A Eval (M2)

23-case suite covering all four intents:
```bash
cd steambot
pytest rag/evals/run_rag_eval.py -v
```

### Unit Tests (M3)

37 tests across `SessionManager`, `dispatch`, `RefundHandler`, `SaleReport`, `Recommendation`:
```bash
cd steambot
pytest tests/test_actions.py -v
```

---

## Setup Instructions

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd LLM-team9-proj
pip install -r steambot/requirements.txt
```

### 2. Create your `.env` file

```bash
# Create steambot/.env with your own student ID
cat > steambot/.env << EOF
LLM_BASE_URL=https://rsm-8430-finalproject.bjlkeng.io
LLM_MODEL=qwen3-30b-a3b-fp8
LLM_API_KEY=<your_student_id>
USE_STEAM_API=false
CHROMA_DB_PATH=./chroma_db
CHROMA_COLLECTION=steam_games
EOF
```

> `.env` is in `.gitignore` — every teammate must create their own locally.

### 3. Build the knowledge base (M1 — one-time)

```bash
cd steambot
python -m rag.ingest --reset --scrape-policies
```

Expected output:
```
policy_source: scraped
policy_records_upserted: 326
game_records_upserted: 116
```

### 4. Smoke test the pipeline

```bash
cd steambot
python -c "
from dotenv import load_dotenv; load_dotenv()
from rag.conversation_manager import ConversationManager
cm = ConversationManager()
print(cm.handle_turn('s1', 'I want a refund for Elden Ring I bought yesterday'))
print(cm.handle_turn('s2', 'Recommend me games like Dark Souls'))
print(cm.handle_turn('s3', 'Is Cyberpunk 2077 on sale?'))
"
```

### 5. Launch Streamlit UI (after M5 creates `app.py`)

```bash
cd steambot
streamlit run app.py
```

---

## All Commands Reference

```bash
# --- Ingestion (M1) ---
cd steambot
python -m rag.ingest --reset --scrape-policies

# --- Unit tests (M3) ---
cd steambot
pytest tests/test_actions.py -v

# --- Guardrail tests (M4) ---
pytest guardrails/tests steambot/tests/test_actions.py -q

# --- Golden Q&A eval (M2) ---
cd steambot
pytest rag/evals/run_rag_eval.py -v

# --- Adversarial suite (M4) ---
python -m evals.adversarial.runner
python -m evals.adversarial.report

# --- Full eval pipeline (M4) ---
python -m evals.pipeline.run_all --sample 20

# --- Manual REPL ---
cd steambot
python main.py

# --- Streamlit UI (M5) ---
cd steambot
streamlit run app.py
```

---

## Project Structure

```
LLM-team9-proj/
├── steambot/
│   ├── actions/
│   │   ├── base.py               # dispatch() + ActionResponse schema   (M3)
│   │   ├── refund_handler.py     # 6-step refund state machine           (M3)
│   │   ├── sale_report.py        # sale lookup + Steam API               (M3)
│   │   └── recommendation.py    # game recommendation scorer             (M3)
│   ├── rag/
│   │   ├── ingest.py             # data ingestion + ChromaDB             (M1)
│   │   ├── vector_store.py       # ChromaDB client                       (M1)
│   │   ├── chain.py              # RAG QA chain                          (M2)
│   │   ├── intent_classifier.py  # LLM + keyword intent router           (M2)
│   │   ├── conversation_manager.py  # main pipeline entry point          (M2)
│   │   ├── llm_client.py         # LLM endpoint wrapper                  (M2)
│   │   ├── logger.py             # JSONL structured logging              (M2)
│   │   └── evals/
│   │       └── run_rag_eval.py   # 23-case golden Q&A eval               (M2)
│   ├── state/
│   │   └── session_manager.py   # in-memory + SQLite sessions            (M3)
│   ├── data/
│   │   ├── steam_cache.json      # 150-game dataset                      (M1/M3)
│   │   └── mock_kb.json          # policy KB fallback                    (M1/M2)
│   ├── tests/
│   │   ├── test_actions.py       # M3 unit tests (37 cases)
│   │   └── test_m1_ingestion.py  # M1 ingestion tests
│   ├── main.py                   # REPL for manual testing
│   ├── app.py                    # Streamlit UI (M5 — to be created)
│   ├── steambot.db               # SQLite session store (auto-created)
│   ├── requirements.txt          # Python dependencies
│   └── .env.example              # environment variable template
├── guardrails/
│   ├── types.py                  # shared type contracts                  (M4)
│   ├── prefilter.py              # input pre-filter                       (M4)
│   ├── injection_detector.py     # prompt injection detection             (M4)
│   ├── validator.py              # post-generation validator              (M4)
│   ├── deflection.py             # safe deflection templates              (M4)
│   ├── prompts/
│   │   ├── system_prompt.py      # versioned system prompt loader        (M4)
│   │   └── system_prompt_v1.txt  # Steam-scope constraints               (M4)
│   └── tests/                    # M4 guardrail unit tests
├── evals/
│   ├── adversarial/
│   │   ├── cases.jsonl           # 80 red-team cases                     (M4)
│   │   ├── runner.py             # adversarial runner                    (M4)
│   │   └── report.py            # adversarial report                    (M4)
│   └── pipeline/
│       ├── faithfulness.py       # RAG faithfulness eval                 (M4)
│       ├── relevance.py          # retrieval relevance eval              (M4)
│       ├── multiturn.py          # multi-turn transition eval            (M4)
│       ├── guardrail_quality.py  # guardrail TPR/FPR eval                (M4)
│       └── run_all.py            # consolidated scorecard                (M4)
├── logs/
│   ├── runtime/                  # JSONL runtime logs (auto-generated)
│   └── evals/                    # eval outputs + latest_scorecard.json
├── M3_report.md                  # Member 3 module report
├── M4_report.md                  # Member 4 module report
├── Work_division.md              # team ownership map
├── notices_for_other_modules.md  # M4 integration contract
└── logging_standards.md          # shared logging schema
```

---

## Team

| Member | Module | Scope |
|---|---|---|
| Member 1 | Data & Knowledge Base | Steam Help Center scraping, ChromaDB ingestion, game dataset |
| Member 2 | RAG Pipeline | Intent classifier, RAG chain, ConversationManager, logging |
| Member 3 | Action Handlers & State | Refund state machine, sale report, recommendation, session management |
| Member 4 | Guardrails & Safety | Pre-filter, injection detection, output validation, adversarial evals |
| Member 5 | Frontend & Integration | Streamlit UI, end-to-end wiring, demo |

---

## LLM Endpoint

| Setting | Value |
|---|---|
| URL | `https://rsm-8430-finalproject.bjlkeng.io` |
| Model | `qwen3-30b-a3b-fp8` |
| Auth | Student ID as `LLM_API_KEY` in `.env` |
| Protocol | OpenAI-compatible `/chat/completions` |

---

## Key Design Decisions

**Why 150 games in `steam_cache.json` instead of the full 122K Kaggle CSV?**
The full CSV is 371 MB and cannot be pushed to GitHub (`games.csv` is in `.gitignore`). 150 curated games across 20 genres covers all common recommendation patterns. The ChromaDB swap point in `recommendation.py` is clearly marked for Phase 2 integration.

**Why keyword fallback in intent classifier?**
The LLM endpoint may be unavailable during testing or evaluation runs. The keyword fallback ensures the pipeline always runs, even without network access.

**Why SQLite write-through in SessionManager?**
Streamlit re-runs the entire script on every user interaction. In-memory state would reset on each page render. SQLite ensures refund state machine progress and conversation history survive across Streamlit reruns and process restarts.

**Why scan retrieved KB chunks for injection separately from the user message?**
Retrieved documents are untrusted content — a malicious actor could embed adversarial instructions in a Steam Help Center page clone. Per M4's security contract (`notices_for_other_modules.md`), retrieved snippets must be scanned *before* they are inserted into the LLM prompt context, not after.

**Why `api_key="not-needed"` was wrong and what we changed:**
The teacher's endpoint validates the `api_key` field as a `student_id`. The OpenAI SDK requires the parameter to be present but the value must be a real student ID. `llm_client.py` now reads `LLM_API_KEY` from `.env`.
