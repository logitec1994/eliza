from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.identity import IdentityRepository
from lisa.observability.audit import AuditLogger
from lisa.security.confirmations import ConfirmationManager
from lisa.telegram.bot import create_telegram_dispatcher
from lisa.tools.base import Tool
from lisa.tools.router import ToolRegistry, ToolRouter


class ConfirmableTool(Tool):
    name = "send_test_message"
    description = "Send a test message to a test recipient"
    risk_level = "HIGH"
    required_args = ("recipient", "text")
    parameters_schema = {
        "type": "object",
        "properties": {"recipient": {"type": "string"}, "text": {"type": "string"}},
        "required": ["recipient", "text"],
        "additionalProperties": False,
    }

    def __init__(self) -> None:
        self.executed: list[dict[str, Any]] = []

    async def execute(self, arguments: dict[str, Any]) -> dict[str, bool]:
        self.executed.append(arguments)
        return {"sent": True}


class SenderResolver:
    def __init__(self, person_ids: dict[str, int]) -> None:
        self._person_ids = person_ids

    def resolve_sender(self, *, external_user_id: str, **kwargs: Any) -> tuple[int, int]:
        return self._person_ids[external_user_id], int(external_user_id)

    async def handle_message(self, **kwargs: Any) -> Any:
        raise AssertionError("No message update expected in callback test")


def _create_person(db: Database, external_id: str) -> int:
    with db.transaction() as conn:
        person, _ = IdentityRepository().get_or_create_for_external_user(
            conn,
            platform="telegram",
            external_user_id=external_id,
        )
    return person.id


async def _dispatch_confirmation(
    *,
    dispatcher: Any,
    bot: Bot,
    external_id: int,
    confirmation_id: int,
    action: str,
) -> None:
    user = User(id=external_id, is_bot=False, first_name="Test")
    message = Message(
        message_id=500,
        date=datetime.now(UTC),
        chat=Chat(id=external_id, type="private"),
        from_user=user,
        text="Confirmation request",
    )
    callback = CallbackQuery(
        id=f"callback-{confirmation_id}-{external_id}",
        from_user=user,
        chat_instance="test-chat",
        message=message,
        data=f"confirm:{action}:{confirmation_id}",
    )
    await dispatcher.feed_update(
        bot,
        Update(update_id=confirmation_id * 10 + external_id, callback_query=callback),
    )


@pytest.mark.asyncio
async def test_telegram_confirmation_approval_executes_exact_agent_action(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "approve.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    owner_id = _create_person(db, "101")
    audit = AuditLogger(db)
    confirmations = ConfirmationManager(db, audit)
    args = {"recipient": "Test recipient", "text": "Approved content"}
    confirmation_id = confirmations.request(
        person_id=owner_id,
        agent_id="messaging-agent",
        action_type="send_test_message",
        risk_level="HIGH",
        summary="Send the test message to the test recipient",
        payload=args,
    )
    tool = ConfirmableTool()
    registry = ToolRegistry()
    registry.register(tool, agent_id="messaging-agent")
    tool_router = ToolRouter(
        registry,
        confirmation_manager=confirmations,
        audit_logger=audit,
    )
    dialogue = SenderResolver({"101": owner_id})
    dispatcher = create_telegram_dispatcher(
        allowed_user_ids={101},
        db=db,
        llm=SimpleNamespace(),
        dialogue=dialogue,
        confirmation_manager=confirmations,
        tool_router=tool_router,
    )
    messages: list[str] = []
    callback_answers: list[str] = []

    async def answer_message(self: Message, text: str, **kwargs: Any) -> None:
        messages.append(text)

    async def answer_callback(self: CallbackQuery, text: str | None = None, **kwargs: Any) -> None:
        callback_answers.append(text or "")

    async def edit_markup(self: Message, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(Message, "answer", answer_message)
    monkeypatch.setattr(Message, "edit_reply_markup", edit_markup)
    monkeypatch.setattr(CallbackQuery, "answer", answer_callback)
    bot = Bot(token="123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLM")
    try:
        await _dispatch_confirmation(
            dispatcher=dispatcher,
            bot=bot,
            external_id=101,
            confirmation_id=confirmation_id,
            action="approve",
        )
        await _dispatch_confirmation(
            dispatcher=dispatcher,
            bot=bot,
            external_id=101,
            confirmation_id=confirmation_id,
            action="approve",
        )
    finally:
        await bot.session.close()

    assert tool.executed == [args]
    assert messages == ["Действие выполнено.", "Это подтверждение уже обработано."]
    assert callback_answers == [
        "Действие выполнено.",
        "Это подтверждение уже обработано.",
    ]


@pytest.mark.asyncio
async def test_telegram_rejection_and_other_owner_cannot_execute_action(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "reject.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    owner_id = _create_person(db, "101")
    other_id = _create_person(db, "202")
    confirmations = ConfirmationManager(db)
    args = {"recipient": "Test recipient", "text": "Do not send"}
    confirmation_id = confirmations.request(
        person_id=owner_id,
        agent_id="messaging-agent",
        action_type="send_test_message",
        risk_level="HIGH",
        summary="Send the test message",
        payload=args,
    )
    tool = ConfirmableTool()
    registry = ToolRegistry()
    registry.register(tool, agent_id="messaging-agent")
    tool_router = ToolRouter(registry, confirmation_manager=confirmations)
    dialogue = SenderResolver({"101": owner_id, "202": other_id})
    dispatcher = create_telegram_dispatcher(
        allowed_user_ids={101, 202},
        db=db,
        llm=SimpleNamespace(),
        dialogue=dialogue,
        confirmation_manager=confirmations,
        tool_router=tool_router,
    )
    answers: list[str] = []

    async def answer_callback(self: CallbackQuery, text: str | None = None, **kwargs: Any) -> None:
        answers.append(text or "")

    monkeypatch.setattr(Message, "answer", AsyncMock())
    monkeypatch.setattr(Message, "edit_reply_markup", AsyncMock())
    monkeypatch.setattr(CallbackQuery, "answer", answer_callback)
    bot = Bot(token="123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLM")
    try:
        await _dispatch_confirmation(
            dispatcher=dispatcher,
            bot=bot,
            external_id=303,
            confirmation_id=confirmation_id,
            action="approve",
        )
        await _dispatch_confirmation(
            dispatcher=dispatcher,
            bot=bot,
            external_id=202,
            confirmation_id=confirmation_id,
            action="approve",
        )
        await _dispatch_confirmation(
            dispatcher=dispatcher,
            bot=bot,
            external_id=101,
            confirmation_id=confirmation_id,
            action="reject",
        )
    finally:
        await bot.session.close()

    assert tool.executed == []
    assert answers == [
        "Нет доступа.",
        "Подтверждение не найдено.",
        "Действие отклонено.",
    ]
