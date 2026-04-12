# SteamBot — AI-Powered Steam Support Agent

**RSM8430H Final Project | Team 9**

A conversational AI agent for Steam customer support. Handles refund eligibility checks, sale/discount lookups, and personalised game recommendations using a full RAG pipeline, multi-turn state machine, and layered safety guardrails.

---

## Quick Start (for the instructor)

```bash
# 1. Clone and install
git clone <repo-url>
cd LLM-team9-proj
pip install -r steambot/requirements.txt

# 2. Create your .env file  (copy and fill in your student ID)
cp steambot/.env.example steambot/.env
# Edit steambot/.env and set:  LLM_API_KEY=<your_student_id>

# 3. Build the knowledge base  (~3–5 min, downloads from HuggingFace automatically)
cd steambot
python -m rag.ingest --reset --scrape-policies --max-games 1000

# 4. Launch the Streamlit UI
streamlit run app.py
```

Open **http://localhost:8501** in your browser.

---

## Bonus: public deploy (password-protected URL)

Deploy a **Streamlit Community Cloud** app (or similar) and turn on the in-app password gate by setting **`APP_PASSWORD`** (environment variable or Streamlit **Secrets**). If `APP_PASSWORD` is unset, the UI behaves as usual for local development.

### Streamlit Community Cloud (typical path)

