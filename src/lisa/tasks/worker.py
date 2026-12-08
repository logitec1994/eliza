from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
from typing import Any

from concurrent.futures import ThreadPoolExecutor

from lisa.database.connection import Database
from lisa.database.repositories.tasks_outbox import TaskOutboxRepository

logger = logging.getLogger("lisa.tasks.worker")

def _run_coro_sync(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()

TaskHandler = Callable[[dict[str, Any]], Awaitable[Any]]


class TaskWorker:
    """Single-worker loop over unified `tasks` table with crash/restart recovery."""

    def __init__(
        self,
        *,
        db: Database,
        worker_id: str = "worker-0",
        poll_interval_seconds: float = 0.25,
        repo: TaskOutboxRepository | None = None,
    ) -> None:
        self._db = db
        self._worker_id = worker_id
        self._poll_interval_seconds = poll_interval_seconds
        self._repo = repo or TaskOutboxRepository()
        self._handlers: dict[str, TaskHandler] = {}
        self._stop_event = asyncio.Event()

    def register_handler(self, task_type: str, handler: TaskHandler) -> None:
        self._handlers[task_type] = handler

    def recover_inflight_tasks(self) -> int:
        """Re-queue tasks that were stuck in dispatching/running across a restart."""
        recovered = 0
        with self._db.transaction() as conn:
            rows = conn.execute(
                "SELECT id FROM tasks WHERE status IN ('dispatching', 'running') ORDER BY id ASC;"
            ).fetchall()
            for row in rows:
                tid = int(row["id"])
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'pending', locked_by = NULL, locked_until = NULL
                    WHERE id = ?;
                    """,
                    (tid,),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'pending', 'recovered_after_restart');
                    """,
                    (tid,),
                )
                recovered += 1
        return recovered

    def run_once(self) -> bool:
        """Claims and executes one pending task synchronously for deterministic testing/ticks."""
        with self._db.transaction() as conn:
            row = conn.execute(
                """
                SELECT id, task_type, payload_json, attempts, max_attempts
                FROM tasks
                WHERE status = 'pending'
                ORDER BY priority ASC, id ASC
                LIMIT 1;
                """
            ).fetchone()
            if row is None:
                return False

            task_id = int(row["id"])
            task_type = str(row["task_type"])
            payload = json.loads(str(row["payload_json"]))
            attempts = int(row["attempts"]) + 1

            conn.execute(
                """
                UPDATE tasks
                SET status = 'running',
                    attempts = ?,
                    locked_by = ?,
                    started_at = COALESCE(started_at, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                WHERE id = ?;
                """,
                (attempts, self._worker_id, task_id),
            )
            conn.execute(
                """
                INSERT INTO task_events (task_id, from_status, to_status, reason)
                VALUES (?, 'pending', 'running', ?);
                """,
                (task_id, f"claimed_by:{self._worker_id}"),
            )

        handler = self._handlers.get(task_type)
        if handler is None:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'failed',
                        last_error = ?,
                        completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE id = ?;
                    """,
                    (f"No handler registered for task_type={task_type}", task_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'failed', 'missing_handler');
                    """,
                    (task_id,),
                )
            return True

        try:
            raw_result = handler(payload)
            result = _run_coro_sync(raw_result) if asyncio.iscoroutine(raw_result) else raw_result
        except Exception as exc:
            logger.error(
                "Task failed",
                exc_info=exc,
                extra={"component": "worker", "event_type": "task.failed", "task_id": task_id},
            )
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'failed',
                        last_error = ?,
                        completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE id = ?;
                    """,
                    (str(exc), task_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'failed', 'handler_exception');
                    """,
                    (task_id,),
                )
            return True

        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'completed',
                    result_json = ?,
                    completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE id = ?;
                """,
                (json.dumps(result, ensure_ascii=False), task_id),
            )
            conn.execute(
                """
                INSERT INTO task_events (task_id, from_status, to_status, reason)
                VALUES (?, 'running', 'completed', 'done');
                """,
                (task_id,),
            )
        return True

    async def run_loop(self) -> None:
        self.recover_inflight_tasks()
        while not self._stop_event.is_set():
            did_work = await asyncio.to_thread(self.run_once)
            if not did_work:
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._poll_interval_seconds
                    )
                except TimeoutError:
                    pass

    def stop(self) -> None:
        self._stop_event.set()