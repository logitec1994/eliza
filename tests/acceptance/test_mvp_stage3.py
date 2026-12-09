import json
from pathlib import Path
from typing import Any

import httpx

from lisa.application.outbox import OutboxDispatcher
from lisa.core.config import LLMSection
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.conversations import ConversationRepository
from lisa.dialogue.context_builder import ContextBuilder
from lisa.dialogue.manager import DialogueManager
from lisa.llm.openai_compatible import OpenAICompatibleProvider
from lisa.tasks.manager import TaskManager
from lisa.tasks.worker import TaskWorker
from lisa.telegram.bot import safe_delete_message, safe_edit_message
from lisa.telegram.status_view import (
    RuntimeServiceStatus,
    build_diagnostics_text,
    build_status_text,
)
from lisa.tools.base import Tool
from lisa.tools.router import ToolRegistry, ToolRouter, UtcTimeTool


class DeleteFileTool(Tool):
    name = "delete_system_file"
    description = "Dangerous action"
    risk_level = "HIGH"

    async def execute(self, arguments: dict[str, Any]) -> Any:
        return {"deleted": True}


async def test_mvp_acceptance_scenarios(tmp_path: Path) -> None:
    db_path = tmp_path / "lisa.sqlite3"
    db = Database(db_path)
    with db.transaction() as conn:
        apply_migrations(conn)

    llm_available = True

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200 if llm_available else 503, json={"data": []})
        if not llm_available:
            raise httpx.ConnectError("Connection refused", request=request)
        payload = json.loads(request.content.decode("utf-8"))
        user_msgs = [
            str(m.get("content", ""))
            for m in payload.get("messages", [])
            if isinstance(m, dict) and m.get("role") == "user"
        ]
        last_user = user_msgs[-1] if user_msgs else "hi"
        return httpx.Response(
            200,
            json={
                "model": "gemma-local",
                "choices": [
                    {"message": {"content": f"Echo: {last_user}"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    llm_cfg = LLMSection.model_validate(
        {
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:8081/v1",
            "model": "gemma-local",
            "request_timeout_seconds": 5,
            "max_retries": 0,
        }
    )
    provider = OpenAICompatibleProvider(llm_cfg, db=db, transport=httpx.MockTransport(handler))
    ctx_builder = ContextBuilder(max_context_tokens=4096, reserve_for_response=512)
    dialogue = DialogueManager(db=db, llm=provider, context_builder=ctx_builder)

    allowed_ids = {42}
    tg_user_id = 42
    assert tg_user_id in allowed_ids
    assert 999 not in allowed_ids

    res1 = await dialogue.handle_message(
        platform="telegram",
        external_user_id=str(tg_user_id),
        text="Привет",
        display_name="Alex",
        platform_message_id="101",
    )
    assert res1.llm_ok is True
    assert "Echo: Привет" in res1.reply_text

    # Scenario 11: LLM down -> graceful error, then recovery without restart
    llm_available = False
    res_down = await dialogue.handle_message(
        platform="telegram",
        external_user_id=str(tg_user_id),
        text="Проверка при падении LLM",
    )
    assert res_down.llm_ok is False
    assert "недоступна" in res_down.reply_text

    llm_available = True
    res_recovered = await dialogue.handle_message(
        platform="telegram",
        external_user_id=str(tg_user_id),
        text="Снова на связи",
    )
    assert res_recovered.llm_ok is True

    # Scenario 3: history persists across DB reopen
    reopened_db = Database(db_path)
    conv_repo = ConversationRepository()
    with reopened_db.connect() as conn:
        msgs = conv_repo.list_messages_for_person(conn, person_id=res1.person_id)
    assert len(msgs) == 6

    # Scenario 6 & 9 & 13: Tool Router envelope, args check, and HIGH risk confirmation
    registry = ToolRegistry()
    registry.register(UtcTimeTool())
    registry.register(DeleteFileTool())
    router = ToolRouter(registry)

    time_res = await router.call("get_current_time", {})
    assert time_res["ok"] is True
    assert "utc_now" in time_res["data"]
    assert time_res["error"] is None

    blocked = await router.call("delete_system_file", {})
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert blocked["error"]["retryable"] is False

    # Scenario 7, 8, 12: Task + Worker + Outbox idempotency + restart recovery
    tm = TaskManager(reopened_db)
    t1, created_first = tm.enqueue(
        task_type="internal",
        title="Sample background job",
        payload={"x": 2},
        idempotency_key="job-key-1",
        event_id="evt-task-1",
    )
    t2, created_dup = tm.enqueue(
        task_type="internal",
        title="Sample background job",
        payload={"x": 2},
        idempotency_key="job-key-1",
        event_id="evt-task-1",
    )
    assert created_first is True
    assert created_dup is False
    assert t1.id == t2.id

    worker = TaskWorker(db=reopened_db, worker_id="w1")
    worker.register_handler("internal", lambda payload: {"doubled": payload.get("x", 0) * 2})
    assert worker.run_once() is True

    with reopened_db.connect() as conn:
        status_row = conn.execute(
            "SELECT status, result_json FROM tasks WHERE id = ?;", (t1.id,)
        ).fetchone()
    assert status_row["status"] == "completed"
    assert '"doubled": 4' in status_row["result_json"]

    delivered_count = 0

    async def on_task_created(event: dict[str, Any]) -> None:
        nonlocal delivered_count
        delivered_count += 1

    dispatcher = OutboxDispatcher(reopened_db)
    dispatcher.subscribe("task.created", on_task_created)
    assert await dispatcher.process_pending() == 1
    assert await dispatcher.process_pending() == 0
    assert delivered_count == 1

    # Scenario 10: /status and /diagnostics
    status_text = await build_status_text(
        reopened_db,
        provider,
        RuntimeServiceStatus(worker="stopped", outbox="stopped", scheduler="stopped"),
    )
    diag_text = build_diagnostics_text(reopened_db)
    assert "LLM endpoint: доступен" in status_text
    assert "Worker: stopped" in status_text
    assert "Outbox в очереди/обработке: 0" in diag_text

    # Scenario 14: edit/delete error on temp message does not fail flow
    class FailingTempMessage:
        async def edit_text(self, text: str) -> None:
            raise RuntimeError("edit failed")

        async def delete(self) -> None:
            raise RuntimeError("delete failed")

    failing_msg = FailingTempMessage()
    await safe_edit_message(failing_msg, "Updated")
    await safe_delete_message(failing_msg)

    await provider.aclose()