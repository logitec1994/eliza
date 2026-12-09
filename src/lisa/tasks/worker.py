from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from lisa.database.connection import Database
from lisa.database.repositories.tasks_outbox import TaskOutboxRepository

logger = logging.getLogger("lisa.tasks.worker")

TaskHandler = Callable[[dict[str, Any]], Any]


def _run_coro_sync(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class TaskWorker:
    """Atomic lease-based worker supporting priorities, timeouts, retries, and crash recovery."""

    def __init__(
        self,
        *,
        db: Database,
        worker_id: str = "worker-0",
        poll_interval_seconds: float = 0.25,
        lease_seconds: float = 60.0,
        retry_backoff_seconds: float = 2.0,
        repo: TaskOutboxRepository | None = None,
    ) -> None:
        self._db = db
        self._worker_id = worker_id
        self._poll_interval_seconds = poll_interval_seconds
        self._lease_seconds = lease_seconds
        self._retry_backoff_seconds = retry_backoff_seconds
        self._repo = repo or TaskOutboxRepository()
        self._handlers: dict[str, TaskHandler] = {}
        self._stop_event = asyncio.Event()

    def register_handler(self, task_type: str, handler: TaskHandler) -> None:
        self._handlers[task_type] = handler

    def recover_inflight_tasks(self) -> int:
        """Re-queues tasks stuck in dispatching/running or with expired lease."""
        now_iso = datetime.now(UTC).isoformat()
        recovered = 0
        with self._db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, status FROM tasks
                WHERE status IN ('dispatching', 'running')
                  AND (locked_until IS NULL OR locked_until <= ?)
                ORDER BY id ASC;
                """,
                (now_iso,),
            ).fetchall()
            for row in rows:
                tid = int(row["id"])
                prev_status = str(row["status"])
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
                    VALUES (?, ?, 'pending', 'recovered_after_restart_or_lease_expiry');
                    """,
                    (tid, prev_status),
                )
                recovered += 1
        return recovered

    def _claim_next_task(self) -> tuple[int, str, dict[str, Any], int, int, float] | None:
        now = datetime.now(UTC)
        now_iso = now.isoformat()
        lease_until_iso = (now + timedelta(seconds=self._lease_seconds)).isoformat()

        with self._db.transaction() as conn:
            row = conn.execute(
                """
                SELECT id, task_type, payload_json, attempts, max_attempts, timeout_seconds
                FROM tasks
                WHERE status = 'pending'
                  AND next_run_at <= ?
                ORDER BY priority ASC, next_run_at ASC, id ASC
                LIMIT 1;
                """,
                (now_iso,),
            ).fetchone()
            if row is None:
                return None

            task_id = int(row["id"])
            attempts = int(row["attempts"]) + 1
            cur = conn.execute(
                """
                UPDATE tasks
                SET status = 'running',
                    attempts = ?,
                    locked_by = ?,
                    locked_until = ?,
                    started_at = COALESCE(started_at, ?)
                WHERE id = ? AND status = 'pending';
                """,
                (attempts, self._worker_id, lease_until_iso, now_iso, task_id),
            )
            if cur.rowcount == 0:
                return None

            conn.execute(
                """
                INSERT INTO task_events (task_id, from_status, to_status, reason)
                VALUES (?, 'pending', 'running', ?);
                """,
                (task_id, f"claimed_by:{self._worker_id}:attempt:{attempts}"),
            )
            return (
                task_id,
                str(row["task_type"]),
                json.loads(str(row["payload_json"])),
                attempts,
                int(row["max_attempts"]),
                float(row["timeout_seconds"]),
            )

    def _handle_failure(
        self,
        *,
        task_id: int,
        attempts: int,
        max_attempts: int,
        error_msg: str,
        is_timeout: bool,
    ) -> None:
        with self._db.transaction() as conn:
            cur_row = conn.execute("SELECT status FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            if cur_row is None or str(cur_row["status"]) == "cancelled":
                return

            if attempts < max_attempts:
                delay = self._retry_backoff_seconds * (2 ** (attempts - 1))
                next_run = (datetime.now(UTC) + timedelta(seconds=delay)).isoformat()
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'pending',
                        last_error = ?,
                        next_run_at = ?,
                        locked_by = NULL,
                        locked_until = NULL
                    WHERE id = ?;
                    """,
                    (error_msg, next_run, task_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'pending', ?);
                    """,
                    (task_id, f"retry_scheduled:attempt_{attempts}_of_{max_attempts}"),
                )
            else:
                terminal = "timeout" if is_timeout else "failed"
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = ?,
                        last_error = ?,
                        locked_by = NULL,
                        locked_until = NULL,
                        completed_at = ?
                    WHERE id = ?;
                    """,
                    (terminal, error_msg, datetime.now(UTC).isoformat(), task_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', ?, ?);
                    """,
                    (task_id, terminal, "max_attempts_exhausted"),
                )

    def run_once(self) -> bool:
        claimed = self._claim_next_task()
        if claimed is None:
            return False

        task_id, task_type, payload, attempts, max_attempts, timeout_seconds = claimed
        handler = self._handlers.get(task_type)
        if handler is None:
            self._handle_failure(
                task_id=task_id,
                attempts=max_attempts,
                max_attempts=max_attempts,
                error_msg=f"No handler registered for task_type={task_type}",
                is_timeout=False,
            )
            return True

        try:
            raw_res = handler(payload)
            if asyncio.iscoroutine(raw_res):
                result = _run_coro_sync(asyncio.wait_for(raw_res, timeout=timeout_seconds))
            else:
                result = raw_res
        except TimeoutError:
            self._handle_failure(
                task_id=task_id,
                attempts=attempts,
                max_attempts=max_attempts,
                error_msg=f"Task timed out after {timeout_seconds}s",
                is_timeout=True,
            )
            return True
        except Exception as exc:
            logger.error(
                "Task execution error",
                exc_info=exc,
                extra={"component": "worker", "event_type": "task.error", "task_id": task_id},
            )
            retry_attempts = attempts if getattr(exc, "retryable", True) else max_attempts
            self._handle_failure(
                task_id=task_id,
                attempts=retry_attempts,
                max_attempts=max_attempts,
                error_msg=str(exc),
                is_timeout=False,
            )
            return True

        with self._db.transaction() as conn:
            cur_row = conn.execute("SELECT status FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            if cur_row is not None and str(cur_row["status"]) != "cancelled":
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'completed',
                        result_json = ?,
                        locked_by = NULL,
                        locked_until = NULL,
                        completed_at = ?
                    WHERE id = ?;
                    """,
                    (
                        json.dumps(result, ensure_ascii=False),
                        datetime.now(UTC).isoformat(),
                        task_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'completed', 'done');
                    """,
                    (task_id,),
                )
        return True

    async def run_once_async(self) -> bool:
        claimed = self._claim_next_task()
        if claimed is None:
            return False

        task_id, task_type, payload, attempts, max_attempts, timeout_seconds = claimed
        handler = self._handlers.get(task_type)
        if handler is None:
            self._handle_failure(
                task_id=task_id,
                attempts=max_attempts,
                max_attempts=max_attempts,
                error_msg=f"No handler registered for task_type={task_type}",
                is_timeout=False,
            )
            return True

        try:
            raw_result = handler(payload)
            if inspect.isawaitable(raw_result):
                result = await asyncio.wait_for(raw_result, timeout=timeout_seconds)
            else:
                result = raw_result
        except TimeoutError:
            self._handle_failure(
                task_id=task_id,
                attempts=attempts,
                max_attempts=max_attempts,
                error_msg=f"Task timed out after {timeout_seconds}s",
                is_timeout=True,
            )
            return True
        except Exception as exc:
            logger.error(
                "Task execution error",
                exc_info=exc,
                extra={"component": "worker", "event_type": "task.error", "task_id": task_id},
            )
            retry_attempts = attempts if getattr(exc, "retryable", True) else max_attempts
            self._handle_failure(
                task_id=task_id,
                attempts=retry_attempts,
                max_attempts=max_attempts,
                error_msg=str(exc),
                is_timeout=False,
            )
            return True

        with self._db.transaction() as conn:
            cur_row = conn.execute("SELECT status FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            if cur_row is not None and str(cur_row["status"]) != "cancelled":
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'completed', result_json = ?, locked_by = NULL,
                        locked_until = NULL, completed_at = ?
                    WHERE id = ?;
                    """,
                    (
                        json.dumps(result, ensure_ascii=False),
                        datetime.now(UTC).isoformat(),
                        task_id,
                    ),
                )
                conn.execute(
                    """INSERT INTO task_events (task_id, from_status, to_status, reason)
                       VALUES (?, 'running', 'completed', 'done');""",
                    (task_id,),
                )
        return True

    async def run_loop(self) -> None:
        self.recover_inflight_tasks()
        while not self._stop_event.is_set():
            did_work = await self.run_once_async()
            if not did_work:
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._poll_interval_seconds
                    )
                except TimeoutError:
                    pass

    def stop(self) -> None:
        self._stop_event.set()