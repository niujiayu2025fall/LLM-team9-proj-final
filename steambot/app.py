"""
SteamBot Streamlit Demo (M2 scaffold — M5 will expand this)

Run from steambot/ directory:
    streamlit run app.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st
from rag.conversation_manager import ConversationManager
from rag.llm_client import LLMClient

# ── Page config ──────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="SteamBot",
    page_icon="🎮",
    layout="centered",
)

# ── Session state setup ──────────────────────────────────────────────────────
if "manager" not in st.session_state:
    try:
        llm = LLMClient()
        st.session_state.manager = ConversationManager(llm_client=llm)
        st.session_state.llm_available = True
    except Exception:
        st.session_state.manager = ConversationManager(llm_client=None)
        st.session_state.llm_available = False

if "session_id" not in st.session_state:
    import uuid
    st.session_state.session_id = str(uuid.uuid4())

if "messages" not in st.session_state:
    st.session_state.messages = []

if "last_data" not in st.session_state:
    st.session_state.last_data = {}

# ── Sidebar ──────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("🎮 SteamBot")
    st.caption("Steam Customer Support Assistant")
    st.divider()

    llm_status = "🟢 LLM connected" if st.session_state.llm_available else "🟡 Mock mode (no LLM)"
    st.markdown(f"**Status:** {llm_status}")
    st.markdown(f"**Session:** `{st.session_state.session_id[:8]}...`")

    st.divider()
    st.markdown("**I can help with:**")
    st.markdown("- 💸 Refund requests")
    st.markdown("- 🏷️ Sale & discount checks")
    st.markdown("- 🎯 Game recommendations")

    st.divider()
    if st.button("🔄 New conversation", use_container_width=True):
        import uuid
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.messages = []
        st.session_state.last_data = {}
        st.rerun()

    st.divider()
    st.caption("Try asking:")
    st.code("I want to refund Elden Ring")
    st.code("Is Cyberpunk on sale?")
    st.code("Recommend a game like Hollow Knight")

# ── Header ───────────────────────────────────────────────────────────────────
st.markdown("## 🎮 SteamBot")
st.caption("Ask me about refunds, sales, or game recommendations.")

# ── Structured result panel ───────────────────────────────────────────────────
def render_data_panel(data: dict, intent: str):
    if not data or intent in ("deflection", "out_of_scope", "error", "rag"):
        return

    if intent == "refund_request" and "eligible" in data:
        st.divider()
        if data["eligible"]:
            st.success("✅ Refund Approved")
            col1, col2 = st.columns(2)
            col1.metric("Game", data.get("game", "—"))
            col2.metric("Ticket ID", data.get("ticket_id", "—"))
            col1.metric("Hours Played", f"{data.get('hours_played', 0):.1f}h")
            col2.metric("Purchase Date", data.get("purchase_date", "—"))
        else:
            st.error("❌ Refund Not Eligible")
            st.markdown("**Reasons:**")
            for r in data.get("denial_reasons", []):
                st.markdown(f"- {r}")

    elif intent == "sale_report" and "results" in data:
        st.divider()
        st.markdown("**Sale Results**")
        results = data.get("results", [])
        if results:
            for r in results:
                disc = r.get("discount_percent", 0)
                badge = f"🏷️ -{disc}%" if disc else "💰 Full price"
                st.markdown(f"**{r.get('name', '?')}** — {badge} — ${r.get('price', '?')}")
        not_found = data.get("not_found", [])
        if not_found:
            st.warning(f"Not found: {', '.join(not_found)}")

    elif intent == "game_recommendation" and "recommendations" in data:
        st.divider()
        st.markdown("**Recommendations**")
        for rec in data.get("recommendations", []):
            name = rec.get("name") or rec.get("title", "?")
            genres = ", ".join(rec.get("genres", []))
            score = rec.get("metacritic_score") or rec.get("score", "")
            line = f"🎮 **{name}**"
            if genres:
                line += f" — {genres}"
            if score:
                line += f" — Metacritic: {score}"
            st.markdown(line)

# ── Chat history ─────────────────────────────────────────────────────────────
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

# Render result panel for the last assistant turn
if st.session_state.last_data:
    render_data_panel(
        st.session_state.last_data.get("data", {}),
        st.session_state.last_data.get("intent", ""),
    )

# ── Input ─────────────────────────────────────────────────────────────────────
if prompt := st.chat_input("Ask about refunds, sales, or game recommendations…"):
    # Show user message
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    # Get bot response
    with st.chat_message("assistant"):
        with st.spinner("Thinking…"):
            result = st.session_state.manager.handle_turn(
                st.session_state.session_id, prompt
            )
        st.markdown(result["message"])

        # Show follow-up prompt hint during multi-turn flows
        if result.get("needs_more_input") and result.get("next_prompt"):
            st.caption(f"💬 {result['next_prompt']}")

    st.session_state.messages.append({"role": "assistant", "content": result["message"]})
    st.session_state.last_data = result

    # Rerun to render data panel below history
    st.rerun()
