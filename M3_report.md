# Member 3 Report: Action Handlers, State Machine & Session Management

This report summarizes everything implemented for Member 3 so other team members can quickly understand what exists, how it works, and how to integrate with it.

## 1) What Member 3 built

Member 3 delivered:

- A 6-parameter multi-turn refund state machine (`steambot/actions/refund_handler.py`) enforcing Steam's 14-day / 2-hour eligibility policy.
- A single-turn sale report action (`steambot/actions/sale_report.py`) with local cache lookup and optional live Steam Storefront API fallback.
- A single-turn game recommendation action (`steambot/actions/recommendation.py`) backed by a 150-game local dataset with keyword-scored semantic-style ranking.
- A central dispatch router and `ActionResponse` data contract (`steambot/actions/base.py`) used by M2's `ConversationManager` to call all action handlers.
- An in-memory + SQLite session manager (`steambot/state/session_manager.py`) with write-through persistence and full crash recovery.
- Unit test coverage for all of the above (`steambot/tests/test_actions.py`).

## 2) Runtime pipeline placement

Current action flow when M2 routes an action intent:

1. `ConversationManager._handle_action(intent, params, session)` is called (M2).
2. M4 pre-filter and injection checks have already run upstream.
3. `dispatch(intent, params, session)` routes to the appropriate handler:
   - `refund_request` → `RefundHandler`
   - `sale_report` → `SaleReport`
   - `game_recommendation` → `Recommendation`
   - anything else → graceful out-of-scope `ActionResponse`
4. Handler reads/writes `session.action_state` for multi-turn state.
5. `ActionResponse` is returned to M2.
6. M4 post-validator runs on `ActionResponse.message` before final output.

Integration hooks in `steambot/rag/conversation_manager.py` (M2) are clearly marked:

- `# Route to M3 dispatch()`
- `# M4 post-validator on ActionResponse`

## 3) Module-by-module details

## `steambot/actions/base.py`

Primary functions:

- `ActionResponse` dataclass — the shared response schema across all handlers.
- `BaseAction` — abstract base class every handler inherits from.
- `dispatch(intent, params, session) -> ActionResponse` — the single call M2 makes.

`ActionResponse` fields:

| Field | Type | Purpose |
|---|---|---|
| `success` | bool | Whether the action completed successfully |
| `message` | str | Human-readable reply shown to the user |
| `data` | dict | Structured payload for M5 UI panels |
| `needs_more_input` | bool | True when multi-turn action is mid-flow |
| `next_prompt` | str \| None | Question to prompt the user with next turn |
| `action` | str | Echo of the intent that produced this response |

`dispatch()` signature:

```python
dispatch(intent: str, params: dict, session: Session) -> ActionResponse
```

Input:

- `intent`: one of `refund_request | sale_report | game_recommendation | out_of_scope`
- `params`: dict of entities extracted by M2's classifier (e.g. `game_name`, `game_names`, `query`)
- `session`: active `Session` object from `SessionManager`

Output:

- `ActionResponse` — never raises; unknown intents return a graceful fallback message.

Failure behavior:

- Unknown intent → returns `ActionResponse(success=False, ...)` with a polite rejection.

## `steambot/actions/refund_handler.py`

Primary class:

- `RefundHandler(BaseAction)` — 6-step multi-turn state machine.

What it does:

- Collects 5 required slots across successive user turns: `game_name`, `purchase_date`, `hours_played`, `reason`, `order_id` (optional, skippable).
- Validates purchase date and hours against Steam's standard refund policy:
  - Purchase within 14 days (`POLICY_MAX_DAYS = 14`)
  - Less than 2 hours played (`POLICY_MAX_HOURS = 2.0`)
- Returns a mock ticket ID (`REFUND-<8-hex>`) on eligibility, or a policy-grounded denial message.

State machine steps (stored in `session.action_state["refund"]["step"]`):

| Step | Prompt to user |
|---|---|
| 0 | Ask for game name |
| 1 | Ask for purchase date (YYYY-MM-DD) |
| 2 | Ask for hours played |
| 3 | Ask for reason |
| 4 | Ask for order ID (skippable) |
| 5 | Evaluate and return final result |

Input (`params`):

- `user_input`: raw user text for the current step.
- Pre-filled slots (`game_name`, `purchase_date`, etc.) are accepted from M2 entity extraction to fast-forward past already-collected steps.

Output (`ActionResponse`):

- Mid-flow: `success=True, needs_more_input=True, next_prompt=<next question>, data={"collected": {...}}`
- Eligible: `success=True, needs_more_input=False, data={"eligible": True, "ticket_id": "REFUND-...", ...}`
- Ineligible: `success=False, needs_more_input=False, data={"eligible": False, "denial_reasons": [...], ...}`
- Invalid input (bad date / non-numeric hours): `success=False, needs_more_input=True` with re-prompt.

