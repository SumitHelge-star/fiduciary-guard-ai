"""SQLite-backed HITL session store and LangGraph SqliteSaver checkpointer."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver


class SessionExpiredError(RuntimeError):
    """Raised when an HITL session has exceeded its TTL."""


class SessionStore:
    """Multi-worker-safe SQLite store for HITL session metadata and checkpoints."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init_db(self) -> None:
        """Create the hitl_sessions table and initialize LangGraph checkpoint schema."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hitl_sessions (
                    thread_id TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    advisor_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
                """
            )
            saver = SqliteSaver(conn)
            saver.setup()

    def create_checkpointer(self) -> SqliteSaver:
        """Return a WAL-enabled SqliteSaver checkpointer bound to this database."""
        self.init_db()
        conn = self._connect()
        saver = SqliteSaver(conn)
        saver.setup()
        return saver

    def save_session(
        self,
        thread_id: str,
        client_id: str,
        advisor_id: str,
        status: str = "PENDING_APPROVAL",
        ttl_seconds: int = 3600,
    ) -> None:
        """Persist or update HITL session metadata with explicit TTL."""
        self.init_db()
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=ttl_seconds)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO hitl_sessions (
                    thread_id, client_id, advisor_id, status, created_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    status = excluded.status,
                    advisor_id = excluded.advisor_id,
                    expires_at = excluded.expires_at
                """,
                (
                    thread_id,
                    client_id,
                    advisor_id,
                    status,
                    now.isoformat(),
                    expires.isoformat(),
                ),
            )

    def get_session(self, thread_id: str) -> dict[str, Any] | None:
        """Look up a session by thread_id, enforcing TTL expiration."""
        self.init_db()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT thread_id, client_id, advisor_id, status, created_at, expires_at
                FROM hitl_sessions
                WHERE thread_id = ?
                """,
                (thread_id,),
            ).fetchone()
            if row is None:
                return None

            expires_at = datetime.fromisoformat(row["expires_at"])
            if datetime.now(timezone.utc) > expires_at and row["status"] == "PENDING_APPROVAL":
                conn.execute(
                    "UPDATE hitl_sessions SET status = 'EXPIRED' WHERE thread_id = ?",
                    (thread_id,),
                )
                raise SessionExpiredError(f"Session '{thread_id}' has expired")

            return dict(row)

    def update_status(
        self,
        thread_id: str,
        status: str,
        advisor_id: str | None = None,
    ) -> None:
        """Update HITL session status and optional advisor_id."""
        self.init_db()
        with self._connect() as conn:
            if advisor_id:
                conn.execute(
                    "UPDATE hitl_sessions SET status = ?, advisor_id = ? WHERE thread_id = ?",
                    (status, advisor_id, thread_id),
                )
            else:
                conn.execute(
                    "UPDATE hitl_sessions SET status = ? WHERE thread_id = ?",
                    (status, thread_id),
                )

    def clear_sessions(self) -> None:
        """Delete all stored session metadata (for isolated test suites)."""
        self.init_db()
        with self._connect() as conn:
            conn.execute("DELETE FROM hitl_sessions")
