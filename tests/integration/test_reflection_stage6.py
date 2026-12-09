import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from lisa.application.outbox import OutboxDispatcher
from lisa.core.config import LLMRolesConfig
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.conversations import ConversationRepository
from lisa.database.repositories.identity import IdentityRepository
from lisa.llm.base import LLMChatResponse, LLMProvider, TokenUsage
from lisa.llm.router import LLMRouter
from lisa.memory.manager import MemoryManager
from lisa.reflection.engine import ReflectionEngine
from lisa.tasks.worker import TaskWorker


class MockReflectionLLM(LLMProvider):
    def __init__(self) -> None:
        self.calls = 0
        self.responses: list[str | None] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        role: str = "deep",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMChatResponse:
        self.calls += 1
        if self.responses:
            response = self.responses.pop(0)
            if response is not None:
                return LLMChatResponse(
                    content=response,
                    model="gemma-local",
                    usage=TokenUsage(prompt_tokens=40, completion_tokens=30, total_tokens=70),
                )
        payload = {
            "conversation_summary": "Пользователь настроил NixOS и планирует использовать SQLite",
            "memory_candidates": [
                {
                    "content": "Использует NixOS как основную ОС",
                    "category": "profile",
                    "importance": 4,
                    "confidence": 0.9,
                    "reason": "Явно обсуждалось в сегменте",
                }
            ],
            "contradictions": [],
            "unfinished_tasks": ["Проверить резервное копирование"],
            "observations": [],
            "requires_attention": False,
        }
        return LLMChatResponse(
            content=json.dumps(payload, ensure_ascii=False),
            model="gemma-local",
            usage=TokenUsage(prompt_tokens=40, completion_tokens=30, total_tokens=70),
        )

    async def stream(self, messages: list[dict[str, Any]], **kwargs: Any):
        yield ""

    async def health_check(self) -> bool:
        return True


async def test_reflection_timeout_pending_question_deferral_and_idempotency(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    ident = IdentityRepository()
    conv_repo = ConversationRepository()
    with db.transaction() as conn:
        person, user = ident.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="555", display_name="Alex"
        )
        conv = conv_repo.get_or_create_active(conn, person_id=person.id, user_id=user.id)
        conv_repo.append_message(
            conn,
            conversation_id=conv.id,
            person_id=person.id,
            user_id=user.id,
            role="user",
            content="Я работаю на NixOS и пишу бота на Python",
        )
        # Simulate an active pending_question -> auto-reflection must defer
        conn.execute(
            """
            INSERT INTO pending_questions (person_id, conversation_id, question_text, status)
            VALUES (?, ?, 'Какой порт использует llama.cpp?', 'pending');
            """,
            (person.id, conv.id),
        )

    mock_llm = MockReflectionLLM()
    mock_llm.responses = ["not valid JSON", None]
    router = LLMRouter(mock_llm, LLMRolesConfig(reflection_enabled=True))
    memory = MemoryManager(db)
    engine = ReflectionEngine(db=db, router=router, memory_manager=memory)

    future_now = datetime.now(UTC) + timedelta(minutes=35)
    assert engine.sweep_idle_conversations(now=future_now) == []

    # Resolve pending_question -> next sweep completes segment & emits Outbox event
    with db.transaction() as conn:
        conn.execute(
            "UPDATE pending_questions SET status = 'answered' WHERE person_id = ?;",
            (person.id,),
        )

    completed = engine.sweep_idle_conversations(now=future_now)
    assert completed == [conv.id]

    outbox = OutboxDispatcher(db)
    outbox.subscribe("conversation.completed", engine.handle_conversation_completed_event)
    assert await outbox.process_pending() == 1

    # Re-triggering manual reflection for unchanged messages must be idempotent
    dup_res = engine.schedule_reflection_for_conversation(
        conversation_id=conv.id, person_id=person.id
    )
    assert dup_res is not None
    assert dup_res[1] is False

    worker = TaskWorker(db=db, worker_id="refl-worker")
    worker.register_handler("reflection", engine.execute_reflection_task)
    assert worker.run_once() is True
    assert worker.run_once() is False

    with db.connect() as conn:
        refl_rows = conn.execute("SELECT * FROM reflection_results;").fetchall()
        cand_rows = conn.execute(
            "SELECT * FROM memory_candidates WHERE owner_person_id = ?;", (person.id,)
        ).fetchall()

    assert len(refl_rows) == 1
    assert mock_llm.calls == 2
    assert "NixOS" in refl_rows[0]["conversation_summary"]
    assert len(cand_rows) == 1
    assert cand_rows[0]["status"] == "quarantined"
    assert memory.search(person_id=person.id) == []