Failure behavior:

- Bad date format: retries with format hint.
- Non-numeric hours: retries with numeric hint.
- Empty reason: retries with nudge.

Date parsing:

- `_parse_date()` accepts: `YYYY-MM-DD`, `MM/DD/YYYY`, `DD/MM/YYYY`, `Month DD YYYY`, `Mon DD YYYY`.

## `steambot/actions/sale_report.py`

Primary class:

- `SaleReport(BaseAction)` — single-turn discount lookup.

What it does:

- Accepts a list of game names.
- Looks them up in `steambot/data/steam_cache.json` (150 curated games) using case-insensitive substring matching.
- Optionally falls back to the live Steam Storefront API (`USE_STEAM_API=true` in `.env`), rate-limited at 1 request per 1.5 seconds (~200 req/5 min).
- Returns a formatted discount table.

Input (`params`):

- `game_names`: list of strings (preferred, set by M2 entity extraction).
- `user_input`: comma-separated fallback if `game_names` is absent.

Output (`ActionResponse`):

- Found: `success=True, message=<formatted table>, data={"results": [...], "not_found": [...]}`
- Not found: `success=False, message=<graceful failure>, data={"not_found": [...]}`
- No input: `success=False, needs_more_input=True` asking for game names.

Table format:

```
Game                                Price   Original   Discount
-------------------------------------------------------------------
Elden Ring                         $26.79     $39.99       -33%
Counter-Strike 2                     Free       Free          —
```

Data source (`steam_cache.json`):

- 150 games with unique appids, covering 20 genres.
- Fields per game: `appid`, `name`, `price`, `original_price`, `discount_percent`, `currency`, `is_free`, `platforms`, `genres`, `metacritic_score`, `steam_rating`.

## `steambot/actions/recommendation.py`

Primary class:

- `Recommendation(BaseAction)` — single-turn game recommendation.

What it does (Phase 1):

- Reads `steambot/data/steam_cache.json`.
- Scores all 150 games using a multi-factor heuristic:
  - `+2.0` per genre keyword match between query and game genre.
  - `+1.0` boost if a liked game shares a genre.
  - `+1.0` per matched platform keyword.
  - `+0.01 × metacritic_score` quality bonus.
  - `+0.005 × steam_rating` user review bonus.
  - `-0.5 per $10` price penalty (prefers cheaper games).
- Excludes games the user already owns (matched from `liked_games`).
- Returns top-5 results sorted by score.

M1 integration point (Phase 2):

```python
# Replace mock_search() with real ChromaDB query:
def chroma_search(query, liked_games, top_k=5):
    from rag.vector_store import get_collection
    collection = get_collection("steam_games")
    results = collection.query(query_texts=[...], n_results=top_k)
    return results["metadatas"][0]
```

Input (`params`):

- `query`: freeform text describing game preferences.
- `liked_games`: list of game names user already likes (excluded from results).

Output (`ActionResponse`):

- Found: `success=True, message=<formatted list>, data={"recommendations": [...], "query": ..., "liked_games": [...]}`
- No results: `success=False, message=<graceful failure>`
- No input at all: `success=False, needs_more_input=True`

Response format per game:

```
1. **Hollow Knight**
   Genre: Metroidvania, Action, Indie, Platformer
   Price: $7.99 (was $14.99, -50% off)
   Platforms: Windows, Mac, Linux
   Metacritic: 87
```

## `steambot/state/session_manager.py`

Primary class:

- `SessionManager` — dual-layer session store (in-memory + SQLite write-through).

What it does:

- Maintains a per-application in-memory `dict[session_id -> Session]` for fast access.
- Writes every state change through to `steambot.db` (SQLite) for crash recovery.
- On startup, restores all sessions from the database.

`Session` dataclass fields:

| Field | Type | Purpose |
|---|---|---|
| `session_id` | str | Unique identifier (UUID or caller-assigned) |
| `history` | list[Message] | Ordered conversation turns (role + content + timestamp) |
| `action_state` | dict | Per-action multi-turn state (e.g. `{"refund": {"step": 2, ...}}`) |
| `created_at` | str | ISO timestamp |
| `updated_at` | str | ISO timestamp, updated on every write |

Public API:

```python
sm = SessionManager()
session = sm.get_or_create(session_id)          # idempotent
sm.append_message(session_id, "user", text)     # write history + persist
sm.update_session(session_id, action_state)     # write state + persist
sm.delete_session(session_id)                   # remove from memory + DB
```

Failure behavior:

