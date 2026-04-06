"""
SteamBot entry point (Phase 1 smoke test / REPL).
M5 will replace this with the Streamlit app.
"""

from state.session_manager import SessionManager
from actions.base import dispatch


def main():
    sm = SessionManager()
    session = sm.create_session()
    print(f"SteamBot started. Session: {session.session_id}")
    print("Intents: refund_request | sale_report | game_recommendation | quit\n")

    while True:
        intent = input("Intent: ").strip()
        if intent in ("quit", "exit", "q"):
            break

        user_input = input("User input: ").strip()
        sm.append_message(session.session_id, "user", user_input)

        # Build minimal params
        params = {"user_input": user_input}
        if intent == "sale_report":
            names = [n.strip() for n in user_input.split(",") if n.strip()]
            params["game_names"] = names
        elif intent == "game_recommendation":
            params["query"] = user_input

        response = dispatch(intent, params, session)
        sm.append_message(session.session_id, "assistant", response.message)

        print(f"\nBot: {response.message}\n")

        if response.needs_more_input:
            # Continue in multi-turn mode
            while response.needs_more_input:
                user_input = input("You: ").strip()
                sm.append_message(session.session_id, "user", user_input)
                params = {"user_input": user_input}
                response = dispatch(intent, params, session)
                sm.append_message(session.session_id, "assistant", response.message)
                print(f"\nBot: {response.message}\n")


if __name__ == "__main__":
    main()
