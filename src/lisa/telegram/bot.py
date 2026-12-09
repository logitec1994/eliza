from __future__ import annotations

import logging
from typing import Any

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from lisa.database.connection import Database
from lisa.dialogue.manager import DialogueManager
from lisa.llm.base import LLMProvider
from lisa.security.confirmations import ConfirmationManager
from lisa.telegram.status_view import (
    RuntimeServiceStatus,
    build_diagnostics_text,
    build_status_text,
)
from lisa.tools.router import ToolRouter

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
    confirmation_manager: ConfirmationManager | None = None,
    tool_router: ToolRouter | None = None,
    runtime_status: RuntimeServiceStatus | None = None,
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
        await message.answer(await build_status_text(db, llm, runtime_status))

    @dp.message(Command("diagnostics"))
    async def cmd_diagnostics(message: Message) -> None:
        uid = message.from_user.id if message.from_user else None
        if not is_allowed(uid):
            return
        await message.answer(build_diagnostics_text(db, runtime_status))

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
        reply_markup = None
        reply_text = result.reply_text
        if result.confirmation_prompts:
            confirmation_lines = [
                f"- {prompt.summary}" for prompt in result.confirmation_prompts
            ]
            reply_text += "\n\nПодтверди действие:\n" + "\n".join(confirmation_lines)
            reply_markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Подтвердить",
                            callback_data=f"confirm:approve:{prompt.confirmation_id}",
                        ),
                        InlineKeyboardButton(
                            text="Отклонить",
                            callback_data=f"confirm:reject:{prompt.confirmation_id}",
                        ),
                    ]
                    for prompt in result.confirmation_prompts
                ]
            )
        await message.answer(reply_text, reply_markup=reply_markup)

    @dp.callback_query(F.data.startswith("confirm:"))
    async def on_confirmation(callback: CallbackQuery) -> None:
        uid = callback.from_user.id
        if not is_allowed(uid):
            await callback.answer("Нет доступа.", show_alert=True)
            return
        if confirmation_manager is None or tool_router is None:
            await callback.answer("Подтверждения сейчас недоступны.", show_alert=True)
            return

        data = callback.data or ""
        parts = data.split(":")
        if len(parts) != 3 or parts[1] not in {"approve", "reject"}:
            await callback.answer("Некорректная команда подтверждения.", show_alert=True)
            return
        try:
            confirmation_id = int(parts[2])
        except ValueError:
            await callback.answer("Некорректная команда подтверждения.", show_alert=True)
            return

        person_id, _ = dialogue.resolve_sender(
            platform="telegram",
            external_user_id=str(uid),
            display_name=callback.from_user.full_name,
        )
        decision = confirmation_manager.decide(
            confirmation_id=confirmation_id,
            person_id=person_id,
            approve=parts[1] == "approve",
        )
        response_text = {
            "rejected": "Действие отклонено.",
            "expired": "Время подтверждения истекло.",
            "already_decided": "Это подтверждение уже обработано.",
            "not_found": "Подтверждение не найдено.",
        }.get(decision.status)
        if decision.status == "approved":
            if decision.action_type is None or decision.payload is None:
                response_text = "Не удалось проверить подтверждённое действие."
            else:
                outcome = await tool_router.call(
                    decision.action_type,
                    decision.payload,
                    agent_id=decision.agent_id,
                    person_id=person_id,
                    confirmation_id=confirmation_id,
                )
                response_text = (
                    "Действие выполнено."
                    if outcome.get("ok") is True
                    else "Не удалось выполнить действие после подтверждения."
                )
        if response_text is None:
            response_text = "Подтверждение не обработано."

        if isinstance(callback.message, Message):
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception as exc:
                logger.warning(
                    "Failed to remove confirmation buttons",
                    exc_info=exc,
                    extra={"component": "telegram_bot", "event_type": "confirmation.markup_failed"},
                )
            await callback.message.answer(response_text)
        await callback.answer(response_text)

    return dp


def create_bot(token: str) -> Bot:
    return Bot(token=token)