- `get_session()` returns `None` for unknown sessions (no exception).
- `update_session()` and `append_message()` raise `KeyError` for unknown session IDs.
- SQLite `INSERT OR REPLACE` upsert ensures no duplicate rows.

SQLite schema:

```sql
CREATE TABLE IF NOT EXISTS sessions (
    session_id   TEXT PRIMARY KEY,
    history      TEXT NOT NULL DEFAULT '[]',
    action_state TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
)
```

## 4) Integration changes made to other modules

File changed: none in other modules' core logic.

M3 is called by M2's `ConversationManager` via:

```python
from actions.base import dispatch, ActionResponse
action_response = dispatch(intent, params, session)
```

M3's `SessionManager` is instantiated inside `ConversationManager.__init__()`:

```python
self.sm = SessionManager()
session = self.sm.get_or_create(session_id)
```

The `ActionResponse` schema is consumed by:

- M2 (`ConversationManager`) to package the reply dict returned to M5.
- M4 (`validator.py`) to run post-generation validation on `ActionResponse.message`.

## 5) Tests implemented

Test file: `steambot/tests/test_actions.py`

Coverage:

| Class | Test cases |
|---|---|
| `TestSessionManager` | create, idempotent create, get_or_create, append, update, persistence across restart, delete, error on missing |
| `TestDispatch` | out_of_scope, unknown intent, refund routing, sale routing, recommendation routing |
| `TestRefundHandler` | step-0 prompt, full eligible flow, ineligible (too many hours), ineligible (too old), bad date retry, bad hours retry |
| `TestParseDate` | ISO format, US format, invalid inputs |
| `TestSaleReport` | known game, discounted game, free game, unknown game, empty input, multiple games, empty format table |
| `TestRecommendation` | RPG query, liked games excluded, empty input, mock_search returns list, liked exclusion in mock_search, free-to-play query, price info in response |

Execution:

```bash
cd steambot
pytest tests/test_actions.py -v
```

## 6) Commands for teammates

Core commands:

- Run all M3 unit tests:
  ```bash
  cd steambot
  pytest tests/test_actions.py -v
  ```

- Run the full pipeline smoke test (requires `.env` with `LLM_API_KEY`):
  ```bash
  cd steambot
  python -c "
  from dotenv import load_dotenv; load_dotenv()
  from rag.conversation_manager import ConversationManager
  cm = ConversationManager()
  print(cm.handle_turn('s1', 'I want a refund for Elden Ring'))
  print(cm.handle_turn('s2', 'Recommend me games like Dark Souls'))
  print(cm.handle_turn('s3', 'Is Cyberpunk 2077 on sale?'))
  "
  ```

- Run the REPL (manual turn-by-turn testing):
  ```bash
  cd steambot
  python main.py
  ```

## 7) Important integration expectations for other members

For Member 2 (RAG Pipeline):

- Call `dispatch(intent, params, session)` — do not call handlers directly.
- Always pass `user_input` in `params` so the refund handler can process the raw text.
- Pass extracted entities (`game_name`, `game_names`, `liked_games`, `query`) in `params` when available — they will fast-forward the state machine.
- Consume `ActionResponse.needs_more_input` and `ActionResponse.next_prompt` to implement the multi-turn loop.

For Member 4 (Guardrails):

- Keep `ActionResponse` key contract stable: `success`, `message`, `data`, `needs_more_input`, `next_prompt`, `action`.
- The refund terminal response always includes `data["eligible"]` (bool) and `data["denial_reasons"]` (list) — use these in validator checks.
- `session.action_state["refund"]["step"]` reflects the current step; M4 can use this for step-transition validation.

For Member 5 (Frontend):

- Never call M3 handlers directly — always go through `ConversationManager.handle_turn()`.
- Use `result["needs_more_input"]` to keep the input box active for multi-turn refund flows.
- Use `result["data"]` to render structured UI panels:
  - `data["eligible"]` + `data["ticket_id"]` → refund outcome card.
  - `data["results"]` → sale report table.
  - `data["recommendations"]` → game card list.

See also:

- `steambot/actions/base.py` — `ActionResponse` field docs
- `steambot/data/steam_cache.json` — full 150-game dataset schema

## 8) Current status

- All 37 unit tests pass.
- Full pipeline tested end-to-end with LLM endpoint (`LLM_API_KEY=student_id`).
- Refund multi-turn flow: 6 steps, eligible/ineligible branches both tested.
- Sale report: cache lookup working; live API ready but disabled by default.
- Recommendation: Phase 1 (keyword scoring) working; Phase 2 (ChromaDB) integration point marked in code.
- Session persistence: in-memory + SQLite write-through confirmed across restart.
