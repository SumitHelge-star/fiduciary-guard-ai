"""Append-only SQLite audit ledger for FiduciaryGuard AI."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DEFAULT_DB_PATH = Path(__file__).resolve().parent / "audit_ledger.db"


class AuditLedger:
    """Append-only SQLite audit log enforcing fiduciary event immutability."""

    def __init__(self, db_path: str | Path = _DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        """Initialize the audit_logs table and append-only immutability triggers."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    client_id TEXT NOT NULL,
                    node_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS prevent_audit_logs_update
                BEFORE UPDATE ON audit_logs
                BEGIN
                    SELECT RAISE(ABORT, 'audit_logs is append-only and immutable');
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS prevent_audit_logs_delete
                BEFORE DELETE ON audit_logs
                BEGIN
                    SELECT RAISE(ABORT, 'audit_logs is append-only and immutable');
                END
                """
            )

    def log_event(
        self,
        client_id: str,
        node_name: str,
        action: str,
        payload: dict[str, Any],
        status: str,
    ) -> int:
        """Append a single immutable audit event and return its row ID."""
        if not isinstance(payload, dict):
            raise TypeError("payload must be a dictionary")

        timestamp = datetime.now(timezone.utc).isoformat()
        payload_json = json.dumps(payload, ensure_ascii=False)

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, client_id, node_name, action, payload_json, status
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (timestamp, client_id, node_name, action, payload_json, status),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("Failed to retrieve inserted audit log ID")
            return int(cursor.lastrowid)

    def get_logs_by_client(self, client_id: str) -> list[dict[str, Any]]:
        """Retrieve all audit log entries for a client in chronological order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, timestamp, client_id, node_name, action, payload_json, status
                FROM audit_logs
                WHERE client_id = ?
                ORDER BY id ASC
                """,
                (client_id,),
            ).fetchall()

        return [
            {
                "id": row["id"],
                "timestamp": row["timestamp"],
                "client_id": row["client_id"],
                "node_name": row["node_name"],
                "action": row["action"],
                "payload": json.loads(row["payload_json"]),
                "status": row["status"],
            }
            for row in rows
        ]
