import asyncio
from pathlib import Path
from typing import Any

import pytest

from lisa.bot.main import run_dispatcher_loop, run_worker_loop
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.llm.base import LLMError, LLMProvider
from lisa.tasks.manager import TaskManager
from lisa.tasks.worker import TaskWorker
from lisa.telegram.status_view import RuntimeServiceStatus, build_status_text


class HealthyLLM(LLMProvider):
    async def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        raise NotImplementedError

    async def stream(self, messages: list[dict[str, Any]], **kwargs: Any):
        if False:
            yield ""

    async def health_check(self) -> bool:
        return True


@pytest.mark.asyncio
async def test_worker_lifecycle_processes_async_task_and_stops(tmp_path: Path) -> None:
    db = Database(tmp_path / "worker.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    task_manager = TaskManager(db)
    task, _ = task_manager.enqueue(task_type="internal", title="Async task", payload={})
    completed = asyncio.Event()

    async def handler(payload: dict[str, Any]) -> dict[str, bool]:
        completed.set()
        return {"ok": True}

    worker = TaskWorker(db=db, worker_id="test-worker", poll_interval_seconds=0.01)
    worker.register_handler("internal", handler)
    stop_event = asyncio.Event()
    status = RuntimeServiceStatus()
    loop_task = asyncio.create_task(run_worker_loop(worker, stop_event, status))
    await asyncio.wait_for(completed.wait(), timeout=1)
    stop_event.set()
    worker.stop()
    await asyncio.wait_for(loop_task, timeout=1)

    assert task_manager.get_task(task.id).status == "completed"
    assert status.worker == "stopped"


@pytest.mark.asyncio
async def test_worker_does_not_retry_non_retryable_task_error(tmp_path: Path) -> None:
    db = Database(tmp_path / "non-retryable.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    task_manager = TaskManager(db)
    task, _ = task_manager.enqueue(
        task_type="internal", title="Invalid reflection output", payload={}, max_attempts=3
    )
    calls = 0

    async def handler(payload: dict[str, Any]) -> None:
        nonlocal calls
        calls += 1
        raise LLMError("INVALID_REFLECTION_OUTPUT", "Bad JSON", retryable=False)

    worker = TaskWorker(db=db, worker_id="non-retry-worker")
    worker.register_handler("internal", handler)

    assert await worker.run_once_async() is True
    assert await worker.run_once_async() is False
    record = task_manager.get_task(task.id)
    assert record.status == "failed"
    assert record.attempts == 1
    assert calls == 1


async def test_dispatcher_scheduler_loop_runs_and_reports_stopped() -> None:
    stop_event = asyncio.Event()
    status = RuntimeServiceStatus()
    observed: list[str] = []

    class FakeScheduler:
        def tick(self) -> None:
            observed.append("scheduler")

    class FakeOutbox:
        async def process_pending(self) -> int:
            observed.append("outbox")
            assert status.scheduler == "running"
            assert status.outbox == "running"
            stop_event.set()
            return 0

    await run_dispatcher_loop(
        FakeOutbox(),  # type: ignore[arg-type]
        FakeScheduler(),  # type: ignore[arg-type]
        stop_event,
        status,
        poll_interval_seconds=0.01,
    )

    assert observed == ["scheduler", "outbox"]
    assert status.scheduler == "stopped"
    assert status.outbox == "stopped"


@pytest.mark.asyncio
async def test_status_reports_actual_worker_and_dispatcher_state(tmp_path: Path) -> None:
    db = Database(tmp_path / "status.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    status = RuntimeServiceStatus(worker="running", outbox="error", scheduler="running")

    text = await build_status_text(db, HealthyLLM(), status)

    assert "Worker: running" in text
    assert "Outbox Dispatcher: error" in text
    assert "Scheduler: running" in text
