from pathlib import Path
from typing import Any

from lisa.core.config import LLMRolesConfig
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.conversations import ConversationRepository
from lisa.database.repositories.identity import IdentityRepository
from lisa.llm.base import LLMChatResponse, LLMProvider, TokenUsage
from lisa.llm.router import LLMRouter
from lisa.memory.manager import MemoryManager
from lisa.reflection.engine import ReflectionEngine
from lisa.tasks.manager import TaskManager
from lisa.tasks.worker import TaskWorker


class InvalidReflectionLLM(LLMProvider):
    def __init__(self) -> None:
        self.calls = 0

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
        return LLMChatResponse(
            content="not JSON",
            model="local-test",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=4, total_tokens=14),
        )

    async def stream(self, messages: list[dict[str, Any]], **kwargs: Any):
        yield ""

    async def health_check(self) -> bool:
        return True


async def test_invalid_reflection_output_is_repaired_once_then_not_retried(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "reflection-invalid.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    with db.transaction() as conn:
        person, user = IdentityRepository().get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="901"
        )
        conversation = ConversationRepository().get_or_create_active(
            conn, person_id=person.id, user_id=user.id
        )
        ConversationRepository().append_message(
            conn,
            conversation_id=conversation.id,
            person_id=person.id,
            user_id=user.id,
            role="user",
            content="Remember that I prefer tea.",
        )

    llm = InvalidReflectionLLM()
    router = LLMRouter(llm, LLMRolesConfig(reflection_enabled=True))
    engine = ReflectionEngine(db=db, router=router, memory_manager=MemoryManager(db))
    task, created = engine.schedule_reflection_for_conversation(
        conversation_id=conversation.id,
        person_id=person.id,
    )
    assert task is not None and created

    worker = TaskWorker(db=db, worker_id="reflection-test")
    worker.register_handler("reflection", engine.execute_reflection_task)
    assert await worker.run_once_async() is True
    assert await worker.run_once_async() is False

    stored = TaskManager(db).get_task(task.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.attempts == 1
    assert llm.calls == 2