1. Push the repo to GitHub (instructor/TA must have access).
2. Sign in at [Streamlit Community Cloud](https://streamlit.io/cloud), **New app** → pick this repo and branch.
3. **Main file path:** `steambot/app.py`  
   **Requirements file:** `steambot/requirements.txt`
4. Under **Advanced settings** → **Secrets**, add at least:

   ```toml
   APP_PASSWORD = "choose-a-strong-demo-password"
   LLM_API_KEY = "<student_id_for_course_endpoint>"
   ```

   (Optional) You can also set `LLM_BASE_URL` / `LLM_MODEL` if you ever override defaults.

5. **ChromaDB is already committed** — `steambot/chroma_db/` (761 stratified games, ~11 MB) is checked in to the repo. Streamlit Cloud will clone it automatically; no build command or manual ingest step needed.

6. Submit the **public app URL** and the **demo password** to the instructor (e.g. in Quercus comments or slide footnote).  
   Keep `USE_STEAM_API=false` in Secrets to avoid rate-limit issues during the live demo.

---

## System Architecture

```
User message
     │
     ▼
┌─────────────────────────────────────────────────────┐
│  M4 Pre-filter + Injection Detector                 │
│  Deterministic rules + pattern matching             │
│  BLOCK → safe deflection  |  FLAG → strict mode     │
└────────────────────┬────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────┐
│  M2 Intent Classifier                               │
│  LLM few-shot + keyword regex fallback              │
│  → refund_request | sale_report |                   │
│    game_recommendation | out_of_scope               │
└──────────┬──────────────────────┬───────────────────┘
           │ action intents        │ policy questions
           ▼                       ▼
┌────────────────────┐   ┌─────────────────────────────┐
│  M3 Action Router  │   │  M2 RAG Chain               │
│  RefundHandler     │   │  M1 ChromaDB retrieve top-4 │
│  SaleReport        │   │  M4 scan retrieved snippets │
│  Recommendation    │   │  LLM answer + citations     │
│  SessionManager    │   └─────────────┬───────────────┘
└────────┬───────────┘                 │
         │                             │
         ▼                             ▼
┌─────────────────────────────────────────────────────┐
│  M4 Post-Validator                                  │
│  Schema check + grounding + citation validity       │
│  pass → release  |  fail → retry → safe deflection  │
└────────────────────┬────────────────────────────────┘
                     │
                     ▼
┌─────────────────────────────────────────────────────┐
│  M5 Streamlit UI  (app.py)                          │
│  Steam dark theme · chat bubbles · structured cards  │
└─────────────────────────────────────────────────────┘
                     │
         JSONL runtime logs + SQLite sessions
```

---

## Prerequisites

- Python 3.10 or higher
- Internet access (for HuggingFace game dataset download and LLM endpoint)

Install all dependencies:

```bash
pip install -r steambot/requirements.txt
```

---

## Environment Setup

Create `steambot/.env` from the template:

```bash
cp steambot/.env.example steambot/.env
```

Edit `steambot/.env`:

```
LLM_BASE_URL=https://rsm-8430-finalproject.bjlkeng.io
LLM_MODEL=qwen3-30b-a3b-fp8
LLM_API_KEY=<your_student_id>          # ← fill this in
USE_STEAM_API=false
CHROMA_DB_PATH=./chroma_db
CHROMA_COLLECTION=steam_games
```

> **Note:** `.env` is in `.gitignore` and is never committed. Every user must create their own.

---

## Step 1 — Build the Knowledge Base (M1)

This step populates ChromaDB with policy documents and game data.

```bash
cd steambot
python -m rag.ingest --reset --scrape-policies --max-games 1000
```

**What happens:**

| Step | Source | Result |
|------|--------|--------|
| Policy scraping | 50+ Steam Help Center pages | ~326 chunks in `steam_policies` collection |
| Game ingestion | FronkonGames/steam-games-dataset (122K titles on HuggingFace) | 1,000 games stratified across 19 genres in `steam_games` collection |

**Game ingestion is automatic** — if `steambot/data/steam_games.csv` is not present locally, the ingestion script streams from the [FronkonGames/steam-games-dataset](https://huggingface.co/datasets/FronkonGames/steam-games-dataset) (CC BY 4.0) on HuggingFace and applies stratified genre sampling so the result is representative of the full 122K dataset.

**Options:**

```bash
# Faster (skip scraping, use cached policy docs if already scraped)
python -m rag.ingest --reset --max-games 1000

# More games (takes longer)
python -m rag.ingest --reset --max-games 5000

# Full 122K dataset (~1 hour on CPU)
python -m rag.ingest --reset --max-games 0

# Offline mode — use local CSV or 150-game fallback cache
python -m rag.ingest --reset --no-auto-download
```

Expected output:

```
{
  "policy_source": "scraped",
  "policy_records_upserted": 326,
  "games_source": "huggingface_stratified",
  "game_records_upserted": 943
}
```

---

## Step 2 — Run the Streamlit UI (M5)

```bash
cd steambot
streamlit run app.py
```

Open **http://localhost:8501**

**Demo scenarios available in the sidebar:**

| Button | What it tests |
|--------|--------------|
| Refund Request | Multi-turn state machine (6 steps) |
| Sale Check | Single-turn price lookup |
| Game Recommendations | Semantic search + LLM narrative |
| Guardrail Test | Prompt injection → blocked by M4 |
| Policy Question | RAG chain with citation |

---

## Step 3 — Run Tests

```bash
cd steambot

# M3 unit tests (37 cases: SessionManager, dispatch, RefundHandler, SaleReport, Recommendation)
pytest tests/test_actions.py -v

# M4 guardrail tests
cd ..
pytest guardrails/tests steambot/tests/test_actions.py -q

# M2 RAG golden Q&A eval (23 cases)
cd steambot
python -m rag.evals.run_rag_eval

# M4 adversarial suite (80 red-team cases)
cd ..
python -m evals.adversarial.runner
python -m evals.adversarial.report

# Full eval pipeline (faithfulness, relevance, multiturn, guardrail quality)
python -m evals.pipeline.run_all --sample 20
```

---

## Module Details

### M1 — Data & Knowledge Base
**Files:** `steambot/rag/ingest.py`, `steambot/rag/vector_store.py`, `steambot/data/`

- Scrapes 50+ Steam Help Center pages, chunks and embeds into ChromaDB (`steam_policies`, ~326 chunks)
- Ingests games from FronkonGames 122K dataset with stratified genre sampling into ChromaDB (`steam_games`)
- Embedding model: `sentence-transformers/all-MiniLM-L6-v2`
- Fallback: `data/mock_kb.json` (30 policy chunks) and `data/steam_cache.json` (150 games) if network unavailable

### M2 — RAG Pipeline & Intent Classification
**Files:** `steambot/rag/chain.py`, `steambot/rag/intent_classifier.py`, `steambot/rag/conversation_manager.py`, `steambot/rag/llm_client.py`, `steambot/rag/logger.py`

- **Intent classifier:** LLM few-shot classification → 4 intents; keyword-regex fallback when LLM unavailable
- **RAG chain:** ChromaDB retrieve (top-4) → system prompt inject → LLM generate → citation extract
- **ConversationManager:** single entry point `handle_turn(session_id, message) → dict`; integrates all M4 guardrail calls in correct order
- **LLMClient:** OpenAI-compatible wrapper for `qwen3-30b-a3b-fp8`; reads `LLM_API_KEY` from `.env`
- **Logger:** structured JSONL logs under `logs/runtime/YYYY-MM-DD/`

**M5 integration:**
```python
from rag.conversation_manager import ConversationManager
cm = ConversationManager()
result = cm.handle_turn(session_id, user_message)
# result keys: message, intent, needs_more_input, next_prompt, data
```

### M3 — Action Handlers & State Machine
**Files:** `steambot/actions/`, `steambot/state/session_manager.py`

- **`dispatch(intent, params, session)`** — central router; never raises
- **`RefundHandler`** — 6-step multi-turn state machine; enforces Steam 14-day / 2-hour policy; issues mock ticket `REFUND-<hex>`
- **`SaleReport`** — single-turn; cache lookup + optional live Steam Storefront API
- **`Recommendation`** — ChromaDB semantic search (all-MiniLM-L6-v2) + LLM narrative; keyword fallback
- **`SessionManager`** — in-memory dict + SQLite write-through (`steambot.db`); survives restarts

**`ActionResponse` schema** (consumed by M4 validator and M5 UI):

| Field | Type | Meaning |
|-------|------|---------|
| `success` | bool | Action completed |
| `message` | str | Reply shown to user |
| `data` | dict | Structured payload for UI panels |
| `needs_more_input` | bool | True = mid multi-turn flow |
| `next_prompt` | str\|None | Next question for user |
| `action` | str | Intent echo |

### M4 — Guardrails & Safety
**Files:** `guardrails/`, `evals/`

- **Pre-filter** (`prefilter.py`): deterministic regex; detect out-of-scope and injection patterns; `allow | flag | block`; fail-open
- **Injection detector** (`injection_detector.py`): scans user message AND retrieved KB snippets separately; fail-safe to `flag`
- **Output validator** (`validator.py`): post-generation gate for RAG path (citation validity, grounding) and action path (schema, refund terminal fields); `allow | retry | fallback | block`
- **Deflection** (`deflection.py`): template safe responses for 5 rejection categories
- **System prompt** (`guardrails/prompts/system_prompt_v1.txt`): versioned Steam-scope constraints
- **Adversarial suite:** 80 cases across 5 categories (prompt injection, out-of-scope, policy boundary, hallucination-inducing, benign control)
- **Eval pipeline:** faithfulness, relevance, multiturn, guardrail_quality; writes `logs/evals/latest_scorecard.json`

### M5 — Streamlit Frontend
**File:** `steambot/app.py`

- Steam dark theme UI (authentic #1b2838 color scheme)
- Chat interface with session memory
- Structured result panels: refund outcome card, sale table, game recommendation cards, guardrail deflection badges
- One-click demo scenarios in sidebar
- Handles `needs_more_input=True` for multi-turn refund flow

---

## All Commands Reference

```bash
# --- Setup ---
pip install -r steambot/requirements.txt
cp steambot/.env.example steambot/.env      # then edit LLM_API_KEY

# --- Knowledge base (M1) ---
cd steambot
python -m rag.ingest --reset --scrape-policies --max-games 1000

# --- Streamlit UI (M5) ---
cd steambot
streamlit run app.py

# --- Unit tests (M3) ---
cd steambot
pytest tests/test_actions.py -v

# --- Guardrail tests (M4) ---
pytest guardrails/tests steambot/tests/test_actions.py -q

# --- RAG eval (M2) ---
cd steambot
python -m rag.evals.run_rag_eval --llm

# --- Adversarial eval (M4) ---
python -m evals.adversarial.runner
python -m evals.adversarial.report

# --- Full eval pipeline (M4) ---
python -m evals.pipeline.run_all --sample 20

# --- Manual REPL (no UI) ---
cd steambot
python main.py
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
│   │   └── recommendation.py    # ChromaDB semantic search + LLM picks   (M3)
│   ├── rag/
│   │   ├── ingest.py             # M1 ingestion: scrape + HuggingFace    (M1)
│   │   ├── vector_store.py       # ChromaDB client wrapper               (M1)
│   │   ├── chain.py              # RAG QA chain                          (M2)
│   │   ├── intent_classifier.py  # LLM + keyword intent router           (M2)
│   │   ├── conversation_manager.py # main pipeline entry point           (M2)
│   │   ├── llm_client.py         # LLM endpoint wrapper                  (M2)
│   │   ├── logger.py             # JSONL structured logging              (M2)
│   │   └── evals/
│   │       └── run_rag_eval.py   # 23-case golden Q&A eval               (M2)
│   ├── state/
│   │   └── session_manager.py   # in-memory + SQLite sessions            (M3)
│   ├── data/
│   │   ├── steam_cache.json      # 150-game fallback dataset             (M1/M3)
│   │   └── mock_kb.json          # 30-chunk policy fallback              (M1/M2)
│   ├── tests/
│   │   ├── test_actions.py       # 37 M3 unit tests
│   │   └── test_m1_ingestion.py  # M1 ingestion tests
│   ├── app.py                    # Streamlit UI                          (M5)
│   ├── main.py                   # CLI REPL for manual testing
│   ├── requirements.txt          # all Python dependencies
│   ├── steambot.db               # SQLite session store (auto-created)
│   └── .env.example              # environment variable template
├── guardrails/
│   ├── types.py                  # shared type contracts                  (M4)
│   ├── prefilter.py              # input pre-filter                       (M4)
│   ├── injection_detector.py     # prompt injection detection             (M4)
│   ├── validator.py              # post-generation validator              (M4)
│   ├── deflection.py             # safe deflection templates              (M4)
│   ├── prompts/
│   │   ├── system_prompt.py      # versioned prompt loader               (M4)
│   │   └── system_prompt_v1.txt  # Steam-scope constraints               (M4)
│   └── tests/                    # M4 guardrail unit tests
├── evals/
│   ├── adversarial/
│   │   ├── cases.jsonl           # 80 red-team cases                     (M4)
│   │   ├── runner.py             # adversarial eval runner               (M4)
│   │   └── report.py            # results reporter                      (M4)
│   └── pipeline/
│       ├── faithfulness.py       # RAG faithfulness evaluator            (M4)
│       ├── relevance.py          # retrieval relevance evaluator         (M4)
│       ├── multiturn.py          # multi-turn transition evaluator       (M4)
│       ├── guardrail_quality.py  # TPR/FPR guardrail metrics             (M4)
│       └── run_all.py            # consolidated scorecard                (M4)
├── logs/
│   ├── runtime/                  # JSONL runtime logs (auto-generated)
│   └── evals/                    # eval outputs + latest_scorecard.json
├── M3_report.md                  # Member 3 module report
├── M4_report.md                  # Member 4 module report
├── Work_division.md              # team ownership
└── notices_for_other_modules.md  # M4 integration contract
```

---

## LLM Endpoint

| Setting | Value |
|---------|-------|
| URL | `https://rsm-8430-finalproject.bjlkeng.io` |
| Model | `qwen3-30b-a3b-fp8` |
| Auth | Student ID as `LLM_API_KEY` in `.env` |
| Protocol | OpenAI-compatible `/chat/completions` |

The `api_key` field is required by the OpenAI Python SDK but the value must be a valid student ID (not `"not-needed"`). Each team member uses their own student ID.

---

## Game Dataset

The games knowledge base uses the [FronkonGames/steam-games-dataset](https://huggingface.co/datasets/FronkonGames/steam-games-dataset) (122,000+ Steam titles, CC BY 4.0). The ingestion pipeline streams from HuggingFace and applies stratified genre sampling so the ChromaDB collection is representative across all major game genres (Action, RPG, Strategy, Indie, Simulation, etc.).

Default configuration (`--max-games 1000`) ingests ~943 games across 19 genre buckets in 3–5 minutes. The same pipeline scales to the full 122K with `--max-games 0`.

---

## Troubleshooting

**`Error: Invalid student_id`**
→ Your `LLM_API_KEY` in `.env` is wrong. Set it to your student ID number.

**Page loads but can't click anything (Streamlit UI)**
→ Google Fonts CDN is blocked on your network. This is already fixed in `app.py` (CDN import removed). Make sure you have the latest code: `git pull`.

**`game_records_upserted: 116` (only 116 games)**
→ HuggingFace download did not run; fell back to `steam_cache.json`. Ensure `datasets` is installed (`pip install datasets`) and you have internet access, then re-run ingestion.

**ChromaDB errors on startup**
→ Delete `steambot/chroma_db/` and re-run `python -m rag.ingest --reset --max-games 1000`.

**Streamlit shows errors about missing modules**
→ Make sure you run `streamlit run app.py` from inside the `steambot/` directory, not the project root.
