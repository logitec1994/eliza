from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.types import Chat, Message, Update, User

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.dialogue.manager import ConfirmationPrompt, DialogueResult
from lisa.telegram.bot import create_telegram_dispatcher


@pytest.mark.asyncio
async def test_allowed_telegram_message_reaches_dialogue_and_replies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "cycle.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    dialogue = SimpleNamespace(
        handle_message=AsyncMock(
            return_value=DialogueResult(
                person_id=1,
                conversation_id=1,
                reply_text="Ответ модели",
                llm_ok=True,
                confirmation_prompts=(
                    ConfirmationPrompt(confirmation_id=12, summary="Send message to Alex"),
                ),
            )
        )
    )
    dp = create_telegram_dispatcher(
        allowed_user_ids={1234},
        db=db,
        llm=SimpleNamespace(),
        dialogue=dialogue,
    )
    sent_texts: list[str] = []
    reply_markups: list[object] = []
    deleted_messages: list[bool] = []

    class TemporaryMessage:
        async def delete(self) -> None:
            deleted_messages.append(True)

    async def answer(self: Message, text: str, **kwargs: object) -> TemporaryMessage:
        sent_texts.append(text)
        if kwargs.get("reply_markup") is not None:
            reply_markups.append(kwargs["reply_markup"])
        return TemporaryMessage()

    monkeypatch.setattr(Message, "answer", answer)
    bot = Bot(token="123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLM")
    try:
        message = Message(
            message_id=88,
            date=datetime.now(UTC),
            chat=Chat(id=1234, type="private"),
            from_user=User(id=1234, is_bot=False, first_name="Alice"),
            text="Привет",
        )
        await dp.feed_update(bot, Update(update_id=1, message=message))
    finally:
        await bot.session.close()

    dialogue.handle_message.assert_awaited_once_with(
        platform="telegram",
        external_user_id="1234",
        text="Привет",
        display_name="Alice",
        platform_message_id="88",
    )
    assert sent_texts == [
        "Сейчас проверю...",
        "Ответ модели\n\nПодтверди действие:\n- Send message to Alex",
    ]
    assert reply_markups[0].inline_keyboard[0][0].callback_data == "confirm:approve:12"
    assert reply_markups[0].inline_keyboard[0][1].callback_data == "confirm:reject:12"
    assert deleted_messages == [True]


@pytest.mark.asyncio
async def test_unknown_telegram_user_is_blocked_before_dialogue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "blocked.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)
    dialogue = SimpleNamespace(handle_message=AsyncMock())
    dp = create_telegram_dispatcher(
        allowed_user_ids={1234},
        db=db,
        llm=SimpleNamespace(),
        dialogue=dialogue,
    )
    sent_texts: list[str] = []

    async def answer(self: Message, text: str, **kwargs: object) -> None:
        sent_texts.append(text)

    monkeypatch.setattr(Message, "answer", answer)
    bot = Bot(token="123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLM")
    try:
        message = Message(
            message_id=99,
            date=datetime.now(UTC),
            chat=Chat(id=9999, type="private"),
            from_user=User(id=9999, is_bot=False, first_name="Unknown"),
            text="Секретное сообщение",
        )
        await dp.feed_update(bot, Update(update_id=2, message=message))
    finally:
        await bot.session.close()

    dialogue.handle_message.assert_not_awaited()
    assert sent_texts == []
