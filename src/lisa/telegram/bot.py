from __future__ import annotations

import logging
from typing import Any

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from lisa.database.connection import Database
from lisa.dialogue.manager import DialogueManager
from lisa.llm.base import LLMProvider
from lisa.telegram.status_view import build_diagnostics_text, build_status_text

logger = logging.getLogger("lisa.telegram.bot")


async def safe_edit_message(msg: Any, text: str) -> None:
    try:
        await msg.edit_text(text)
    except Exception as exc:
        logger.warning(
            "Failed to edit temporary Telegram status message",
            exc_info=exc,
            extra={"component": "telegram_bot", "event_type": "telegram.edit_failed"},
        )


async def safe_delete_message(msg: Any) -> None:
    try:
        await msg.delete()
    except Exception as exc:
        logger.warning(
            "Best-effort delete of temporary status message failed",
            exc_info=exc,
            extra={"component": "telegram_bot", "event_type": "telegram.delete_failed"},
        )


def create_telegram_dispatcher(
    *,
    allowed_user_ids: set[int],
    db: Database,
    llm: LLMProvider,
    dialogue: DialogueManager,
) -> Dispatcher:
    dp = Dispatcher()

    def is_allowed(user_id: int | None) -> bool:
        return user_id is not None and user_id in allowed_user_ids

    @dp.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        uid = message.from_user.id if message.from_user else None
        if not is_allowed(uid):
            return
        await message.answer("Лиза на связи. Напишите сообщение, чтобы начать.")

    @dp.message(Command("status"))
    async def cmd_status(message: Message) -> None:
        uid = message.from_user.id if message.from_user else None
        if not is_allowed(uid):
            return
        await message.answer(await build_status_text(db, llm))

    @dp.message(Command("diagnostics"))
    async def cmd_diagnostics(message: Message) -> None:
        uid = message.from_user.id if message.from_user else None
        if not is_allowed(uid):
            return
        await message.answer(build_diagnostics_text(db))

    @dp.message(F.text)
    async def on_text(message: Message) -> None:
        uid = message.from_user.id if message.from_user else None
        if not is_allowed(uid):
            return
        assert message.from_user is not None
        text = message.text or ""
        display_name = message.from_user.full_name

        temp_msg = await message.answer("Сейчас проверю...")
        try:
            result = await dialogue.handle_message(
                platform="telegram",
                external_user_id=str(uid),
                text=text,
                display_name=display_name,
                platform_message_id=str(message.message_id),
            )
        except Exception:
            logger.exception(
                "Telegram message handling failed",
                extra={"component": "telegram_bot", "event_type": "telegram.message_failed"},
            )
            await message.answer("Не удалось обработать сообщение. Попробуйте ещё раз позже.")
            return
        finally:
            await safe_delete_message(temp_msg)
        await message.answer(result.reply_text)

    return dp


def create_bot(token: str) -> Bot:
    return Bot(token=token)