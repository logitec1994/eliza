from __future__ import annotations

from lisa.database.connection import Database
from lisa.llm.base import LLMProvider


async def build_status_text(db: Database, llm: LLMProvider) -> str:
    llm_ok = await llm.health_check()
    with db.connect() as conn:
        db_ok = conn.execute("SELECT 1;").fetchone()[0] == 1
        active_tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status IN ('pending', 'dispatching', 'running', 'waiting_user', 'waiting_agent');"
        ).fetchone()[0]
        failed_tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status = 'failed';"
        ).fetchone()[0]
        last_req = conn.execute(
            "SELECT created_at, model, status FROM llm_requests WHERE status = 'ok' ORDER BY id DESC LIMIT 1;"
        ).fetchone()

    last_ok_str = (
        f"{last_req['created_at']} ({last_req['model']})" if last_req is not None else "нет данных"
    )
    return (
        "Статус Lisa:\n"
        f"- LLM endpoint: {'доступен' if llm_ok else 'недоступен'}\n"
        f"- База SQLite: {'ok' if db_ok else 'ошибка'}\n"
        f"- Worker: активен\n"
        f"- Задач в работе/ожидании: {active_tasks}\n"
        f"- Задач с ошибками: {failed_tasks}\n"
        f"- Последний успешный запрос LLM: {last_ok_str}"
    )


def build_diagnostics_text(db: Database) -> str:
    with db.connect() as conn:
        pending_events = conn.execute(
            "SELECT COUNT(*) FROM events WHERE status IN ('pending', 'processing');"
        ).fetchone()[0]
        failed_events = conn.execute(
            "SELECT COUNT(*) FROM events WHERE status = 'failed';"
        ).fetchone()[0]
        stuck_tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status IN ('dispatching', 'running');"
        ).fetchone()[0]
        recent_errors = conn.execute(
            "SELECT id, error_code, error_message, created_at FROM llm_requests WHERE status = 'error' ORDER BY id DESC LIMIT 3;"
        ).fetchall()

    err_lines = (
        "\n".join(
            f"  #{r['id']} [{r['error_code']}] {r['error_message']} ({r['created_at']})"
            for r in recent_errors
        )
        if recent_errors
        else "  нет ошибок"
    )
    return (
        "Диагностика Lisa:\n"
        f"- Outbox в очереди/обработке: {pending_events}\n"
        f"- Outbox с ошибками: {failed_events}\n"
        f"- Зависших/активных задач: {stuck_tasks}\n"
        f"- Последние ошибки LLM:\n{err_lines}"
    )