from __future__ import annotations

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
        idempotency_key: str | None = None,
        event_id: str | None = None,
    ) -> tuple[TaskRecord, bool]:
        with self._db.transaction() as conn:
            task, created = self._repo.create_task(
                conn,
                task_type=task_type,
                title=title,
                payload=payload,
                priority=priority,
                idempotency_key=idempotency_key,
            )
            if created and event_id is not None:
                self._repo.enqueue_event(
                    conn,
                    event_id=event_id,
                    event_type="task.created",
                    payload={"task_id": task.id, "task_type": task.task_type},
                )
            return task, created