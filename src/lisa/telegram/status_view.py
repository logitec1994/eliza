from __future__ import annotations

from dataclasses import dataclass

from lisa.database.connection import Database
from lisa.llm.base import LLMProvider


@dataclass
class RuntimeServiceStatus:
    worker: str = "stopped"
    outbox: str = "stopped"
    scheduler: str = "stopped"


async def build_status_text(
    db: Database,
    llm: LLMProvider,
    runtime_status: RuntimeServiceStatus | None = None,
) -> str:
    llm_ok = await llm.health_check()
    services = runtime_status or RuntimeServiceStatus()
    with db.connect() as conn:
        db_ok = conn.execute("SELECT 1;").fetchone()[0] == 1
        active_tasks = conn.execute(
            """SELECT COUNT(*) FROM tasks
               WHERE status IN (
                   'pending', 'dispatching', 'running', 'waiting_user', 'waiting_agent'
               );"""
        ).fetchone()[0]
        failed_tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status = 'failed';"
        ).fetchone()[0]
        completed_tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status = 'completed';"
        ).fetchone()[0]
        last_req = conn.execute(
            """SELECT created_at, model, status FROM llm_requests
               WHERE status = 'ok' ORDER BY id DESC LIMIT 1;"""
        ).fetchone()
        llm_usage = conn.execute(
            """SELECT COUNT(*) AS calls,
                      COALESCE(SUM(status = 'error'), 0) AS errors,
                      COALESCE(SUM(CASE WHEN is_estimated = 0
                          THEN COALESCE(total_tokens, 0) ELSE 0 END), 0) AS actual_tokens,
                      COALESCE(SUM(CASE WHEN is_estimated = 1
                          THEN COALESCE(estimated_prompt_tokens, 0)
                             + COALESCE(estimated_completion_tokens, 0)
                          ELSE 0 END), 0) AS estimated_tokens
               FROM llm_requests
               WHERE julianday(created_at) >= julianday('now', '-1 day');"""
        ).fetchone()

    last_ok_str = (
        f"{last_req['created_at']} ({last_req['model']})" if last_req is not None else "нет данных"
    )
    return (
        "Статус Lisa:\n"
        f"- LLM endpoint: {'доступен' if llm_ok else 'недоступен'}\n"
        f"- База SQLite: {'ok' if db_ok else 'ошибка'}\n"
        f"- Worker: {services.worker}\n"
        f"- Outbox Dispatcher: {services.outbox}\n"
        f"- Scheduler: {services.scheduler}\n"
        f"- Задач в работе/ожидании: {active_tasks}\n"
        f"- Задач выполнено: {completed_tasks}\n"
        f"- Задач с ошибками: {failed_tasks}\n"
        f"- LLM за 24 часа: запросы={llm_usage['calls']}, ошибки={llm_usage['errors']}, "
        f"фактические токены={llm_usage['actual_tokens']}, "
        f"оценочные токены={llm_usage['estimated_tokens']}\n"
        f"- Последний успешный запрос LLM: {last_ok_str}"
    )


def build_diagnostics_text(
    db: Database,
    runtime_status: RuntimeServiceStatus | None = None,
) -> str:
    with db.connect() as conn:
        pending_events = int(
            conn.execute(
                "SELECT COUNT(*) FROM events WHERE status IN ('pending', 'processing');"
            ).fetchone()[0]
        )
        failed_events = int(
            conn.execute("SELECT COUNT(*) FROM events WHERE status = 'failed';").fetchone()[0]
        )
        stuck_tasks = int(
            conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status IN ('dispatching', 'running');"
            ).fetchone()[0]
        )
        retries_24h = int(
            conn.execute(
                """SELECT COUNT(*) FROM task_events
                   WHERE reason LIKE 'retry_scheduled:%'
                     AND julianday(created_at) >= julianday('now', '-1 day');"""
            ).fetchone()[0]
        )
        task_counts = {
            str(row["status"]): int(row["count"])
            for row in conn.execute(
                "SELECT status, COUNT(*) AS count FROM tasks GROUP BY status;"
            ).fetchall()
        }
        event_counts = {
            str(row["status"]): int(row["count"])
            for row in conn.execute(
                "SELECT status, COUNT(*) AS count FROM events GROUP BY status;"
            ).fetchall()
        }
        schema_version = int(
            conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations;").fetchone()[0]
        )
        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0])
        integrity = str(conn.execute("PRAGMA quick_check;").fetchone()[0])
        recent_errors = conn.execute(
            """SELECT id, error_code, created_at FROM llm_requests
               WHERE status = 'error' ORDER BY id DESC LIMIT 3;"""
        ).fetchall()
        last_database_operation = conn.execute(
            """SELECT action, created_at FROM audit_log
               WHERE action LIKE 'database.backup.%'
                  OR action LIKE 'database.restore.%'
                  OR action LIKE 'database.create.%'
                  OR action LIKE 'database.check.%'
               ORDER BY id DESC LIMIT 1;"""
        ).fetchone()

    services = runtime_status or RuntimeServiceStatus()
    task_summary = (
        ", ".join(f"{key}={value}" for key, value in sorted(task_counts.items())) or "нет"
    )
    event_summary = (
        ", ".join(f"{key}={value}" for key, value in sorted(event_counts.items())) or "нет"
    )
    error_lines = (
        "\n".join(
            f"  #{row['id']} [{row['error_code']}] ({row['created_at']})"
            for row in recent_errors
        )
        if recent_errors
        else "  нет ошибок"
    )
    backup_summary = (
        f"{last_database_operation['action']} ({last_database_operation['created_at']})"
        if last_database_operation is not None
        else "нет операций"
    )
    return (
        "Диагностика Lisa:\n"
        f"- SQLite: quick_check={integrity}, schema=v{schema_version}, journal={journal_mode}\n"
        f"- Runtime: Worker={services.worker}, Outbox={services.outbox}, "
        f"Scheduler={services.scheduler}\n"
        f"- Задачи по статусам: {task_summary}\n"
        f"- Outbox по статусам: {event_summary}\n"
        f"- Outbox в очереди/обработке: {pending_events}; с ошибками: {failed_events}\n"
        f"- Зависших/активных задач: {stuck_tasks}; повторов за 24 часа: {retries_24h}\n"
        f"- Последняя операция backup/restore: {backup_summary}\n"
        f"- Последние ошибки LLM (без текста запроса):\n{error_lines}"
    )