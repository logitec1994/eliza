import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
from typing import Any

from lisa.application.outbox import OutboxDispatcher
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.tasks.manager import TaskManager
from lisa.tasks.scheduler import ScheduledJobSpec, TaskScheduler
from lisa.tasks.worker import TaskWorker


async def test_priorities_retries_timeouts_cancellation_and_parallel_workers(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "lisa.sqlite3", busy_timeout_ms=5000)
    with db.transaction() as conn:
        apply_migrations(conn)

    tm = TaskManager(db)

    # Priority ordering: priority 1 runs before priority 5
    tm.enqueue(task_type="internal", title="Low", payload={"mode": "echo", "v": "low"}, priority=5)
    tm.enqueue(task_type="internal", title="High", payload={"mode": "echo", "v": "high"}, priority=1)

    executed: list[str] = []
    flaky_calls = 0
    claimed_ids: list[int] = []
    lock = threading.Lock()

    async def unified_handler(payload: dict[str, Any]) -> Any:
        nonlocal flaky_calls
        mode = payload.get("mode")
        if mode == "echo":
            val = str(payload["v"])
            executed.append(val)
            return val
        if mode == "flaky":
            flaky_calls += 1
            if flaky_calls == 1:
                raise RuntimeError("transient glitch")
            return "recovered"
        if mode == "slow":
            await asyncio.sleep(0.5)
            return "too_late"
        if mode == "atomic":
            idx = int(payload["i"])
            with lock:
                claimed_ids.append(idx)
            return idx
        return "ok"

    worker = TaskWorker(db=db, worker_id="w-main", retry_backoff_seconds=0.0)
    worker.register_handler("internal", unified_handler)

    assert worker.run_once() is True
    assert worker.run_once() is True
    assert executed == ["high", "low"]

    # Retry on transient error then succeed on 2nd attempt
    flaky_t, _ = tm.enqueue(
        task_type="internal", title="Flaky", payload={"mode": "flaky"}, max_attempts=2
    )
    assert worker.run_once() is True
    assert tm.get_task(flaky_t.id).status == "pending"  # type: ignore[union-attr]
    assert worker.run_once() is True
    assert tm.get_task(flaky_t.id).status == "completed"  # type: ignore[union-attr]

    # Timeout transitions to 'timeout' when max_attempts=1
    slow_t, _ = tm.enqueue(
        task_type="internal",
        title="Slow",
        payload={"mode": "slow"},
        max_attempts=1,
        timeout_seconds=0.1,
    )
    assert worker.run_once() is True
    assert tm.get_task(slow_t.id).status == "timeout"  # type: ignore[union-attr]

    # Cancellation
    cancel_t, _ = tm.enqueue(task_type="internal", title="To cancel", payload={"mode": "echo", "v": "x"})
    assert tm.cancel(cancel_t.id) is True
    assert tm.get_task(cancel_t.id).status == "cancelled"  # type: ignore[union-attr]

    # Parallel workers claim distinct tasks atomically without duplicates
    for i in range(12):
        tm.enqueue(task_type="internal", title=f"Batch {i}", payload={"mode": "atomic", "i": i})

    def make_worker(name: str) -> TaskWorker:
        w = TaskWorker(db=db, worker_id=name)
        w.register_handler("internal", unified_handler)
        return w

    w1 = make_worker("w1")
    w2 = make_worker("w2")

    def drain(w: TaskWorker) -> None:
        while w.run_once():
            pass

    t1 = threading.Thread(target=drain, args=(w1,))
    t2 = threading.Thread(target=drain, args=(w2,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sorted(claimed_ids) == list(range(12))

    # Scheduler idempotency within the same bucket
    sched = TaskScheduler(tm)
    sched.register(
        ScheduledJobSpec(
            job_name="hourly_maintenance",
            task_type="scheduled",
            title="Hourly cleanup",
            interval_minutes=60,
            payload={},
        )
    )
    fixed_now = datetime(2026, 12, 8, 12, 10, tzinfo=timezone.utc)
    assert len(sched.tick(now=fixed_now)) == 1
    assert len(sched.tick(now=fixed_now + timedelta(minutes=15))) == 0
    assert len(sched.tick(now=fixed_now + timedelta(minutes=65))) == 1

    # Outbox stuck recovery
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO events (event_id, event_type, payload_json, status) VALUES ('stuck-1', 'demo', '{}', 'processing');"
        )
    outbox = OutboxDispatcher(db)
    assert outbox.recover_stuck_events() == 1
    assert await outbox.process_pending() == 1