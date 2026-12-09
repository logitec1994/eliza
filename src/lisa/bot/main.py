from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import Message

from lisa.agents.manager import DelegationManager
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.observability.audit import AuditLogger
from lisa.observability.diagnostics import collect_diagnostics
from lisa.observability.logging import configure_logging
from lisa.proactive.notifier import ProactiveNotifier

router = Router(name="core_entry")


@router.message(CommandStart())
async def handle_start(message: Message, audit: AuditLogger) -> None:
    tg_user_id = str(message.from_user.id) if message.from_user else None
    audit.record(
        action="telegram.start",
        actor_type="telegram_user",
        actor_id=tg_user_id,
        entity_type="chat",
        entity_id=message.chat.id,
    )
    await message.answer("Лиза на связи. Ядро запущено, напиши сообщение для проверки.")


@router.message()
async def handle_text(
    message: Message,
    db: Database,
    audit: AuditLogger,
) -> None:
    if not message.text:
        await message.answer("Пока принимаю только текстовые сообщения.")
        return
    if message.text.strip() == "/diag":
        diag = collect_diagnostics(db, recent_audit_limit=5)
        await message.answer(
            f"Schema v{diag['schema_version']}, journal={diag['journal_mode']}, "
            f"tasks={diag['tasks_by_status']}, pending_q={diag['pending_questions_count']}"
        )
        return

    tg_user_id = str(message.from_user.id) if message.from_user else None
    audit.record(
        action="telegram.message_received",
        actor_type="telegram_user",
        actor_id=tg_user_id,
        entity_type="chat",
        entity_id=message.chat.id,
        details={"text_len": len(message.text)},
    )
    await message.answer(f"Принято ({len(message.text)} симв.): {message.text}")


async def _on_startup(
    bot: Bot,
    db: Database,
    audit: AuditLogger,
) -> None:
    with db.transaction() as conn:
        version = apply_migrations(conn)
    audit.record(
        action="bot.startup",
        actor_type="process",
        details={"schema_version": version},
    )
    logging.getLogger("lisa.bot").info("Bot started on schema v%s", version)


async def _on_shutdown(bot: Bot, db: Database, audit: AuditLogger) -> None:
    audit.record(action="bot.shutdown", actor_type="process")
    close_fn = getattr(db, "close", None)
    if callable(close_fn):
        close_fn()
    await bot.session.close()


async def run_bot(
    *,
    token: str,
    db_path: Path,
) -> None:
    configure_logging(json_logs=True)
    db = Database(db_path)
    audit = AuditLogger(db)
    delegation = DelegationManager(db=db)

    async def _send_telegram(person_id: int, conversation_id: int | None, text: str) -> bool:
        # Подключим резолв внешнего chat_id по person_id/conversation_id на следующем шаге
        return False

    notifier = ProactiveNotifier(db=db, audit_logger=audit, sender=_send_telegram)

    bot = Bot(
        token=token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.include_router(router)
    dp.startup.register(_on_startup)
    dp.shutdown.register(_on_shutdown)

    dp.workflow_data.update(
        {
            "db": db,
            "audit": audit,
            "delegation": delegation,
            "notifier": notifier,
        }
    )

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


def main() -> int:
    token = os.environ.get("LISA_BOT_TOKEN") or os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("Set LISA_BOT_TOKEN (or BOT_TOKEN) before starting Lisa bot.")
    db_path = Path(os.environ.get("LISA_DB_PATH", "/tmp/lisa_bot.sqlite3"))
    asyncio.run(run_bot(token=token, db_path=db_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())