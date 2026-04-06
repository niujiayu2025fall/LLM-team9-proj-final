"""
SessionManager: in-memory session store backed by SQLite for persistence.
Keyed by session_id; holds conversation history and action state.
"""

import sqlite3
import json
import uuid
from datetime import datetime
from typing import Any, Optional
from dataclasses import dataclass, field, asdict


@dataclass
class Message:
    role: str          # "user" or "assistant"
    content: str
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())


@dataclass
class Session:
    session_id: str
    history: list = field(default_factory=list)          # list[Message]
    action_state: dict = field(default_factory=dict)     # per-action multi-turn state
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())


DB_PATH = "steambot.db"


def _get_conn(db_path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db(db_path: str = DB_PATH) -> None:
    with _get_conn(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id   TEXT PRIMARY KEY,
                history      TEXT NOT NULL DEFAULT '[]',
                action_state TEXT NOT NULL DEFAULT '{}',
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL
            )
        """)
        conn.commit()


class SessionManager:
    """
    Manages conversation sessions.
    - In-memory dict for fast access during a request.
    - SQLite write-through on every state change for crash recovery.
    """

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._sessions: dict = {}   # session_id -> Session
        _init_db(db_path)
        self._load_all_from_db()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create_session(self, session_id: Optional[str] = None) -> Session:
        """Create a new session and persist it immediately."""
        if session_id is None:
            session_id = str(uuid.uuid4())
        if session_id in self._sessions:
            return self._sessions[session_id]
        session = Session(session_id=session_id)
        self._sessions[session_id] = session
        self._write_to_db(session)
        return session

    def get_session(self, session_id: str) -> Optional[Session]:
        """Return the session if it exists, else None."""
        return self._sessions.get(session_id)

    def get_or_create(self, session_id: str) -> Session:
        """Return existing session or create a new one."""
        if session_id in self._sessions:
            return self._sessions[session_id]
        return self.create_session(session_id)

    def update_session(self, session_id: str, action_state: dict) -> Session:
        """Replace action_state for a session and persist."""
        session = self._require(session_id)
        session.action_state = action_state
        session.updated_at = datetime.utcnow().isoformat()
        self._write_to_db(session)
        return session

    def append_message(self, session_id: str, role: str, content: str) -> Session:
        """Append a message to session history and persist."""
        session = self._require(session_id)
        session.history.append(Message(role=role, content=content))
        session.updated_at = datetime.utcnow().isoformat()
        self._write_to_db(session)
        return session

    def delete_session(self, session_id: str) -> None:
        """Remove a session from memory and DB."""
        self._sessions.pop(session_id, None)
        with _get_conn(self.db_path) as conn:
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            conn.commit()

    def list_sessions(self) -> list:
        return list(self._sessions.keys())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _require(self, session_id: str) -> Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Session '{session_id}' not found. Call create_session() first.")
        return session

    def _write_to_db(self, session: Session) -> None:
        history_json = json.dumps([asdict(m) for m in session.history])
        state_json = json.dumps(session.action_state)
        with _get_conn(self.db_path) as conn:
            conn.execute("""
                INSERT INTO sessions (session_id, history, action_state, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    history      = excluded.history,
                    action_state = excluded.action_state,
                    updated_at   = excluded.updated_at
            """, (session.session_id, history_json, state_json,
                  session.created_at, session.updated_at))
            conn.commit()

    def _load_all_from_db(self) -> None:
        """Restore all sessions into memory on startup."""
        with _get_conn(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM sessions").fetchall()
        for row in rows:
            history = [Message(**m) for m in json.loads(row["history"])]
            session = Session(
                session_id=row["session_id"],
                history=history,
                action_state=json.loads(row["action_state"]),
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            self._sessions[session.session_id] = session
