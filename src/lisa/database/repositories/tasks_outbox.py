from __future__ import annotations

from dataclasses import dataclass
import json
import sqlite3
from typing import Any


@dataclass(frozen=True)
class TaskRecord:
    id: int
    task_type: str
    title: str
    status: str
    priority: int
    attempts: int
    idempotency_key: str | None
    last_error: str | None


class TaskOutboxRepository:
    def create_task(
        self,
        conn: sqlite3.Connection,
        *,
        task_type: str,
        title: str,
        payload: dict[str, Any] | None = None,
        priority: int = 3,
        idempotency_key: str | None = None,
    ) -> tuple[TaskRecord, bool]:
        if idempotency_key is not None:
            existing = conn.execute(
                "SELECT * FROM tasks WHERE idempotency_key = ?;",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return self._to_task(existing), False

        cur = conn.execute(
            """
            INSERT INTO tasks (task_type, title, payload_json, priority, status, idempotency_key)
            VALUES (?, ?, ?, ?, 'pending', ?);
            """,
            (task_type, title, json.dumps(payload or {}, ensure_ascii=False), priority, idempotency_key),
        )
        task_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO task_events (task_id, from_status, to_status, reason)
            VALUES (?, NULL, 'pending', 'task_created');
            """,
            (task_id,),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
        assert row is not None
        return self._to_task(row), True

    def transition_task(
        self,
        conn: sqlite3.Connection,
        *,
        task_id: int,
        to_status: str,
        reason: str | None = None,
        error: str | None = None,
    ) -> TaskRecord:
        row = conn.execute("SELECT status FROM tasks WHERE id = ?;", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"Task {task_id} not found")
        from_status = str(row["status"])

        conn.execute(
            """
            UPDATE tasks
            SET status = ?,
                last_error = COALESCE(?, last_error),
                started_at = CASE WHEN ? = 'running' AND started_at IS NULL
                    THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now') ELSE started_at END,
                completed_at = CASE WHEN ? IN ('completed', 'failed', 'cancelled', 'timeout', 'rejected')
                    THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now') ELSE completed_at END
            WHERE id = ?;
            """,
            (to_status, error, to_status, to_status, task_id),
        )
        conn.execute(
            """
            INSERT INTO task_events (task_id, from_status, to_status, reason)
            VALUES (?, ?, ?, ?);
            """,
            (task_id, from_status, to_status, reason),
        )
        updated = conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
        assert updated is not None
        return self._to_task(updated)

    def enqueue_event(
        self,
        conn: sqlite3.Connection,
        *,
        event_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO events (event_id, event_type, payload_json, status)
            VALUES (?, ?, ?, 'pending');
            """,
            (event_id, event_type, json.dumps(payload or {}, ensure_ascii=False)),
        )
        return cur.rowcount > 0

    @staticmethod
    def _to_task(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=int(row["id"]),
            task_type=str(row["task_type"]),
            title=str(row["title"]),
            status=str(row["status"]),
            priority=int(row["priority"]),
            attempts=int(row["attempts"]),
            idempotency_key=str(row["idempotency_key"])
            if row["idempotency_key"] is not None
            else None,
            last_error=str(row["last_error"]) if row["last_error"] is not None else None,
        )