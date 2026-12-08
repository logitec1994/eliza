from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from lisa.tasks.manager import TaskManager


def _normalize_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class ScheduledJobSpec:
    job_name: str
    task_type: str
    title: str
    interval_minutes: int
    payload: dict[str, Any] = field(default_factory=dict)
    priority: int = 4

    def __post_init__(self) -> None:
        if not self.job_name.strip():
            raise ValueError("job_name must not be empty")
        if self.interval_minutes <= 0:
            raise ValueError("interval_minutes must be > 0")


class TaskScheduler:
    """Enqueues periodic `scheduled` tasks into the unified `tasks` table idempotently."""

    def __init__(self, task_manager: TaskManager) -> None:
        self._tm = task_manager
        self._jobs: list[ScheduledJobSpec] = []

    def register(self, spec: ScheduledJobSpec) -> None:
        self._jobs.append(spec)

    def tick(self, *, now: datetime | None = None) -> list[int]:
        current = _normalize_utc(now)
        created_ids: list[int] = []
        bucket_seconds = 0
        for job in self._jobs:
            bucket_seconds = job.interval_minutes * 60
            bucket = int(current.timestamp() // bucket_seconds)
            idem_key = f"scheduled:{job.job_name}:bucket:{bucket}"
            task, created = self._tm.enqueue(
                task_type=job.task_type,
                title=job.title,
                payload=job.payload,
                priority=job.priority,
                idempotency_key=idem_key,
            )
            if created:
                created_ids.append(task.id)
        return created_ids