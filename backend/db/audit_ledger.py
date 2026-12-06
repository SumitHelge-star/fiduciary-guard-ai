"""Append-only, SHA-256 hash-chained SQLite audit ledger for FiduciaryGuard AI."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DEFAULT_DB_PATH = Path(__file__).resolve().parent / "audit_ledger.db"
GENESIS_HASH = "0" * 64


def _compute_row_hash(
    prev_hash: str,
    timestamp: str,
    client_id: str,
    node_name: str,
    action: str,
    payload_json: str,
    status: str,
    advisor_id: str,
) -> str:
    canonical = "|".join(
        [
            prev_hash,
            timestamp,
            client_id,
            node_name,
            action,
            payload_json,
            status,
            advisor_id,
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditLedger:
    """Append-only, tamper-evident SQLite audit ledger with SHA-256 hash chaining."""

    def __init__(self, db_path: str | Path = _DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init_db(self) -> None:
        """Initialize the audit_logs table, hash-chain columns, and immutability triggers."""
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
                    status TEXT NOT NULL,
                    advisor_id TEXT NOT NULL DEFAULT 'system',
                    prev_hash TEXT NOT NULL,
                    row_hash TEXT NOT NULL
                )
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(audit_logs)").fetchall()
            }
            if "advisor_id" not in cols:
                conn.execute(
                    "ALTER TABLE audit_logs ADD COLUMN advisor_id TEXT NOT NULL DEFAULT 'system'"
                )
            if "prev_hash" not in cols:
                conn.execute(
                    f"ALTER TABLE audit_logs ADD COLUMN prev_hash TEXT NOT NULL DEFAULT '{GENESIS_HASH}'"
                )
            if "row_hash" not in cols:
                conn.execute(
                    f"ALTER TABLE audit_logs ADD COLUMN row_hash TEXT NOT NULL DEFAULT '{GENESIS_HASH}'"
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
        advisor_id: str = "system",
    ) -> int:
        """Append a single hash-chained immutable audit event and return its row ID."""
        if not isinstance(payload, dict):
            raise TypeError("payload must be a dictionary")

        timestamp = datetime.now(timezone.utc).isoformat()
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            last = conn.execute(
                "SELECT row_hash FROM audit_logs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(last["row_hash"]) if last is not None else GENESIS_HASH
            row_hash = _compute_row_hash(
                prev_hash=prev_hash,
                timestamp=timestamp,
                client_id=client_id,
                node_name=node_name,
                action=action,
                payload_json=payload_json,
                status=status,
                advisor_id=advisor_id,
            )
            cursor = conn.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, client_id, node_name, action, payload_json,
                    status, advisor_id, prev_hash, row_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    timestamp,
                    client_id,
                    node_name,
                    action,
                    payload_json,
                    status,
                    advisor_id,
                    prev_hash,
                    row_hash,
                ),
            )
            conn.commit()
            if cursor.lastrowid is None:
                raise RuntimeError("Failed to retrieve inserted audit log ID")
            return int(cursor.lastrowid)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_logs_by_client(self, client_id: str) -> list[dict[str, Any]]:
        """Retrieve all audit log entries for a client in chronological order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, timestamp, client_id, node_name, action,
                       payload_json, status, advisor_id, prev_hash, row_hash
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
                "advisor_id": row["advisor_id"],
                "prev_hash": row["prev_hash"],
                "row_hash": row["row_hash"],
            }
            for row in rows
        ]

    def verify_chain_details(self) -> dict[str, Any]:
        """Verify the SHA-256 hash chain across all rows in the ledger."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, timestamp, client_id, node_name, action,
                       payload_json, status, advisor_id, prev_hash, row_hash
                FROM audit_logs
                ORDER BY id ASC
                """
            ).fetchall()

        expected_prev = GENESIS_HASH
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return {
                    "valid": False,
                    "checked_rows": int(row["id"]),
                    "broken_id": int(row["id"]),
                    "reason": "prev_hash mismatch (chain broken or row deleted/reordered).",
                }
            recomputed = _compute_row_hash(
                prev_hash=row["prev_hash"],
                timestamp=row["timestamp"],
                client_id=row["client_id"],
                node_name=row["node_name"],
                action=row["action"],
                payload_json=row["payload_json"],
                status=row["status"],
                advisor_id=row["advisor_id"],
            )
            if recomputed != row["row_hash"]:
                return {
                    "valid": False,
                    "checked_rows": int(row["id"]),
                    "broken_id": int(row["id"]),
                    "reason": "row_hash mismatch (row payload or metadata tampered).",
                }
            expected_prev = row["row_hash"]

        return {
            "valid": True,
            "checked_rows": len(rows),
            "broken_id": None,
            "reason": None,
        }

    def verify_chain(self) -> bool:
        """Return True iff the entire audit ledger hash chain is intact."""
        return bool(self.verify_chain_details()["valid"])
