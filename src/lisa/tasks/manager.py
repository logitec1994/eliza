from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from lisa.database.connection import Database
from lisa.database.repositories.tasks_outbox import TaskOutboxRepository, TaskRecord


class TaskManager:
    def __init__(self, db: Database, repo: TaskOutboxRepository | None = None) -> None:
        self._db = db
        self._repo = repo or TaskOutboxRepository()

    def enqueue(
        self,
        *,
        task_type: str,
        title: str,
        payload: dict[str, Any] | None = None,
        priority: int = 3,
        max_attempts: int = 3,
        timeout_seconds: float = 60.0,
        due_at: datetime | None = None,
        idempotency_key: str | None = None,
        event_id: str | None = None,
    ) -> tuple[TaskRecord, bool]:
        due_iso = (
            due_at.astimezone(timezone.utc).isoformat()
            if due_at is not None
            else datetime.now(timezone.utc).isoformat()
        )
        with self._db.transaction() as conn:
            if idempotency_key is not None:
                existing = conn.execute(
                    "SELECT * FROM tasks WHERE idempotency_key = ?;",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return self._repo._to_task(existing), False

            cur = conn.execute(
                """
                INSERT INTO tasks (
                    task_type, title, payload_json, priority, max_attempts,
                    timeout_seconds, due_at, next_run_at, status, idempotency_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?);
                """,
                (
                    task_type,
                    title,
                    json.dumps(payload or {}, ensure_ascii=False),
                    priority,
                    max(1, max_attempts),
                    max(0.1, float(timeout_seconds)),
                    due_iso,
                    due_iso,
                    idempotency_key,
                ),
            )
            task_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO task_events (task_id, from_status, to_status, reason)
                VALUES (?, NULL, 'pending', 'task_created');
                """,
                (task_id,),
            )
            if event_id is not None:
                self._repo.enqueue_event(
                    conn,
                    event_id=event_id,
                    event_type="task.created",
                    payload={"task_id": task_id, "task_type": task_type},
                )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            assert row is not None
            return self._repo._to_task(row), True

    def cancel(self, task_id: int, *, reason: str = "cancelled_by_user") -> bool:
        with self._db.transaction() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            if row is None:
                return False
            status = str(row["status"])
            if status in ("completed", "failed", "cancelled", "timeout", "rejected"):
                return False
            self._repo.transition_task(
                conn,
                task_id=task_id,
                to_status="cancelled",
                reason=reason,
            )
            conn.execute(
                "UPDATE tasks SET locked_by = NULL, locked_until = NULL WHERE id = ?;",
                (task_id,),
            )
            return True

    def retry(self, task_id: int, *, reset_attempts: bool = False) -> bool:
        with self._db.transaction() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            if row is None:
                return False
            status = str(row["status"])
            if status not in ("failed", "timeout", "cancelled"):
                return False
            if reset_attempts:
                conn.execute("UPDATE tasks SET attempts = 0 WHERE id = ?;", (task_id,))
            conn.execute(
                """
                UPDATE tasks
                SET next_run_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                    locked_by = NULL,
                    locked_until = NULL,
                    completed_at = NULL
                WHERE id = ?;
                """,
                (task_id,),
            )
            self._repo.transition_task(
                conn,
                task_id=task_id,
                to_status="pending",
                reason="manual_retry",
            )
            return True

    def get_task(self, task_id: int) -> TaskRecord | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            return self._repo._to_task(row) if row is not None else None

    def get_task_history(self, task_id: int) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT from_status, to_status, reason, created_at FROM task_events WHERE task_id = ? ORDER BY id ASC;",
                (task_id,),
            ).fetchall()
            return [dict(r) for r in rows]