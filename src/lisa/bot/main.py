from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from lisa.core.config import Settings, load_settings
from lisa.core.exceptions import ConfigurationError
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.dialogue.context_builder import ContextBuilder
from lisa.dialogue.manager import DialogueManager
from lisa.llm.openai_compatible import OpenAICompatibleProvider
from lisa.observability.audit import AuditLogger
from lisa.observability.logging import configure_logging
from lisa.telegram.bot import create_telegram_dispatcher


async def run_bot(settings: Settings) -> None:
    if not settings.telegram_bot_token:
        raise ConfigurationError("Environment variable TELEGRAM_BOT_TOKEN is required")
    configure_logging(json_logs=True)
    db = Database(settings.app.database_path)
    with db.transaction() as conn:
        version = apply_migrations(conn)
    audit = AuditLogger(db)
    audit.record(
        action="bot.startup",
        actor_type="process",
        details={"schema_version": version},
    )
    logger = logging.getLogger("lisa.bot")
    logger.info("Bot started on schema v%s", version)

    llm = OpenAICompatibleProvider(
        settings.llm,
        api_key=settings.llm_api_key,
        db=db,
    )
    dialogue = DialogueManager(
        db=db,
        llm=llm,
        context_builder=ContextBuilder(
            max_context_tokens=settings.llm.max_context_tokens,
            reserve_for_response=settings.llm.reserve_for_response,
        ),
    )
    bot = Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = create_telegram_dispatcher(
        allowed_user_ids=set(settings.telegram.allowed_user_ids),
        db=db,
        llm=llm,
        dialogue=dialogue,
    )
    dp.workflow_data.update({"db": db, "audit": audit})

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        audit.record(action="bot.shutdown", actor_type="process")
        await llm.aclose()
        await bot.session.close()


def main() -> int:
    try:
        settings = load_settings(require_bot_token=True)
    except ConfigurationError as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 1
    asyncio.run(run_bot(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())