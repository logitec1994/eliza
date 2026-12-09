import json
import logging
import sys
from pathlib import Path

import pytest

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.llm_usage import LLMUsageRecord, LLMUsageRepository
from lisa.monitoring.logging import JsonFormatter
from lisa.observability.audit import AuditLogger
from lisa.telegram.status_view import (
    RuntimeServiceStatus,
    build_diagnostics_text,
    build_status_text,
)


class HealthyLLM:
    async def health_check(self) -> bool:
        return True


def _record_llm_request(db: Database, *, status: str, is_estimated: bool) -> None:
    usage = LLMUsageRecord(
        provider="test",
        model="test-model",
        role="deep",
        prompt_tokens=None if is_estimated else 100,
        completion_tokens=None if is_estimated else 20,
        total_tokens=None if is_estimated else 120,
        estimated_prompt_tokens=90 if is_estimated else None,
        estimated_completion_tokens=15 if is_estimated else None,
        is_estimated=is_estimated,
        duration_ms=300,
        status=status,  # type: ignore[arg-type]
        error_code="TEST_ERROR" if status == "error" else None,
        error_message=(
            "private prompt content must not appear in diagnostics"
            if status == "error"
            else None
        ),
    )
    with db.transaction() as conn:
        LLMUsageRepository().record_request(conn, usage)


@pytest.mark.asyncio
async def test_status_reports_persisted_actual_and_estimated_usage(tmp_path: Path) -> None:
    db = Database(tmp_path / "monitoring.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    _record_llm_request(db, status="ok", is_estimated=False)
    _record_llm_request(db, status="ok", is_estimated=True)
    _record_llm_request(db, status="error", is_estimated=True)
    status = RuntimeServiceStatus(worker="running", outbox="running", scheduler="running")

    text = await build_status_text(db, HealthyLLM(), status)  # type: ignore[arg-type]

    assert (
        "LLM за 24 часа: запросы=3, ошибки=1, фактические токены=120, "
        "оценочные токены=210"
    ) in text
    assert "Worker: running" in text
    assert "Outbox Dispatcher: running" in text
    assert "Scheduler: running" in text


def test_diagnostics_include_database_backup_runtime_and_safe_error_summary(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "diagnostics.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    audit = AuditLogger(db)
    audit.record(
        action="database.backup.succeeded",
        entity_type="database_backup",
        entity_id="lisa-v9.sqlite3",
        details={"schema_version": 9},
    )
    audit.record(
        action="database.backup.failed",
        entity_type="database_backup",
        details={"error_type": "DatabaseError"},
    )
    _record_llm_request(db, status="error", is_estimated=True)
    runtime = RuntimeServiceStatus(worker="error", outbox="running", scheduler="running")

    text = build_diagnostics_text(db, runtime)

    assert "quick_check=ok" in text
    assert "schema=v9" in text
    assert "Worker=error" in text
    assert "database.backup.failed" in text
    assert "TEST_ERROR" in text
    assert "private prompt content" not in text


def test_structured_file_logs_keep_exception_stack() -> None:
    record = logging.LogRecord(
        name="lisa.test",
        level=logging.ERROR,
        pathname="test.py",
        lineno=1,
        msg="controlled failure",
        args=(),
        exc_info=None,
    )
    try:
        raise RuntimeError("controlled stack detail")
    except RuntimeError:
        record.exc_info = sys.exc_info()

    payload = json.loads(JsonFormatter().format(record))
    assert payload["exc_type"] == "RuntimeError"
    assert "RuntimeError: controlled stack detail" in payload["stack_trace"]
